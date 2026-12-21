"""Jinja2 template configuration.

Centralised so route modules can import a single ``templates`` object.
Templates are packaged with the wheel via a ``force-include`` entry in
``pyproject.toml``.

Also registers the web tier's custom Jinja filters. Timestamps are
*stored* everywhere as UTC ISO-8601 strings (e.g.
``2026-08-21T03:13:38.870967+00:00``); the ``localtime`` /
``localdatetime`` / ``localtime_only`` filters convert them to the
operator's configured display timezone (``settings.ui.display_timezone``,
default ``America/New_York``) and render them in a compact, human-
readable form (``2026-08-21 08:13 PM EDT``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi.templating import Jinja2Templates

if TYPE_CHECKING:
    from ovid2.web.auth.deps import AuthContext

_WEB_ROOT: Path = Path(__file__).resolve().parent
_TEMPLATES_DIR: Path = _WEB_ROOT / "templates"
_STATIC_DIR: Path = _WEB_ROOT / "static"

templates: Jinja2Templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))


def _resolve_tz(tz: str | None) -> ZoneInfo:
    """Return a ``ZoneInfo`` for ``tz`` or the configured display tz.

    When ``tz`` is falsy, read ``settings.ui.display_timezone`` from the
    live settings (default ``America/New_York``). Any unresolvable name
    degrades gracefully to UTC so a template render can never 500 on a
    bad timezone.
    """
    name = (tz or "").strip()
    if not name:
        try:
            # Imported lazily to avoid a circular import at module load
            # (settings_svc imports models which is import-cheap, but the
            # service also touches the DB path helpers).
            from ovid2.web.services import settings_svc

            name = settings_svc.get_settings().ui.display_timezone
        except Exception:
            name = "UTC"
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _parse_iso(value: object) -> datetime | None:
    """Best-effort parse of a stored UTC ISO-8601 timestamp.

    Accepts a ``datetime`` (returned as-is, assumed UTC when naive) or an
    ISO-8601 string (with optional trailing ``Z``). Returns ``None`` for
    empty / unparseable input so the calling filter can fall back to the
    raw value.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def localdatetime(value: object, tz: str | None = None) -> str:
    """Render a stored UTC timestamp as ``YYYY-MM-DD hh:mm AM/PM``.

    Example: ``2026-08-21T03:13:38.870967+00:00`` →
    ``2026-08-20 11:13 PM`` (America/New_York).

    The timezone abbreviation is intentionally omitted — operators
    found the trailing ``EDT`` / ``EST`` noisy and the display timezone
    is a fixed per-deployment setting anyway.

    Unparseable input is returned unchanged so mtimes / non-timestamp
    strings pass through harmlessly.
    """
    dt = _parse_iso(value)
    if dt is None:
        return "" if value is None else str(value)
    local = dt.astimezone(_resolve_tz(tz))
    return local.strftime("%Y-%m-%d %I:%M %p").replace(" 0", " ", 1)


def localtime_full(value: object, tz: str | None = None) -> str:
    """Like :func:`localdatetime` but with seconds.

    Example → ``2026-08-20 11:13:38 PM``.
    """
    dt = _parse_iso(value)
    if dt is None:
        return "" if value is None else str(value)
    local = dt.astimezone(_resolve_tz(tz))
    return local.strftime("%Y-%m-%d %I:%M:%S %p")


def localtime_only(value: object, tz: str | None = None) -> str:
    """Render only the wall-clock time-of-day (``hh:mm:ss AM/PM``).

    Used for dense event streams where the date is redundant.
    """
    dt = _parse_iso(value)
    if dt is None:
        return "" if value is None else str(value)
    local = dt.astimezone(_resolve_tz(tz))
    return local.strftime("%I:%M:%S %p")


def localtime_pretty(value: object, tz: str | None = None) -> str:
    """Render a stored UTC timestamp as ``<Mon> <D><ordinal>, <h>:<mm> <AM/PM>``.

    Example: ``2026-09-06T20:30:19+00:00`` → ``Sep 6th, 4:30 PM``
    (America/New_York). The year is intentionally omitted — this filter
    is used on the run-detail console's "Submitted" line where the run
    is unambiguously recent.

    Unparseable input is returned unchanged so non-timestamp strings
    pass through harmlessly.
    """
    dt = _parse_iso(value)
    if dt is None:
        return "" if value is None else str(value)
    local = dt.astimezone(_resolve_tz(tz))
    day = local.day
    # Ordinal suffix — the 11/12/13 teens always take "th".
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    time_part = local.strftime("%I:%M %p").lstrip("0")
    return f"{local.strftime('%b')} {day}{suffix}, {time_part}"


