"""Render a profile's ``runtime`` section to an environment file.

Services read the file through systemd's ``EnvironmentFile=`` or the
launcher. Ovid2 owns only the block between the two marker lines; anything
else in the file (for example an operator-set MCP token) is left untouched.
``OVID2_DEPLOYMENT`` is never written — see ``runtime_catalogue``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ovid2.config import paths as _paths
from ovid2.profiles.runtime_catalogue import from_env, to_env

BEGIN = "# >>> ovid2 profile (managed — edit the profile, not this block) >>>"
END = "# <<< ovid2 profile <<<"


def env_file_path() -> Path:
    """Return the environment file a user-level installation reads."""
    return _paths.config_dir() / "web.env"


def _quote(value: str) -> str:
    if value and all(c.isalnum() or c in "_-./:@,+=" for c in value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_env(runtime: dict[str, Any] | None) -> str:
    """Return the managed block for ``runtime`` (markers included)."""
    lines = [BEGIN]
    lines += [f"{name}={_quote(value)}" for name, value in sorted(to_env(runtime).items())]
    lines.append(END)
    return "\n".join(lines) + "\n"


def merge_managed(existing: str, rendered: str) -> str:
    """Replace the managed block of ``existing`` with ``rendered``.

    Lines outside the markers are preserved in place; when there is no block
    yet, it is appended.
    """
    lines = existing.splitlines()
    try:
        start = lines.index(BEGIN)
        end = lines.index(END, start)
    except ValueError:
        head = existing if existing.endswith("\n") or not existing else existing + "\n"
        return head + rendered
    kept = lines[:start] + rendered.rstrip("\n").splitlines() + lines[end + 1 :]
    return "\n".join(kept) + "\n"


def parse_env(text: str) -> dict[str, str]:
    """Parse ``NAME=value`` lines of the managed block."""
    out: dict[str, str] = {}
    inside = False
    for raw in text.splitlines():
        line = raw.strip()
        if line == BEGIN:
            inside = True
            continue
        if line == END:
            inside = False
            continue
        if not inside or not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        out[name.strip()] = value
    return out


def read_runtime(path: Path | None = None) -> dict[str, Any]:
    """Return the ``runtime`` mapping declared by the environment file."""
    target = path or env_file_path()
    if not target.is_file():
        return {}
    return from_env(parse_env(target.read_text(encoding="utf-8")))


def write_runtime(runtime: dict[str, Any] | None, path: Path | None = None) -> Path:
    """Write ``runtime`` into the managed block of the environment file (0644)."""
    target = path or env_file_path()
    existing = target.read_text(encoding="utf-8") if target.is_file() else ""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(merge_managed(existing, render_env(runtime)), encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(target)
    return target
