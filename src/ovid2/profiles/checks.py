"""Checks a profile must pass beyond its schema.

These look at the *meaning* of a valid document against a captured live
state: cross-references resolve, no secret value is written inline, every
``secret_ref`` names a secrets file that exists, sign-in is never switched off
by accident, and the panel is never opened to the network without sign-in.
Secret files are only ever *named* here — the caller passes the set of names
it can see; nothing is read.
"""

from __future__ import annotations

from typing import Any

from ovid2 import workspaces
from ovid2.config import deployment
from ovid2.profiles.diff import effective_settings
from ovid2.profiles.model import RESOURCE_KINDS, Issue
from ovid2.profiles.runtime_catalogue import field_for, flatten

#: Argument names that hold a credential. A profile must use ``secret_ref``.
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "private_key",
        "client_secret",
        "access_key",
        "secret_key",
        "aws_secret_access_key",
        "sas_token",
        "account_key",
        "connection_string",
        "passphrase",
    }
)


def auth_enabled(settings: dict[str, Any] | None) -> bool:
    """Return whether sign-in is effectively on for a settings mapping.

    Mirrors ``SettingsAuth.effective_enabled()``: an unset ``auth.enabled``
    means *on* outside dev.
    """
    auth = (settings or {}).get("auth")
    value = auth.get("enabled") if isinstance(auth, dict) else None
    return (not deployment.is_dev()) if value is None else bool(value)


def auth_turns_off(current: dict[str, Any], target: dict[str, Any]) -> bool:
    """Return whether applying ``target`` would switch sign-in from on to off."""
    if "settings" not in target:
        return False
    return auth_enabled(current.get("settings")) and not auth_enabled(
        effective_settings(current, target)
    )


def validate_settings(settings: dict[str, Any]) -> list[Issue]:
    """Validate a ``settings`` mapping with the real ``GlobalSettings`` model."""
    from pydantic import ValidationError

    from ovid2.web.models import GlobalSettings

    try:
        GlobalSettings.model_validate(settings)
    except ValidationError as exc:
        return [
            Issue("settings." + ".".join(str(p) for p in err["loc"]), str(err["msg"]))
            for err in exc.errors()
        ]
    return []


def _inline_secrets(path: str, node: Any) -> list[Issue]:
    issues: list[Issue] = []
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}"
            if str(key).lower() in SENSITIVE_KEYS and value not in (None, "", "***"):
                issues.append(
                    Issue(
                        here,
                        "A secret value must not be written in a profile. Put it in a "
                        "secrets file and name that file with secret_ref.",
                    )
                )
            else:
                issues.extend(_inline_secrets(here, value))
    return issues


def _known_engine_types() -> list[str]:
    from ovid2.config import engines

    return engines.list_engine_types()


def _known_llm_providers() -> list[str]:
    from ovid2.config import llms

    return llms.list_providers()


def _known_pack_ids() -> set[str]:
    from ovid2.packs import discovery

    return {p.id for p in discovery.all_packs()}