# ``localtime`` is the general-purpose alias used across templates.
templates.env.filters["localtime"] = localdatetime
templates.env.filters["localdatetime"] = localdatetime
templates.env.filters["localtime_full"] = localtime_full
templates.env.filters["localtime_only"] = localtime_only
templates.env.filters["localtime_pretty"] = localtime_pretty


def _current_ctx(request: object) -> AuthContext | None:
    """Resolve the current :class:`AuthContext` for a template render.

    Wrapped defensively: a resolution failure degrades to ``None`` (an
    unauthenticated view) rather than 500-ing the page. When
    ``settings.auth.enabled`` is ``False`` this returns the synthetic
    :data:`~ovid2.web.auth.roles.Role.SYSTEM_ADMIN` bypass context, so
    every capability check below answers ``True`` and today's fully-open
    nav renders unchanged.

    Args:
        request: The Starlette request passed into the template context.

    Returns:
        The resolved ``AuthContext`` or ``None``.
    """
    from starlette.requests import Request

    from ovid2.web.auth import deps

    if not isinstance(request, Request):
        return None
    try:
        return deps.current_user(request)
    except Exception:
        return None


def has_cap(request: object, capability: str) -> bool:
    """Return whether the current request's principal holds ``capability``.

    Registered as a Jinja global so templates can gate UI with
    ``{% if has_cap(request, 'manage_secrets') %}``. ``capability`` is the
    string value of a :class:`~ovid2.web.auth.roles.Capability` member
    (e.g. ``"view_public"``, ``"manage_secrets"``). An unknown capability
    name or an unresolved user yields ``False`` (hide the item).

    Args:
        request: The Starlette request from the template context.
        capability: The capability's string value.

    Returns:
        ``True`` iff a principal is resolved and its role holds the named
        capability.
    """
    from ovid2.web.auth.roles import Capability, has_capability

    ctx = _current_ctx(request)
    if ctx is None:
        return False
    try:
        cap = Capability(capability)
    except ValueError:
        return False
    return has_capability(ctx.role, cap)


def current_user_ctx(request: object) -> AuthContext | None:
    """Return the current principal's ``AuthContext`` for the user chip.

    Registered as a Jinja global so ``base.html`` can render the topbar
    user chip (email + role) and decide whether to show the Logout link.
    Returns ``None`` for an unresolved user.

    Args:
        request: The Starlette request from the template context.

    Returns:
        The resolved ``AuthContext`` or ``None``.
    """
    return _current_ctx(request)


def _auth_enabled() -> bool:
    """Return whether ``settings.auth.enabled`` is set (for the footer text).

    Degrades to ``False`` on any settings-read failure so a bad settings
    file cannot break the page chrome.
    """
    try:
        from ovid2.web.services import settings_svc

        return bool(settings_svc.get_settings().auth.effective_enabled())
    except Exception:
        from ovid2.config.deployment import is_dev

        return not is_dev()


def user_appearance(request: object) -> dict[str, Any]:
    """Return the current person's stored appearance for the pre-paint script.

    Registered as a Jinja global and rendered (``|tojson``) into
    ``_appearance_prepaint.html`` on every full page so the first paint
    already carries the user's theme on any browser. Unresolved visitors
    (the login page) and machine principals (``llm:`` / ``mcp:``) get the
    defaults. Any storage failure degrades to the defaults rather than
    breaking the page chrome.

    Args:
        request: The Starlette request from the template context.

    Returns:
        The appearance document (``theme``, ``colors``, ``appearance``,
        ``saved_themes``).
    """
    from ovid2.web.services import prefs_svc

    ctx = _current_ctx(request)
    if ctx is None or ctx.user_id.startswith(("llm:", "mcp:")):
        return prefs_svc.default_appearance()
    try:
        return prefs_svc.get_appearance(ctx.user_id)
    except Exception:
        return prefs_svc.default_appearance()


