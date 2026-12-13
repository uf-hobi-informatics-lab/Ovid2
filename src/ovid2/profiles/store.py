"""Where profiles live on disk, and which one is active.

Profiles are global (not per-workspace): ``$OVID2_PROFILES_DIR`` or
``$XDG_CONFIG_HOME/ovid2/profiles/<name>.yaml``, mode 0644 — they hold no
secrets. ``profiles/.active.json`` records the last applied profile and the
hash of the live state right after the apply, so a later capture can tell
whether the installation has drifted since.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovid2.config import paths as _paths
from ovid2.profiles import yamlio
from ovid2.profiles.model import ProfileError
from ovid2.profiles.schema import NAME_PATTERN

_NAME_RE = re.compile(NAME_PATTERN)
_ACTIVE_FILE = ".active.json"
AUTO_PREFIX = "auto-"
#: How many automatic pre-apply snapshots are kept.
KEEP_SNAPSHOTS = 10


@dataclass(frozen=True)
class ProfileFile:
    """A stored profile: its text, parsed document and identity."""

    name: str
    path: Path
    text: str
    doc: dict[str, Any] | None
    sha256: str


@dataclass(frozen=True)
class ActiveRef:
    """The last applied profile."""

    name: str
    applied_at: str
    applied_by: str
    doc_sha256: str
    live_sha256: str


def profiles_dir() -> Path:
    """Return (without creating) the directory profiles are stored in."""
    override = os.environ.get("OVID2_PROFILES_DIR")
    return Path(override) if override else _paths.config_dir() / "profiles"


def validate_name(name: str) -> str:
    """Return ``name`` if it is a legal profile name, else raise."""
    if not _NAME_RE.match(name or ""):
        raise ProfileError(
            f"'{name}' is not a valid profile name: use letters, digits, '.', '_' or '-' "
            "(64 characters at most, starting with a letter or digit)."
        )
    return name


def sha256_text(text: str) -> str:
    """Hash profile text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_doc(doc: Any) -> str:
    """Hash a JSON-serialisable document, independent of key order."""
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _path_for(name: str) -> Path:
    return profiles_dir() / f"{validate_name(name)}.yaml"


def list_profiles(*, include_auto: bool = True) -> list[str]:
    """Return stored profile names, sorted; snapshots last."""
    root = profiles_dir()
    if not root.is_dir():
        return []
    names = [p.stem for p in root.glob("*.yaml") if _NAME_RE.match(p.stem)]
    if not include_auto:
        names = [n for n in names if not n.startswith(AUTO_PREFIX)]
    return sorted(names, key=lambda n: (n.startswith(AUTO_PREFIX), n))


def read_profile(name: str) -> ProfileFile:
    """Read a stored profile.

    Raises:
        ProfileError: when no such profile exists.
    """
    path = _path_for(name)
    if not path.is_file():
        raise ProfileError(f"No profile named '{name}'.")
    text = path.read_text(encoding="utf-8")
    doc, _issues = yamlio.parse(text)
    return ProfileFile(name=name, path=path, text=text, doc=doc, sha256=sha256_text(text))


def write_profile(name: str, text: str) -> Path:
    """Store profile text atomically (mode 0644). The text is kept verbatim."""
    path = _path_for(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o755)  # noqa: S103 - directory mode per AGENTS.md (0o755 dirs)
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(path)
    return path


def delete_profile(name: str) -> None:
    """Delete a stored profile.

    Raises:
        ProfileError: when it does not exist or is the active profile.
    """
    path = _path_for(name)
    if not path.is_file():
        raise ProfileError(f"No profile named '{name}'.")
    active = get_active()
    if active is not None and active.name == name:
        raise ProfileError(f"'{name}' is the active profile; apply another one first.")
    path.unlink()


def get_active() -> ActiveRef | None:
    """Return the last applied profile, or ``None``."""
    path = profiles_dir() / _ACTIVE_FILE
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return ActiveRef(
            name=str(raw["name"]),
            applied_at=str(raw.get("applied_at", "")),
            applied_by=str(raw.get("applied_by", "")),
            doc_sha256=str(raw.get("doc_sha256", "")),
            live_sha256=str(raw.get("live_sha256", "")),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def set_active(name: str, *, doc_sha256: str, live_sha256: str, actor: str) -> ActiveRef:
    """Record ``name`` as the active profile."""
    ref = ActiveRef(
        name=validate_name(name),
        applied_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        applied_by=actor,
        doc_sha256=doc_sha256,
        live_sha256=live_sha256,
    )
    root = profiles_dir()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / (_ACTIVE_FILE + ".tmp")
    tmp.write_text(json.dumps(ref.__dict__, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(root / _ACTIVE_FILE)
    return ref


def write_snapshot(before: str, doc: dict[str, Any]) -> str:
    """Store an automatic pre-apply snapshot and prune old ones.

    Args:
        before: Name of the profile about to be applied.
        doc: The captured live state.

    Returns:
        The snapshot's profile name.
    """
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    name = f"{AUTO_PREFIX}{stamp}-before-{before}"[:64]
    snapshot = dict(doc)
    snapshot["name"] = name
    snapshot["description"] = f"Automatic snapshot taken before applying '{before}'."
    write_profile(name, yamlio.dump(snapshot))
    autos = sorted(n for n in list_profiles() if n.startswith(AUTO_PREFIX))
    for old in autos[:-KEEP_SNAPSHOTS]:
        (profiles_dir() / f"{old}.yaml").unlink(missing_ok=True)
    return name