def semantic_checks(
    doc: dict[str, Any],
    *,
    live: dict[str, Any],
    known_secret_names: set[str],
) -> list[Issue]:
    """Run every non-schema check on ``doc``.

    Args:
        doc: A schema-valid profile.
        live: The captured live state (``capture.capture()``).
        known_secret_names: Stems of the secrets files the caller can see.

    Returns:
        Issues; ``blocker`` / ``error`` ones stop an apply.
    """
    issues: list[Issue] = []
    known_ws = {workspaces.DEFAULT_WORKSPACE, *workspaces.list_workspace_dirs()}

    for slug, kinds in (doc.get("workspaces") or {}).items():
        base = f"workspaces.{slug}"
        if slug not in known_ws:
            issues.append(
                Issue(base, f"Workspace '{slug}' does not exist; create it first.", "blocker")
            )
        live_ws = (live.get("workspaces") or {}).get(slug) or {}
        kinds = kinds or {}
        for kind in RESOURCE_KINDS:
            for name, body in (kinds.get(kind) or {}).items():
                here = f"{base}.{kind}.{name}"
                issues.extend(_inline_secrets(here, body))
                ref = (body or {}).get("secret_ref")
                if ref and str(ref) not in known_secret_names:
                    issues.append(
                        Issue(
                            f"{here}.secret_ref",
                            f"Secrets file '{ref}' does not exist yet. Create it, then apply.",
                            "blocker",
                        )
                    )
        for name, body in (kinds.get("engines") or {}).items():
            if (body or {}).get("type") not in _known_engine_types():
                issues.append(
                    Issue(
                        f"{base}.engines.{name}.type",
                        f"Unknown engine type '{(body or {}).get('type')}'. "
                        f"Known: {', '.join(_known_engine_types())}.",
                    )
                )
        for name, body in (kinds.get("llms") or {}).items():
            if (body or {}).get("provider") not in _known_llm_providers():
                issues.append(
                    Issue(
                        f"{base}.llms.{name}.provider",
                        f"Unknown LLM provider '{(body or {}).get('provider')}'.",
                    )
                )
        connections = {*(live_ws.get("connections") or {}), *(kinds.get("connections") or {})}
        for name, body in (kinds.get("addresses") or {}).items():
            conn = (body or {}).get("connection")
            if conn and conn not in connections:
                issues.append(
                    Issue(
                        f"{base}.addresses.{name}.connection",
                        f"Address '{name}' names connection '{conn}', which is neither in this "
                        "profile nor on this installation.",
                    )
                )

    active = workspaces.active_workspace()
    live_active = (live.get("workspaces") or {}).get(active) or {}
    doc_active = (doc.get("workspaces") or {}).get(active) or {}

    def names(kind: str) -> set[str]:
        return {*(live_active.get(kind) or {}), *(doc_active.get(kind) or {})}

    if "settings" in doc:
        settings = effective_settings(live, doc)
        issues.extend(validate_settings(settings))
        engine = (settings.get("defaults") or {}).get("engine")
        if engine and engine not in names("engines") and engine not in _known_engine_types():
            issues.append(
                Issue("settings.defaults.engine", f"Default engine '{engine}' is not defined.")
            )
        storage = (settings.get("admin") or {}).get("storage_account")
        if storage and storage not in names("connections"):
            issues.append(
                Issue("settings.admin.storage_account", f"Connection '{storage}' is not defined.")
            )
        llm = settings.get("llm") or {}
        for role in ("general", "system1"):
            if llm.get(role) and llm[role] not in names("llms"):
                issues.append(
                    Issue(f"settings.llm.{role}", f"LLM connection '{llm[role]}' is not defined.")
                )

    if "packs" in doc:
        known = _known_pack_ids()
        for pack_id in (doc.get("packs") or {}).get("enabled") or []:
            if pack_id not in known:
                issues.append(
                    Issue("packs.enabled", f"Pack '{pack_id}' is not installed here.", "blocker")
                )

    runtime = flatten(doc.get("runtime"))
    for path, value in runtime.items():
        spec = field_for(path)
        if spec is None:
            issues.append(Issue(f"runtime.{path}", "Not a known runtime setting."))
        elif spec.type == "int" and value is not None and not isinstance(value, int):
            issues.append(Issue(f"runtime.{path}", "Must be a whole number."))

    settings_after = effective_settings(live, doc) if "settings" in doc else live.get("settings")
    if not auth_enabled(settings_after):
        live_rt = flatten(live.get("runtime"))
        for path in ("web.bind", "mcp.bind"):
            bind = runtime.get(path) or live_rt.get(path)
            host = str(bind).rsplit(":", 1)[0].strip("[]") if bind else ""
            if host and not deployment.is_loopback_host(host):
                issues.append(
                    Issue(
                        f"runtime.{path}",
                        f"'{bind}' opens the service to the network while sign-in is off. "
                        "Turn sign-in on, or bind to 127.0.0.1.",
                        "blocker",
                    )
                )
    return issues


def visible_secret_names() -> set[str]:
    """Return the stems of the secrets files of the active workspace (names only)."""
    names: set[str] = set()
    for folder in workspaces.secret_dirs():
        if folder.is_dir():
            names.update(p.stem for p in folder.glob("*.json"))
    return names


def blocking(issues: list[Issue]) -> list[Issue]:
    """Return the issues that stop an apply."""
    return [i for i in issues if i.severity in ("error", "blocker")]