def workspace_menu(request: object) -> dict[str, Any]:
    """Return the top-bar workspace switcher model (Jinja global).

    ``{"active": {...} | None, "entries": [...], "can_manage": bool}``.
    Unresolved visitors and agent principals get an empty menu; any
    storage failure degrades to an empty menu rather than breaking the page
    chrome. adr-workspaces.md.
    """
    from ovid2.web.auth.roles import Role
    from ovid2.web.services import workspaces_svc

    empty: dict[str, Any] = {"active": None, "entries": [], "can_manage": False}
    ctx = _current_ctx(request)
    if ctx is None or ctx.user_id.startswith(("llm:", "mcp:")):
        return empty
    try:
        views = workspaces_svc.visible_workspaces(
            ctx.user_id, is_system_admin=ctx.role == Role.SYSTEM_ADMIN
        )
        manage = workspaces_svc.can_manage_members(
            ctx.workspace_id, ctx.user_id, is_system_admin=ctx.role == Role.SYSTEM_ADMIN
        )
    except Exception:
        return empty
    items = [v.to_dict() for v in views]
    active = next((i for i in items if i["workspace_id"] == ctx.workspace_id), None)
    return {"active": active, "entries": items, "can_manage": manage}


def _register_globals() -> None:
    """Register template globals that must be imported lazily.

    :mod:`ovid2.web.auth.csrf` and :mod:`ovid2.web.auth.deps` import the
    session-cookie / settings / user services, which in turn touch the DB
    path helpers; importing them at this module's top level would risk an
    import cycle (route modules import ``templates`` early). Registering
    here — called at module bottom, after ``templates`` is fully built —
    mirrors how the filters above are wired and defers those imports until
    the interpreter has finished loading the web package graph.
    """
    from ovid2.web.auth import csrf

    csrf.register_csrf(templates)
    templates.env.globals["has_cap"] = has_cap
    templates.env.globals["current_user_ctx"] = current_user_ctx
    templates.env.globals["auth_enabled"] = _auth_enabled
    templates.env.globals["user_appearance"] = user_appearance
    templates.env.globals["kind_spec"] = kind_spec
    templates.env.globals["workspace_menu"] = workspace_menu
    templates.env.globals["assistant_draft"] = assistant_draft
    templates.env.globals["assistant_active_plan"] = assistant_active_plan
    templates.env.globals["voice_enabled"] = voice_enabled


def voice_enabled() -> bool:
    """``True`` when the Voice page is turned on (settings.voice.enabled)."""
    try:
        from ovid2.web.services import settings_svc

        return bool(settings_svc.get_settings().voice.enabled)
    except Exception:  # a settings problem must never break page rendering
        return False


def assistant_draft(request: object) -> dict[str, Any] | None:
    """Return the caller's assistant draft for this page, or ``None`` (Jinja global).

    Degrades to ``None`` on any failure so a bad draft id or DB hiccup
    never breaks the page chrome.
    """
    try:
        from ovid2.web.services import assistant_drafts_svc

        return assistant_drafts_svc.page_prefill(request)
    except Exception:
        return None


def assistant_active_plan(request: object) -> dict[str, Any] | None:
    """Return the caller's newest active assistant plan, or ``None`` (Jinja global)."""
    ctx = _current_ctx(request)
    if ctx is None or ctx.user_id.startswith(("llm:", "mcp:")):
        return None
    try:
        from ovid2.web.auth.roles import Capability, has_capability
        from ovid2.web.services import assistant_plans_svc

        if not has_capability(ctx.role, Capability.USE_LLM):
            return None
        plans = assistant_plans_svc.list_active(ctx.user_id)
    except Exception:
        return None
    return plans[0] if plans else None


def kind_spec(kind: str | None) -> dict[str, Any]:
    """Return the browser-facing run-kind flags for ``kind`` (Jinja global).

    UI rule U1 on read-only pages: ``{% set ks = kind_spec(cfg.kind) %}``
    then ``{% if ks.uses_cdm %}…`` — the same flags
    ``static/field_visibility.js`` reads. Unknown kinds return ``{}``
    (every gated row is then hidden only if its flag is falsy).
    """
    from ovid2.web.kinds import get_kind, kind_flags

    spec = get_kind(kind)
    return kind_flags(spec) if spec is not None else {}


_register_globals()


def templates_dir() -> Path:
    """Return the absolute path to the packaged templates directory."""
    return _TEMPLATES_DIR


def static_dir() -> Path:
    """Return the absolute path to the packaged static directory."""
    return _STATIC_DIR
