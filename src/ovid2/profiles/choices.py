"""Closed value lists of a settings profile, by profile path.

A field whose value must be one of a known set (a connection type, an engine,
a secrets file, a pack …) is offered as a list in every editor. The path table
here is the single source for the terminal editor and is pinned against the web
editor's copy (``static/settings_profiles.js``).

Tier-neutral: :func:`collect_lists` imports the web services lazily and returns
empty lists for anything it cannot reach (a lean install without the ``[web]``
extra), so an editor still opens — a field then falls back to free text.
"""

from __future__ import annotations

__all__ = ["CHOICE_PATHS", "choices_for", "collect_lists"]

CHOICE_PATHS: tuple[tuple[str, str], ...] = (
    ("workspaces.*.connections.*.type", "connection_types"),
    ("workspaces.*.engines.*.type", "engine_types"),
    ("workspaces.*.llms.*.provider", "llm_providers"),
    ("workspaces.*.connections.*.secret_ref", "secrets"),
    ("workspaces.*.engines.*.secret_ref", "secrets"),
    ("workspaces.*.llms.*.secret_ref", "secrets"),
    ("settings.notifications.smtp_secret_ref", "secrets"),
    ("settings.defaults.engine", "engines"),
    ("settings.ui.display_timezone", "timezones"),
    ("packs.enabled", "packs"),
)
"""``(path pattern, list name)``; ``*`` matches one path segment."""


def choices_for(path: str, lists: dict[str, list[str]]) -> list[str] | None:
    """Return the closed list for a dotted profile ``path``, or ``None``.

    Args:
        path: Dotted path of the field (``workspaces.default.engines.duck.type``).
        lists: List name → values, from :func:`collect_lists`.
    """
    parts = path.split(".")
    for pattern, key in CHOICE_PATHS:
        want = pattern.split(".")
        if len(want) == len(parts) and all(w in ("*", p) for w, p in zip(want, parts, strict=True)):
            return list(lists.get(key) or []) or None
    return None


def collect_lists() -> dict[str, list[str]]:
    """Gather the value lists from the live installation.

    Secret *names* only — a secrets file is never opened.
    """
    from zoneinfo import available_timezones

    zones = sorted(t for t in available_timezones() if "/" in t and not t.startswith("Etc/"))
    lists: dict[str, list[str]] = {"timezones": ["UTC", *zones]}
    try:
        from ovid2.packs import discovery
        from ovid2.profiles import checks
        from ovid2.web.services import connections_svc, engines_svc, llms_svc
    except ImportError:
        return lists
    engine_types = [t.type for t in engines_svc.list_engine_types()]
    lists["connection_types"] = [t.type for t in connections_svc.list_connection_types()]
    lists["engine_types"] = engine_types
    lists["engines"] = sorted({e.name for e in engines_svc.list_engines()} | set(engine_types))
    lists["llm_providers"] = [p.provider for p in llms_svc.list_providers()]
    lists["secrets"] = sorted(checks.visible_secret_names())
    lists["packs"] = sorted(p.id for p in discovery.all_packs())
    return lists
