"""Compare the live installation with a profile.

Rules (v1):

* ``workspaces`` — **merge**: a resource the profile lists is created or
  updated; a live resource the profile does not list is left alone.
* ``settings`` — **replace**: a key the profile omits goes back to its
  default, except ``auth``, which is kept as it is when omitted.
* ``packs`` — **replace** the enabled list.
* ``runtime`` — **merge**: only the fields the profile sets change.

A section the profile omits entirely is never touched.
"""

from __future__ import annotations

from typing import Any

from ovid2.profiles.model import RESOURCE_KINDS, Change, ChangeOp
from ovid2.profiles.runtime_catalogue import field_for, flatten


def flatten_leaves(node: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested mappings to ``{dotted path: leaf}`` (lists are leaves)."""
    if isinstance(node, dict) and node:
        out: dict[str, Any] = {}
        for key, value in node.items():
            out.update(flatten_leaves(value, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: node} if prefix else {}


def _resource(kind: str, body: Any) -> Any:
    """Return a resource body with its optional keys spelled out, for comparison.

    ``args: {}`` and a null ``secret_ref`` mean the same as leaving them out.
    """
    if kind == "addresses" or not isinstance(body, dict):
        return body
    filled = dict(body)
    filled["args"] = filled.get("args") or {}
    filled["secret_ref"] = filled.get("secret_ref") or None
    return filled


def normalise_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Fill a settings mapping with the model's defaults, so two spellings compare equal.

    ``settings.json`` is stored fully expanded while a profile may list only
    what differs from the defaults. An invalid mapping is returned unchanged
    (the checks report it).
    """
    try:
        from ovid2.web.models import GlobalSettings

        dumped: dict[str, Any] = GlobalSettings.model_validate(settings).model_dump(mode="json")
    except Exception:
        return settings
    return dumped


def effective_settings(current: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    """Return the settings an apply would write: the profile's, auth kept when omitted."""
    merged = dict(target.get("settings") or {})
    live_auth = (current.get("settings") or {}).get("auth")
    if "auth" not in merged and live_auth is not None:
        merged["auth"] = live_auth
    return merged


def diff(current: dict[str, Any], target: dict[str, Any]) -> list[Change]:
    """Return the changes applying ``target`` would make to ``current``."""
    changes: list[Change] = []

    for slug, kinds in (target.get("workspaces") or {}).items():
        live_ws = (current.get("workspaces") or {}).get(slug) or {}
        for kind in RESOURCE_KINDS:
            live = live_ws.get(kind) or {}
            for name, body in ((kinds or {}).get(kind) or {}).items():
                path = f"workspaces.{slug}.{kind}.{name}"
                if name not in live:
                    changes.append(Change("workspaces", path, "add", None, body))
                elif _resource(kind, live[name]) != _resource(kind, body):
                    changes.append(Change("workspaces", path, "change", live[name], body))

    if "packs" in target:
        before = sorted((current.get("packs") or {}).get("enabled") or [])
        after = sorted((target.get("packs") or {}).get("enabled") or [])
        if before != after:
            changes.append(Change("packs", "packs.enabled", "change", before, after))

    if "settings" in target:
        live_leaves = flatten_leaves(normalise_settings(current.get("settings") or {}))
        want_leaves = flatten_leaves(normalise_settings(effective_settings(current, target)))
        for path in sorted(set(live_leaves) | set(want_leaves)):
            full = f"settings.{path}"
            if path not in live_leaves:
                changes.append(Change("settings", full, "add", None, want_leaves[path]))
            elif path not in want_leaves:
                changes.append(Change("settings", full, "remove", live_leaves[path], None))
            elif live_leaves[path] != want_leaves[path]:
                changes.append(
                    Change("settings", full, "change", live_leaves[path], want_leaves[path])
                )

    live_rt = flatten(current.get("runtime"))
    for path, value in sorted(flatten(target.get("runtime")).items()):
        if value is None or live_rt.get(path) == value:
            continue
        spec = field_for(path)
        restart = spec.restart if spec else ()
        op: ChangeOp = "change" if path in live_rt else "add"
        changes.append(Change("runtime", f"runtime.{path}", op, live_rt.get(path), value, restart))

    return changes


def restart_needed(changes: list[Change]) -> tuple[str, ...]:
    """Return the services that must restart for ``changes`` to take effect."""
    return tuple(sorted({svc for c in changes for svc in c.restart}))
