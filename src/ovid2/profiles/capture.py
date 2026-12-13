"""Capture the live installation as a profile document.

Everything is read as raw JSON / YAML from the stores' own files; no loader
that resolves a secret is ever called, so a capture can run in any tier.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import yaml

from ovid2 import workspaces
from ovid2.config import paths as _paths
from ovid2.profiles import envfile
from ovid2.profiles.model import RESOURCE_KINDS
from ovid2.profiles.runtime_catalogue import flatten, from_env, nest
from ovid2.profiles.schema import PROFILE_VERSION

#: Profile resource kind -> (config directory kind, override variable).
KIND_DIRS: dict[str, tuple[str, str]] = {
    "connections": ("connections", "OVID2_CONNECTIONS_DIR"),
    "addresses": ("configs", "OVID2_CONFIGS_DIR"),
    "engines": ("engines", "OVID2_ENGINES_DIR"),
    "llms": ("llms", "OVID2_LLMS_DIR"),
}


def settings_path() -> Path:
    """Return the path of ``settings.json`` (same rule as the settings service)."""
    override = os.environ.get("OVID2_SETTINGS_FILE")
    return Path(override) if override else _paths.config_dir() / "settings.json"


def packs_path() -> Path:
    """Return the pack activation file."""
    return _paths.config_dir() / "packs.yaml"


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def capture_settings() -> dict[str, Any]:
    """Return the raw ``settings.json`` mapping (empty when absent or unreadable)."""
    return _read_json(settings_path()) or {}


def capture_packs() -> list[str]:
    """Return the pack ids enabled in ``packs.yaml``."""
    path = packs_path()
    if not path.is_file():
        return []
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    enabled = loaded.get("enabled") if isinstance(loaded, dict) else None
    return [str(x) for x in enabled or []]


def capture_runtime() -> dict[str, Any]:
    """Return the runtime settings: the environment file first, then the process.

    The environment file is the declared state (what services read at their
    next start), so it wins over a variable inherited by this process.
    """
    flat = flatten(from_env(dict(os.environ)))
    flat.update(flatten(envfile.read_runtime()))
    return nest(flat)


def capture_resources() -> dict[str, dict[str, Any]]:
    """Return the active workspace's resources as ``{kind: {name: body}}``.

    The current directory is not searched: a snapshot must not depend on
    where the command was run from.
    """
    out: dict[str, dict[str, Any]] = {}
    for kind in RESOURCE_KINDS:
        dir_kind, env = KIND_DIRS[kind]
        found: dict[str, Any] = {}
        for folder in workspaces.search_dirs(dir_kind, env, include_cwd=False):
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.json")):
                if path.stem in found:
                    continue
                body = _read_json(path)
                if body is not None:
                    found[path.stem] = body
        out[kind] = dict(sorted(found.items()))
    return out


def capture(
    *, workspace_slugs: list[str] | None = None, include_runtime: bool = True
) -> dict[str, Any]:
    """Capture the live installation.

    Args:
        workspace_slugs: Workspaces to include; the active one when ``None``.
        include_runtime: Whether to include the ``runtime`` section.

    Returns:
        A profile document (without ``name``).
    """
    slugs = workspace_slugs or [workspaces.active_workspace()]
    per_ws: dict[str, Any] = {}
    for slug in slugs:
        with workspaces.use_workspace(slug):
            per_ws[slug] = capture_resources()
    doc: dict[str, Any] = {"ovid2_profile": PROFILE_VERSION}
    if include_runtime:
        doc["runtime"] = capture_runtime()
    doc["settings"] = capture_settings()
    doc["packs"] = {"enabled": capture_packs()}
    doc["workspaces"] = per_ws
    return doc
