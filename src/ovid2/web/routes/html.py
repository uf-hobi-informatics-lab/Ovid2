"""HTML pages — dashboard, health, addresses, runs.

Each route renders a Jinja2 template extending ``base.html``. HTMX
``hx-get`` targets return smaller partials (``_*.html``) so the browser
can swap only what changed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ovid2.config.settings import DOCKER_IMAGE
from ovid2.web.auth.csrf import require_csrf
from ovid2.web.auth.deps import require_capability
from ovid2.web.auth.roles import Capability, Role
from ovid2.web.models import (
    AddressWrite,
    ConnectionDetail,
    ConnectionTestReport,
    ConnectionWrite,
    EngineDetail,
    EngineTestReport,
    EngineWrite,
    FormatterWrite,
    GlobalSettings,
    JobSubmitRequest,
    MapperWrite,
    PipelineConfigSummary,
    PipelineTrigger,
    PipelineWrite,
    ScaffoldPipelineRequest,
    SecretWrite,
    SettingsAdmin,
    SettingsDefaults,
    SettingsNotifications,
    SettingsRetention,
    SettingsUi,
    SettingsWorker,
    normalize_kind,
)
from ovid2.web.routes._say import go_to, not_here
from ovid2.web.services import (
    addresses_svc,
    assistant_drafts_svc,
    builder_svc,
    cdms_svc,
    connections_svc,
    dataspace_svc,
    engines_svc,
    events_svc,
    formatters_svc,
    fs_svc,
    health_report_svc,
    health_svc,
    install_svc,
    jobs_svc,
    mappers_svc,
    pipeline_inspect_svc,
    pipelines_meta_svc,
    pipelines_svc,
    rename_svc,
    runs_svc,
    secrets_svc,
    settings_svc,
    templates_svc,
    timeline_svc,
    transforms_svc,
    users_svc,
)
from ovid2.web.settings import DASHBOARD_POLL_MS, RUN_EVENTS_POLL_MS
from ovid2.web.templating import templates

if TYPE_CHECKING:
    from ovid2.cdm.handle import CdmHandle

logger = logging.getLogger(__name__)


def _rename_from_form(kind: str, name: str, form: Any) -> str:
    """Apply the edit form's *Name* field; return the item's name now.

    An edit page shows Name pre-filled with the current name; a different
    value renames the item and every reference to it first
    (:func:`rename_svc.rename`), then the page saves its other fields under
    the new name.

    Raises:
        rename_svc.RenameError: When the rename is refused (nothing changed).
    """
    new = str(form.get("name") or "").strip()
    if not new or new == name:
        return name
    rename_svc.rename(kind, name, new, actor="web")
    return new


router = APIRouter()


# ---------------------------------------------------------------------------
# Dashboard (``/``)
#
# ``/`` is the Dashboard. The former terminal-styled console
# landing page was removed; ``/dashboard`` permanently redirects here so
# old bookmarks keep working. The Ctrl-K command palette (``cmdk.js``)
# is built client-side from the RBAC-filtered nav drawer, so no
# server-side palette roster is needed. Every route here stays
# ``include_in_schema=False`` so the OpenAPI snapshot is unaffected.
# ---------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard(request: Request) -> HTMLResponse:
    """Render the Dashboard — the control panel's landing page."""
    return templates.TemplateResponse(
        request, "dashboard.html", {**_dashboard_context(), "poll_ms": DASHBOARD_POLL_MS}
    )


def _dashboard_context() -> dict[str, Any]:
    """Return what the Dashboard shows, on the page and on every re-read."""
    return {"health": health_svc.collect_health(), "activity": runs_svc.activity()}


@router.get("/dashboard", include_in_schema=False)
def dashboard_legacy_redirect() -> RedirectResponse:
    """Permanently redirect the old ``/dashboard`` URL to ``/``."""
    return RedirectResponse(url="/", status_code=308)


@router.get("/partials/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard_partial(request: Request) -> HTMLResponse:
    """HTMX polling target — the numbers and the lists of the Dashboard."""
    return templates.TemplateResponse(request, "_dashboard_body.html", _dashboard_context())


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@router.get("/health", response_class=HTMLResponse, include_in_schema=False)
def health_page(request: Request) -> HTMLResponse:
    """Render the doctor report page."""
    return templates.TemplateResponse(
        request, "health.html", {"health": health_svc.collect_health()}
    )


# ---------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------


@router.get("/addresses", response_class=HTMLResponse, include_in_schema=False)
def addresses_page(request: Request) -> HTMLResponse:
    """Storage hub, *Locations* tab: every saved input / output location.

    A location (address) is a storage account plus the exact place a run
    reads from or writes to. Most are created by the shared location
    picker; this tab lists, tests and edits them (rule U5).
    """
    return templates.TemplateResponse(
        request,
        "addresses.html",
        {
            "addresses": addresses_svc.list_addresses(),
            # A location is what its storage account is.
            "types": {c.name: c.type for c in connections_svc.list_connections()},
        },
    )


# ---------------------------------------------------------------------------
# Addresses — CRUD (W4, connection-first UI)
#
# Route ordering matters: FastAPI matches routes in insertion order and
# ``/addresses/new`` would collide with ``/addresses/{name}`` unless
# declared first.
#
# The create flow is one form in two addresses:
#
#   1. GET  /addresses/new         → the name and the storage account.
#   2. GET  /addresses/new/step2   → the same, with that account's fields.
#   3. POST /addresses             → persist.
#
# Edit flow branches by shape:
#
#   * W7 rows (``{connection, location}``) render ``address_new_form.html``.
#   * Legacy rows (``{src_name, src_args}``) still use the original
#     ``address_edit.html`` and show a "convert" banner.
# ---------------------------------------------------------------------------


_ADDRESS_KNOWN_KEYS: dict[str, tuple[str, ...]] = {
    "disc": ("path",),
    "snowflake": (
        "account",
        "user",
        "password",
        "warehouse",
        "database",
        "schema",
        "role",
        "private_key",
        "private_key_passphrase",
    ),
}


def _keep_draft(url: str, form: Any) -> str:
    """Carry an assistant draft id across an error redirect.

    The draft page re-fills its form from the draft, so a validation
    error does not lose what the assistant pre-filled.
    """
    try:
        draft_id = str((form or {}).get(assistant_drafts_svc.FORM_FIELD) or "")
    except AttributeError:
        return url
    if not draft_id.isalnum() or len(draft_id) > 64:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{assistant_drafts_svc.FORM_FIELD}={draft_id}"


def _get_location_spec(conn_type: str) -> list[dict[str, object]]:
    """Return the location field descriptors for a connection type.

    Wraps :func:`ovid2.connections.registry.location_field_spec` in a
    defensive ``try`` so an unknown type (e.g. a corrupted connection
    file) surfaces as an empty form rather than a 500.
    """
    from ovid2.connections.registry import location_field_spec

    try:
        return location_field_spec(conn_type)
    except KeyError:
        return []


@router.get("/addresses/new", response_class=HTMLResponse, include_in_schema=False)
def address_new_pick_connection(
    request: Request,
    error: str | None = None,
) -> HTMLResponse:
    """Start a new location: its name and its storage account.

    Choosing the account loads :func:`address_new_step2`, the same form
    with the fields its type has. Without any storage account the page
    points at ``/connections/new``.
    """
    return _new_location_page(request, None, error)


def _new_location_page(
    request: Request, account: ConnectionDetail | None, error: str | None
) -> HTMLResponse:
    """Render the "new location" form, with the place's fields once the account is known."""
    return templates.TemplateResponse(
        request,
        "address_new_form.html",
        {
            "mode": "new",
            "name": "",
            "accounts": connections_svc.list_connections(),
            "connection": account,
            "location_spec": _get_location_spec(account.type) if account else [],
            "location": {},
            "error": error,
        },
    )


@router.get(
    "/addresses/new/step2",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
)
def address_new_step2(
    request: Request,
    connection: str = "",
    error: str | None = None,
) -> HTMLResponse | RedirectResponse:
    """The "new location" form for the chosen storage account.

    Args:
        connection: Filename stem of an existing connection.
        error: Optional error text carried across a POST redirect.
    """
    if not connection:
        return go_to("/addresses/new")
    detail = connections_svc.get_connection(connection)
    if detail is None:
        return go_to("/addresses/new", error=f"There is no storage account called '{connection}'.")
    return _new_location_page(request, detail, error)


def _parse_location_form(
    form_body: dict[str, str],
    location_spec: list[dict[str, object]],
) -> dict[str, object]:
    """Extract typed location values from the flat form payload.

    Uses the spec to coerce booleans (checkboxes) and skip blanks so
    the on-disk JSON stays compact — a blank ``schema`` becomes an
    absent key rather than ``"schema": ""``.
    """
    values: dict[str, object] = {}
    for field in location_spec:
        key = str(field["name"])
        form_key = f"loc_{key}"
        raw = form_body.get(form_key, "")
        field_type = str(field.get("type", "str"))
        if field_type == "bool":
            # Unchecked checkboxes are absent from the form entirely.
            # A present key with value "on" (browser default) or a
            # truthy string means checked.
            if form_key in form_body:
                values[key] = str(raw).lower() in {"on", "true", "1", "yes"}
            else:
                values[key] = False
        elif field_type == "int":
            raw_stripped = str(raw).strip()
            if raw_stripped:
                try:
                    values[key] = int(raw_stripped)
                except ValueError:
                    values[key] = raw_stripped  # let the service raise if it cares
        else:
            raw_stripped = str(raw).strip()
            if raw_stripped:
                values[key] = raw_stripped
    return values


def _parse_kv_form(form_body: dict[str, str]) -> dict[str, str]:
    """Parse a form of paired ``arg_key_N`` / ``arg_val_N`` fields.

    Retained for the legacy edit form, which continues to render the
    free-form key/value grid for pre-W7 configs.
    """
    pairs: dict[str, str] = {}
    for key, value in form_body.items():
        if not key.startswith("arg_key_"):
            continue
        idx = key.removeprefix("arg_key_")
        val = form_body.get(f"arg_val_{idx}", "")
        key_name = value.strip()
        if not key_name:
            continue
        pairs[key_name] = val
    return pairs


@router.post(
    "/addresses",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
async def address_create_post(request: Request) -> RedirectResponse:
    """Handle the step-2 "new address" form submission.

    Only accepts the W7 shape (``{connection, location}``) — legacy
    creates are refused server-side (see
    :func:`addresses_svc.write_address`). On validation error we
    bounce back to step 2 so the operator does not lose their inputs.
    """
    form = dict(await request.form())
    name = str(form.get("name", "")).strip()
    connection_name = str(form.get("connection", "")).strip()

    detail = connections_svc.get_connection(connection_name) if connection_name else None
    if detail is None:
        return go_to("/addresses/new", error="Choose a storage account first.")
    location_spec = _get_location_spec(detail.type)
    location = _parse_location_form({k: str(v) for k, v in form.items()}, location_spec)

    try:
        payload = AddressWrite(connection=connection_name, location=location)
        addresses_svc.write_address(name, payload, actor="web", create_only=True)
    except (addresses_svc.AddressError, ValueError) as exc:
        step = _keep_draft(f"/addresses/new/step2?connection={connection_name}", form)
        return go_to(step, error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/addresses/{name}", flash="Saved.")


@router.get(
    "/addresses/{name}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def address_edit_page(
    request: Request,
    name: str,
    error: str | None = None,
) -> HTMLResponse:
    """Render the edit form for an existing address.

    Branches on shape: W7 rows use the location-only form; legacy
    rows retain the free-form key/value grid so their credentials
    stay editable through the web tier.
    """
    detail = addresses_svc.get_address(name)
    if detail is None:
        raise not_here("location", name)

    if addresses_svc.is_legacy_shape(detail):
        return templates.TemplateResponse(
            request,
            "address_edit.html",
            {
                "mode": "edit",
                "name": name,
                "src_name": detail.src_name,
                "src_args": detail.src_args,
                "known_keys": _ADDRESS_KNOWN_KEYS,
                "error": error,
            },
        )

    # W7 shape: render the location-only form.
    assert detail.connection is not None  # narrowed by is_legacy_shape check
    conn_detail = connections_svc.get_connection(detail.connection)
    location_spec = _get_location_spec(conn_detail.type) if conn_detail is not None else []
    return templates.TemplateResponse(
        request,
        "address_new_form.html",
        {
            "mode": "edit",
            "name": name,
            "connection": conn_detail,
            "location_spec": location_spec,
            "location": detail.location or {},
            "error": error,
        },
    )


@router.post(
    "/addresses/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def address_delete_post(request: Request, name: str) -> RedirectResponse:
    """Delete an address config and return to the index."""
    try:
        addresses_svc.delete_address(name, actor="web")
    except addresses_svc.AddressError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to("/addresses", flash=f"Deleted {name}.")


@router.get("/addresses/{name}", response_class=HTMLResponse, include_in_schema=False)
def address_detail_page(request: Request, name: str) -> HTMLResponse:
    """Render one location: where it is, who uses it, its settings (masked)."""
    detail = addresses_svc.get_address(name)
    return templates.TemplateResponse(
        request,
        "address_detail.html",
        {
            "address": detail,
            "name": name,
            "is_legacy": addresses_svc.is_legacy_shape(detail),
            "fields": _get_location_spec(detail.src_name) if detail else [],
            "pipelines": _pipelines_where(lambda p: name in (p.input_address, p.output_address)),
        },
    )


@router.post(
    "/addresses/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
async def address_update_post(request: Request, name: str) -> RedirectResponse:
    """Handle the address edit form submission (PUT semantics).

    Accepts both shapes so legacy rows stay editable. The connection-
    shape branch uses the ``loc_*`` field naming scheme emitted by
    :file:`address_new_form.html`; the legacy branch continues to
    read the paired ``arg_key_N`` / ``arg_val_N`` grid.
    """
    form = dict(await request.form())
    form_str = {k: str(v) for k, v in form.items()}
    try:
        name = _rename_from_form("address", name, form_str)
    except rename_svc.RenameError as exc:
        return go_to(f"/addresses/{name}/edit", error=exc)
    connection_name = form_str.get("connection", "").strip()

    if connection_name:
        detail = connections_svc.get_connection(connection_name)
        if detail is None:
            return go_to(
                f"/addresses/{name}/edit", error="There is no storage account with this name."
            )
        location_spec = _get_location_spec(detail.type)
        location = _parse_location_form(form_str, location_spec)
        payload = AddressWrite(connection=connection_name, location=location)
    else:
        src_name = form_str.get("src_name", "disc").strip()
        src_args = _parse_kv_form(form_str)
        payload = AddressWrite(src_name=src_name, src_args=src_args)

    try:
        addresses_svc.write_address(name, payload, actor="web")
    except (addresses_svc.AddressError, ValueError) as exc:
        return go_to(f"/addresses/{name}/edit", error=exc)
    assistant_drafts_svc.complete_from_form(request, form_str, {"name": name})
    return go_to(f"/addresses/{name}", flash="Saved.")


# ---------------------------------------------------------------------------
# Secrets (W4)
#
# Same route-ordering rule as addresses: static paths precede parameterised.
# ---------------------------------------------------------------------------


@router.get("/secrets", response_class=HTMLResponse, include_in_schema=False)
def secrets_index(request: Request) -> HTMLResponse:
    """List every secret file under the user-scoped ``secrets.d/``."""
    return templates.TemplateResponse(
        request,
        "secrets.html",
        {"secrets": secrets_svc.list_secrets(), "used_by": secrets_svc.used_by()},
    )


@router.get("/secrets/new", response_class=HTMLResponse, include_in_schema=False)
def secret_new_page(
    request: Request,
    error: str | None = None,
) -> HTMLResponse:
    """Render the "new secret" form."""
    return templates.TemplateResponse(
        request,
        "secret_edit.html",
        {
            "mode": "new",
            "name": "",
            "detail": None,
            "error": error,
        },
    )


@router.post(
    "/secrets",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_SECRETS))],
)
async def secret_create_post(
    request: Request, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Handle the "new secret" form."""
    form = dict(await request.form())
    name = str(form.get("name", "")).strip()
    values = _parse_kv_form({k: str(v) for k, v in form.items()})
    try:
        payload = SecretWrite(values=values)
        secrets_svc.write_secret(name, payload, actor="web", create_only=True)
    except (secrets_svc.SecretError, ValueError) as exc:
        return go_to("/secrets/new", error=exc)
    return go_to("/secrets", flash=f"Saved {name}.")


@router.get(
    "/secrets/{name}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def secret_edit_page(
    request: Request,
    name: str,
    error: str | None = None,
) -> HTMLResponse:
    """Render the edit form for an existing secret (keys only — no values)."""
    detail = secrets_svc.get_secret(name)
    if detail is None:
        raise not_here("secret", name)
    return templates.TemplateResponse(
        request,
        "secret_edit.html",
        {
            "mode": "edit",
            "name": name,
            "detail": detail,
            "error": error,
        },
    )


@router.post(
    "/secrets/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_SECRETS))],
)
def secret_delete_post(
    request: Request, name: str, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Delete a secret file and return to the index."""
    try:
        secrets_svc.delete_secret(name, actor="web")
    except secrets_svc.SecretError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to("/secrets", flash=f"Deleted {name}.")


@router.post(
    "/secrets/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_SECRETS))],
)
async def secret_update_post(
    request: Request, name: str, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Handle the secret edit form (PUT semantics)."""
    form = dict(await request.form())
    values = _parse_kv_form({k: str(v) for k, v in form.items()})
    try:
        payload = SecretWrite(values=values)
        secrets_svc.write_secret(name, payload, actor="web")
    except (secrets_svc.SecretError, ValueError) as exc:
        return go_to(f"/secrets/{name}/edit", error=exc)
    return go_to("/secrets", flash=f"Saved {name}.")


# ---------------------------------------------------------------------------
# Users (W6) — admin user management (todo 18)
#
# Admin-only page listing every ``web_users`` row with activate / set-role /
# disable / enable actions. The read route is gated with
# ``require_capability(MANAGE_USERS)`` (security never relies on nav hiding);
# every mutation form carries the CSRF token and its POST route depends on
# ``require_csrf``. Only email / name / role / status / last_login are shown —
# never session ids, issuer / subject internals, or break-glass hashes.
# ---------------------------------------------------------------------------

#: Roles an admin may assign through the UI (``pending`` is never assignable).
_ASSIGNABLE_ROLES: tuple[Role, ...] = (
    Role.SYSTEM_ADMIN,
    Role.PIPELINE_OPERATOR,
    Role.VIEWER,
    Role.GUEST,
)


def _parse_assignable_role(raw: str) -> Role:
    """Parse a submitted role string into an assignable :class:`Role`.

    Args:
        raw: The raw ``role`` form value.

    Returns:
        The resolved role.

    Raises:
        users_svc.UserError: If ``raw`` is not a recognised role or resolves
            to :data:`~ovid2.web.auth.roles.Role.PENDING` (never assignable).
    """
    try:
        role = Role(raw.strip())
    except ValueError as exc:
        raise users_svc.UserError(f"Invalid role: {raw!r}") from exc
    if role not in _ASSIGNABLE_ROLES:
        raise users_svc.UserError(f"Role not assignable: {role.value}")
    return role


@router.get(
    "/users",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_USERS))],
)
def users_index(request: Request, error: str | None = None) -> HTMLResponse:
    """List every web user with a pending-approvals highlight (admin-only).

    Args:
        request: The inbound request.
        error: Optional error message surfaced via the redirect query param.

    Returns:
        The rendered ``users.html`` page.
    """
    from ovid2.web.services import workspaces_svc

    users = users_svc.list_users()
    pending = [u for u in users if u["status"] == "pending"]
    # Workspaces each user belongs to (adr-workspaces.md), for the column
    # linking to each workspace's members page.
    names = {w["workspace_id"]: w["display_name"] for w in workspaces_svc.list_workspaces()}
    memberships = {
        u["user_id"]: [
            {"workspace_id": ws, "display_name": names.get(ws, ws)}
            for ws in workspaces_svc.user_workspace_ids(u["user_id"])
        ]
        for u in users
    }
    return templates.TemplateResponse(
        request,
        "users.html",
        {
            "users": users,
            "pending": pending,
            "roles": [r.value for r in _ASSIGNABLE_ROLES],
            "memberships": memberships,
            "error": error,
        },
    )


@router.post(
    "/users/{user_id}/activate",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_USERS))],
)
def user_activate_post(
    request: Request,
    user_id: str,
    role: str = Form(...),
    _csrf: None = Depends(require_csrf),
) -> RedirectResponse:
    """Activate a pending user with the submitted role.

    Args:
        request: The inbound request.
        user_id: The target user's identifier.
        role: The role to assign (form field).
        _csrf: CSRF guard dependency.

    Returns:
        A 303 redirect back to ``/users`` (with ``?error=`` on failure).
    """
    try:
        users_svc.activate(user_id, _parse_assignable_role(role), actor="web")
    except users_svc.UserError as exc:
        return go_to("/users", error=exc)
    return go_to("/users", flash="The account is enabled.")


@router.post(
    "/users/{user_id}/role",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_USERS))],
)
def user_role_post(
    request: Request,
    user_id: str,
    role: str = Form(...),
    _csrf: None = Depends(require_csrf),
) -> RedirectResponse:
    """Change a user's role.

    Args:
        request: The inbound request.
        user_id: The target user's identifier.
        role: The new role (form field).
        _csrf: CSRF guard dependency.

    Returns:
        A 303 redirect back to ``/users`` (with ``?error=`` on failure).
    """
    try:
        users_svc.set_role(user_id, _parse_assignable_role(role), actor="web")
    except users_svc.UserError as exc:
        return go_to("/users", error=exc)
    return go_to("/users", flash="The role is changed.")


@router.post(
    "/users/{user_id}/disable",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_USERS))],
)
def user_disable_post(
    request: Request,
    user_id: str,
    _csrf: None = Depends(require_csrf),
) -> RedirectResponse:
    """Disable a user (last-admin guarded).

    Args:
        request: The inbound request.
        user_id: The target user's identifier.
        _csrf: CSRF guard dependency.

    Returns:
        A 303 redirect back to ``/users`` (with ``?error=`` on failure).
    """
    try:
        users_svc.disable(user_id, actor="web")
    except users_svc.UserError as exc:
        return go_to("/users", error=exc)
    return go_to("/users", flash="The account is disabled.")


@router.post(
    "/users/{user_id}/enable",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_USERS))],
)
def user_enable_post(
    request: Request,
    user_id: str,
    _csrf: None = Depends(require_csrf),
) -> RedirectResponse:
    """Re-enable a disabled user.

    Args:
        request: The inbound request.
        user_id: The target user's identifier.
        _csrf: CSRF guard dependency.

    Returns:
        A 303 redirect back to ``/users`` (with ``?error=`` on failure).
    """
    try:
        users_svc.enable(user_id, actor="web")
    except users_svc.UserError as exc:
        return go_to("/users", error=exc)
    return go_to("/users", flash="The account is enabled.")


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


@router.get("/runs", response_class=HTMLResponse, include_in_schema=False)
def runs_page(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: str | None = None,
    pipeline: str | None = None,
    q: str | None = None,
    selected: str | None = None,
) -> Response:
    """Render the run history, newest first.

    ``?selected=<run>`` is the address the page had while a run opened beside
    the list: it leads to that run's own page.
    """
    if selected:
        return RedirectResponse(url=f"/runs/{quote(selected)}", status_code=302)
    return templates.TemplateResponse(
        request,
        "runs.html",
        {
            "runs": runs_svc.list_runs(
                limit=limit, offset=offset, status=status, pipeline=pipeline, text=q
            ),
            "status": status,
            "pipeline": pipeline,
            "text": q,
            "pipeline_names": _run_filter_pipelines(),
        },
    )


def _run_filter_pipelines() -> list[str]:
    """Return the names the runs-page pipeline filter offers (UI rule U2).

    Every saved pipeline, its package or job label, and every installed
    package — what a run can be filtered by (:func:`runs_svc.list_runs`).
    """
    names = set(pipelines_meta_svc.discover_pipelines())
    for config in pipelines_svc.list_pipelines():
        names.update(n for n in (config.name, config.pipeline) if n)
    return sorted(names, key=str.casefold)


@router.get("/partials/runs/list", response_class=HTMLResponse, include_in_schema=False)
def runs_list_partial(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: str | None = None,
    pipeline: str | None = None,
    q: str | None = None,
    view: Literal["rows", "side"] = "rows",
) -> HTMLResponse:
    """Return one page of run rows, without the page around them.

    ``view`` is where they go: the Runs page, or the list beside an open run.

    The last row fetches the next page when it scrolls into view, and
    ``static/runs_list.js`` re-reads the rows whose run moved on.
    """
    response = runs_svc.list_runs(
        limit=limit, offset=offset, status=status, pipeline=pipeline, text=q
    )
    return templates.TemplateResponse(
        request,
        "_run_side_rows.html" if view == "side" else "_runs_list_rows.html",
        {"runs": response, "status": status, "pipeline": pipeline, "text": q},
    )


def _now_epoch_ms() -> int:
    """Server wall-clock in epoch milliseconds (UTC)."""
    from datetime import datetime

    return int(datetime.now(UTC).timestamp() * 1000)


def _form_text(value: object) -> str:
    """Return a form field as text; non-text values (uploads) become ``""``.

    ``""`` is the "empty" case callers already handle by falling back to
    their numeric default.
    """
    return value if isinstance(value, str) else ""


def _str_list_or_none(value: object) -> list[str] | None:
    """Coerce an ``extra_args`` selection into a clean ``list[str]``.

    Returns ``None`` for absent / empty selections so the checks console
    falls back to the whole check catalogue rather than seeding an empty
    (and therefore always-queued) roster.
    """
    if not isinstance(value, (list, tuple)):
        return None
    out = [str(v) for v in value if str(v).strip()]
    return out or None


def _iso_to_epoch_ms(value: str | None) -> int | None:
    """Parse an ISO-8601 timestamp into epoch milliseconds.

    The web tier stores ``submitted_at`` / ``started_at`` / ``ended_at``
    as ISO-8601 UTC strings (see ``jobs_svc._now_iso``). The run-detail
    elapsed clock needs a numeric epoch anchor so it can resume across
    page refreshes rather than restarting from page-load time. Returns
    ``None`` for missing / unparseable input so the template can fall
    back to "not started yet".
    """
    if not value:
        return None
    from datetime import datetime

    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1000)


@router.get("/runs/{identifier}", response_class=HTMLResponse, include_in_schema=False)
def run_detail_page(
    request: Request,
    identifier: str,
    flash: str | None = None,
) -> HTMLResponse:
    """Render one run's page.

    ``identifier`` may be either a ``batch_id`` or an ``instance_id``
    (event log). A ``X-Requested-With: fetch`` GET, sent by ``live.js``
    when another run is opened, gets the run without the page and the list
    of runs around it, to be swapped in without a reload.
    """
    context = _run_detail_context(identifier)
    # ``flash`` is accepted so existing redirect URLs don't break, but the
    # page itself already says what the run is doing.
    context["flash"] = flash
    if request.headers.get("X-Requested-With") == "fetch":
        return templates.TemplateResponse(request, "run_detail.html", context)
    context["runs"] = runs_svc.list_runs(limit=50, offset=0)
    context["pipeline_names"] = _run_filter_pipelines()
    return templates.TemplateResponse(request, "run.html", context)


def _run_detail_context(identifier: str) -> dict[str, object]:
    """Build the render context of a run's page for ``identifier``.

    ``identifier`` may be a ``batch_id`` or an ``instance_id``. We resolve
    the run row when the former matches and always pass the identifier
    through as the event-stream cursor. When the identifier maps to a
    web-tier job, we also fetch that record so the page can show its name,
    its flow, its Cancel / Rerun button and the elapsed anchors.
    """
    run = runs_svc.get_run(identifier)
    instance_id = run.instance_id if run and run.instance_id else identifier
    job = jobs_svc.get_job_by_instance(instance_id)
    # Engine lives on the nested ``extra_args`` payload, not as a
    # top-level JobDetail field (see jobs_svc.submit).
    engine = None
    if job and isinstance(job.extra_args, dict):
        engine = job.extra_args.get("engine")
    # Determine the run kind so the console can switch between the
    # per-table view (etl / analysis) and the per-check view
    # (health / dq_checks, which run the identical HealthCheckRunner and
    # emit check.* events). Default to ``etl`` for legacy jobs with no kind.
    run_kind = "etl"
    if job and isinstance(job.extra_args, dict):
        from ovid2.web.models import normalize_kind

        run_kind = normalize_kind(job.extra_args.get("kind"))
    # For health / dq_checks runs, surface the check *selection*
    # (parts / packages / checks, stored on ``extra_args`` by jobs_svc)
    # so the live console can pre-seed the full check roster before any
    # ``check.started`` event arrives — the checks-console analogue of
    # the tables console's ``data-planned-tables``. Absent / default
    # selections stay ``None`` and the browser falls back to the whole
    # catalogue.
    check_parts: list[str] | None = None
    check_packages: list[str] | None = None
    check_checks: list[str] | None = None
    if job and isinstance(job.extra_args, dict) and run_kind in ("health", "dq_checks"):
        ea = job.extra_args
        check_parts = _str_list_or_none(ea.get("parts"))
        check_packages = _str_list_or_none(ea.get("packages"))
        check_checks = _str_list_or_none(ea.get("checks"))
    # Whether a data-health report artifact exists for this run — drives
    # the Report button and the health console.
    report_available = health_report_svc.report_available(instance_id)
    # The saved pipeline the run was started from: the run's name, as in
    # the Runs list (a run keeps it when the pipeline is renamed or gone).
    saved_name = str(job.extra_args.get("config") or "") if job else ""
    still_saved = bool(saved_name) and pipelines_svc.get_pipeline(saved_name) is not None
    # Its package; for a kind without one (copy, health) this is a label.
    package = (job.pipeline if job else None) or (run.pipeline if run else None) or ""
    # Anchor the elapsed clock to the real job start so a page refresh
    # resumes the timer instead of restarting from zero. Fall back to
    # the scheduler tracker's processing-start when the web job hasn't
    # recorded ``started_at`` yet.
    started_iso = None
    ended_iso = None
    if job:
        started_iso = job.started_at
        ended_iso = job.ended_at
    if not started_iso and run and getattr(run, "processing_start", None):
        started_iso = run.processing_start
    # The operator's display timezone. Server-rendered timestamps use
    # the Jinja ``localtime`` filters; the live console formats event
    # ``ts`` values client-side, so we hand the IANA zone name to the
    # browser via a data-attribute. Degrade to UTC so a bad setting can
    # never break the render.
    try:
        display_tz = settings_svc.get_settings().ui.display_timezone
    except Exception:
        display_tz = "UTC"
    # Saved per-table / per-check times, embedded so every clock starts
    # from its real start / end the moment the page opens (instead of
    # ticking from page load until the event replay catches up).
    from ovid2.web.services import run_items_svc

    run_live = job is None or job.status in ("queued", "running")
    run_item_times = run_items_svc.times_for_page(
        instance_id,
        live=run_live,
        job_status=job.status if job else None,
        ended_at=job.ended_at if job else None,
    )
    return {
        "run": run,
        "run_item_times": run_item_times,
        "job": job,
        "identifier": identifier,
        "instance_id": instance_id,
        "poll_ms": RUN_EVENTS_POLL_MS,
        "engine": engine,
        "run_name": saved_name or package or identifier,
        "saved_pipeline": saved_name if still_saved else "",
        "package": package if package in set(pipelines_meta_svc.discover_pipelines()) else "",
        "links": _flow_links(job.input_address, engine, job.output_address) if job else {},
        "started_at_ms": _iso_to_epoch_ms(started_iso),
        "ended_at_ms": _iso_to_epoch_ms(ended_iso),
        "server_now_ms": _now_epoch_ms(),
        "display_tz": display_tz,
        "run_kind": run_kind,
        "report_available": report_available,
        "check_parts": check_parts,
        "check_packages": check_packages,
        "check_checks": check_checks,
        "check_as_of": str(job.extra_args.get("as_of") or "") if job else "",
        "check_previous": str(job.extra_args.get("prev_input_address") or "") if job else "",
        "queue": jobs_svc.queue_position(job.job_id) if job else None,
    }


@router.get("/runs/{instance_id}/report", response_class=HTMLResponse, include_in_schema=False)
def run_report_page(request: Request, instance_id: str) -> HTMLResponse:
    """Render the data-health report of a run.

    Reads the JSON report artifact via :mod:`health_report_svc` (the
    sanctioned pipeline→web hand-off). Returns 404 when the run produced
    no report (e.g. it was an ETL run, or the health run hasn't finished
    writing the artifact yet).
    """
    report = health_report_svc.get_report(instance_id)
    if report is None:
        raise HTTPException(status_code=404, detail="This run left no health report.")
    # The run's own page has its name and its engine; a run from the command
    # line has neither, only the package the report names.
    job = jobs_svc.get_job_by_instance(instance_id)
    extra = (job.extra_args or {}) if job else {}
    engine = extra.get("engine")
    return templates.TemplateResponse(
        request,
        "health_report.html",
        {
            "instance_id": instance_id,
            "run_name": extra.get("config") or report.get("pipeline") or instance_id,
            "engine": engine,
            "links": _flow_links(report.get("input_address"), engine, report.get("output_address")),
            "report": report,
            "summary": report.get("summary") or {},
            "checks": report.get("checks") or [],
        },
    )


@router.get(
    "/partials/runs/{instance_id}/events",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def run_events_partial(
    request: Request,
    instance_id: str,
    after: int = Query(0, ge=0),
) -> HTMLResponse:
    """HTMX polling target — appends new event rows below the previous batch."""
    page = events_svc.read_page(instance_id, after=after)
    return templates.TemplateResponse(request, "_run_events.html", {"page": page})


@router.get(
    "/partials/runs/{instance_id}/timeline",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def run_timeline_partial(request: Request, instance_id: str) -> HTMLResponse:
    """HTMX polling target — refreshed stage / table timeline."""
    timeline = timeline_svc.build_timeline(instance_id)
    return templates.TemplateResponse(request, "_run_timeline.html", {"timeline": timeline})


@router.get(
    "/partials/runs/{instance_id}/pulse",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def run_pulse_partial(request: Request, instance_id: str) -> HTMLResponse:
    """Server-rendered pulse + tiles fragment.

    Used for the initial run-detail render (before SSE connects) and
    as the JS-off fallback. The live JS module then upgrades the DOM
    via targeted textContent writes on stable ids.
    """
    from ovid2.web.services import metrics_svc

    sample = metrics_svc.latest(instance_id) or {}
    return templates.TemplateResponse(
        request, "_live_shell.html", {"sample": sample, "instance_id": instance_id}
    )


@router.get(
    "/partials/runs/{instance_id}/status",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def run_job_status_partial(request: Request, instance_id: str) -> HTMLResponse:
    """HTMX polling target — the notice at the top of a run's page.

    It says what a draft or a queued run is waiting for and why a run
    failed, and carries the server's word on the state in a hidden marker
    that ``live.js`` puts on the badge — so a tab left open through the
    run's lifecycle stays right even when the event log says nothing. Once
    the run is over it answers 286, HTMX's word for "stop asking".
    """
    job = jobs_svc.get_job_by_instance(instance_id)
    queue = jobs_svc.queue_position(job.job_id) if job else None
    return templates.TemplateResponse(
        request,
        "_run_job_status.html",
        {
            "job": job,
            "queue": queue,
            "started_at_ms": _iso_to_epoch_ms(job.started_at) if job else None,
            "ended_at_ms": _iso_to_epoch_ms(job.ended_at) if job else None,
            "report_available": health_report_svc.report_available(instance_id),
        },
        status_code=286 if job and job.status in {"done", "failed", "cancelled"} else 200,
    )


@router.get(
    "/partials/runs/list-status",
    response_class=JSONResponse,
    include_in_schema=False,
)
def runs_list_status_partial(
    ids: str = Query("", max_length=8000),
) -> JSONResponse:
    """Return the current state of each requested run (``{instance id: state}``).

    The Runs list is rendered once; ``static/runs_list.js`` polls this
    endpoint (comma-separated ``ids``) for the rows whose run is not over
    and re-reads the ones that moved on.
    """
    wanted = [i.strip() for i in ids.split(",") if i.strip()]
    statuses = jobs_svc.statuses_for_instances(wanted)
    return JSONResponse(
        {iid: runs_svc.list_badge_for_web_status(st) for iid, st in statuses.items()}
    )


# ---------------------------------------------------------------------------
# Pipelines
# ---------------------------------------------------------------------------


@router.get("/pipeline-packages", response_class=HTMLResponse, include_in_schema=False)
def pipeline_packages_page(request: Request) -> HTMLResponse:
    """List every ``ovid2_pipelines.*`` package as cards (rule U4).

    Each card also names the pipelines (run configs) that use the package,
    so an operator sees at a glance which packages are live.
    """
    used_by: dict[str, list[str]] = {}
    try:
        for cfg in pipelines_svc.list_pipelines():
            used_by.setdefault(cfg.pipeline, []).append(cfg.name)
    except (OSError, ValueError) as exc:  # a broken config must not hide the roster
        logger.warning("pipeline_packages: could not list pipeline configs: %s", exc)
    return templates.TemplateResponse(
        request,
        "pipeline_packages.html",
        {"pipelines": pipelines_meta_svc.list_pipelines(), "used_by": used_by},
    )


@router.get("/pipeline-packages/new", response_class=HTMLResponse, include_in_schema=False)
def pipeline_new_page(request: Request, error: str | None = None) -> HTMLResponse:
    """Render the "new package" form: a name and the template to copy.

    A package holds how each table is read, mapped and repaired. A run
    config that uses it is made on ``/pipelines/new``, which can also copy
    a template on the way.

    Registered ahead of ``/pipeline-packages/{name}`` so the literal
    ``new`` segment is not captured by the ``{name}`` path parameter.
    """
    return templates.TemplateResponse(
        request,
        "pipeline_new.html",
        {
            "templates": templates_svc.list_pipeline_templates(),
            "error": error,
        },
    )


@router.post(
    "/pipeline-packages/new",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def pipeline_new_post(request: Request) -> HTMLResponse | RedirectResponse:
    """Scaffold a pipeline from a template, then open the pipeline editor.

    On error the form is re-rendered in place (HTTP 400) with the
    submitted ``name`` / ``template`` preserved, rather than redirecting
    to a blank form.
    """
    form = {k: str(v) for k, v in (await request.form()).items()}
    name = form.get("name", "").strip()
    template_id = form.get("template", "").strip()
    payload = ScaffoldPipelineRequest(name=name, template=template_id or None)
    try:
        result = templates_svc.scaffold_pipeline(payload, actor="web")
    except (templates_svc.ScaffoldError, ValueError) as exc:
        return templates.TemplateResponse(
            request,
            "pipeline_new.html",
            {
                "templates": templates_svc.list_pipeline_templates(),
                "error": str(exc),
                "typed": form,
            },
            status_code=400,
        )
    # Land on the new pipeline's editor hub so the operator personalises
    # its dictionaries / formatters / fixers before wiring storage.
    return go_to(f"/pipeline-packages/{result.name}", flash="The package is made.")


@router.post(
    "/pipeline-packages/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def pipeline_package_delete_post(request: Request, name: str) -> RedirectResponse:
    """Move a pipeline package to the trash (optionally with its run configs).

    Human browser action (CSRF + manage-config + a confirm dialog), like
    ``/pipelines/{name}/delete``; the JSON ``DELETE`` used by agents is
    approval-gated. ``next`` (form field) picks the redirect target.
    """
    from ovid2.web.services import pipeline_packages_svc

    form = await request.form()
    with_configs = str(form.get("with_configs", "")).lower() in {"1", "true", "on", "yes"}
    nxt = str(form.get("next", "") or "/pipeline-packages")
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = "/pipeline-packages"
    try:
        pipeline_packages_svc.delete_package(name, with_configs=with_configs, actor="web")
    except pipeline_packages_svc.PackageInUse as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except pipeline_packages_svc.PackageDeleteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to(nxt, flash=f"Deleted {name}.")


@router.get(
    "/pipeline-packages/{name}/builder",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def pipeline_builder_page(
    request: Request,
    name: str,
    table: str | None = None,
    doc: str | None = None,
) -> HTMLResponse:
    """The pipeline builder: navigate and edit every spec of a package.

    Left — a tree of the package's CDM tables (with per-stage status dots)
    plus package-level documents (transform assignments, private transform
    chains, fixer chains, settings). Centre — a per-table flow graph
    (Source files → Format → Transform → Map → Fix → CDM table). Right —
    the editor with **Form** and **YAML** tabs kept in sync (CodeMirror,
    live-linted through ``POST /api/v1/pipeline-packages/{p}/builder:validate``).

    All reads / writes go through the JSON API (``static/spec_builder.js``);
    this handler renders only the shell and the static inspection.
    """
    try:
        inspection = pipeline_inspect_svc.inspect_package(name).to_dict()
    except LookupError:
        raise not_here("package", name) from None
    pipeline_config = next((s for s in pipelines_svc.list_pipelines() if s.pipeline == name), None)
    return templates.TemplateResponse(
        request,
        "pipeline_builder.html",
        {
            "pipeline": name,
            "inspection": inspection,
            "pipeline_config": pipeline_config,
            "initial_table": table or "",
            "initial_doc": doc or "",
            "can_write": _can_manage_config(request),
        },
    )


@router.get(
    "/navigator",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PIPELINE_DATA))],
)
def navigator_page(
    request: Request,
    p: str | None = None,
    t: str | None = None,
    f: str | None = None,
    node: str | None = None,
    group_by: str = "cdm",
    include_unused: bool = False,
) -> HTMLResponse:
    """The pipeline navigator: the whole workspace as one lane board.

    Three orthogonal layers — storage, compute, algorithms. Every run config
    is one pipeline component (name · shape · material · input → output)
    and every workflow a DAG of those components, in grouped lanes that fit
    the page; cards never expand in place — the dock opens editors, lineage lanes, Data Space samples and the live run
    console (adr-atlas.md). Deep links: ``/navigator?p=<package>&t=<table>
    &f=<FIELD>`` (the historical navigator links) or ``?node=<id>``. The
    graph is embedded at render time so the first paint is complete; the
    rest is read through ``/api/v1/atlas`` by ``static/atlas/atlas.js``.
    ``group_by`` / ``include_unused`` are accepted for old links.
    """
    from datetime import UTC, datetime

    from ovid2.web.kinds import kind_choices
    from ovid2.web.services import atlas_svc
    from ovid2.web.templating import current_user_ctx, has_cap
    from ovid2.workspaces import active_workspace

    del group_by, include_unused
    graph = atlas_svc.build_graph()
    ctx = current_user_ctx(request)
    user_label = (ctx.email or ctx.user_id) if ctx is not None else "you"
    response = templates.TemplateResponse(
        request,
        "navigator.html",
        {
            "nav_active": "navigator",
            "boot": {"graph": graph},
            "kind_choices": kind_choices(),
            "layers": [
                ("algorithm", "Type and package"),
                ("compute", "Engine"),
                ("storage", "Input and output"),
            ],
            "workspace": active_workspace(),
            "initial": {"p": p or "", "t": t or "", "f": f or "", "node": node or ""},
            "can_write": _can_manage_config(request),
            "can_run": bool(has_cap(request, "submit_jobs")),
            "can_view_data": bool(has_cap(request, "view_pipeline_data")),
            "poll_ms": RUN_EVENTS_POLL_MS,
            "server_now_ms": int(datetime.now(UTC).timestamp() * 1000),
            "user_label": str(user_label),
        },
    )
    # The graph is embedded in the page: never let the browser (or its
    # back/forward cache) replay a stale one.
    response.headers["Cache-Control"] = "no-store"
    return response


#: Display labels for the navigator's group-by select (UI rule U2).
_NAVIGATOR_GROUP_LABELS: dict[str, str] = {
    "cdm": "Target CDM",
    "profile": "ETL profile",
    "kind": "Run kind",
    "template": "Template",
    "cdm_profile": "CDM · profile",
}


@router.get("/transforms", response_class=HTMLResponse, include_in_schema=False)
def transforms_library_page(
    request: Request, name: str | None = None, tab: str | None = None
) -> HTMLResponse:
    """The transforms: reusable chains ("UDFs"), or the form of one (``?name=``).

    The list shows the user's chains (``$XDG_CONFIG_HOME/ovid2/transforms``)
    and the shipped ones; ``?tab=operations`` lists what a chain is built from.
    """
    if name:
        return _transform_form(request, name=name)
    return templates.TemplateResponse(
        request,
        "transforms_library.html",
        {
            "tab": "operations" if tab == "operations" else "transforms",
            "transforms": builder_svc.list_library_transforms(),
            "operations": transforms_svc.list_transforms(),
            "can_write": _can_manage_config(request),
        },
    )


@router.get(
    "/transforms/new",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG))],
)
def transform_new_page(
    request: Request, source: str | None = Query(None, alias="from")
) -> HTMLResponse:
    """The form of a new transform, empty or a copy of ``?from=``."""
    return _transform_form(request, copy_of=source or "")


def _transform_form(request: Request, *, name: str = "", copy_of: str = "") -> HTMLResponse:
    """Render the form of one library transform (Form ↔ YAML).

    Args:
        request: The current request.
        name: The transform to open; empty for a new one.
        copy_of: The transform a new one starts from.
    """
    doc: dict[str, Any] | None = None
    try:
        for wanted in (name, copy_of):
            if wanted:
                doc = builder_svc.get_library_transform(wanted)
                if doc is None:
                    raise builder_svc.BuilderError(f"There is no transform called '{wanted}'.")
    except builder_svc.BuilderError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    can_write = _can_manage_config(request)
    scope = str(doc["scope"]) if name and doc else "user"
    return templates.TemplateResponse(
        request,
        "transform_edit.html",
        {
            "name": name,
            "from_name": copy_of,
            "scope": scope,
            "editable": can_write and scope == "user",
            "can_write": can_write,
            "usage": builder_svc.chain_usage(name) if name else [],
            # UI rule U2: each package's tables, for "Use it in".
            "pipeline_tables": {
                p: _cdm_tables_for(None, p) for p in pipelines_meta_svc.discover_pipelines()
            },
        },
    )


@router.get(
    "/reports",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_RUNS))],
)
def reports_library_page(request: Request) -> HTMLResponse:
    """Report Studio library: my / shared / favourite reports + report sources.

    The page is a static shell; ``static/report_library.js`` drives it
    through ``/api/v1/reports`` and ``/api/v1/report-sources``.
    """
    from ovid2.web.templating import has_cap

    return templates.TemplateResponse(
        request,
        "reports.html",
        {
            "can_write": bool(has_cap(request, "run_reports")),
            "initial_source": request.query_params.get("source") or "",
            # UI rule U2: the ingest picker lists finished runs (no free text).
            "ingestable_runs": [
                r
                for r in runs_svc.list_runs(limit=100, offset=0).runs
                if r.instance_id and r.status in ("PROCESSED", "ERROR")
            ],
        },
    )


@router.get(
    "/reports/{report_id}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_RUNS))],
)
def report_studio_page(request: Request, report_id: str) -> HTMLResponse:
    """Report Studio editor / viewer for one report.

    Outline (drag to reorder, eye toggles), canvas in the *report* theme,
    block inspector with the chart gallery, versions, sharing and export.
    ``static/report_studio.js`` loads everything over ``/api/v1``.
    """
    from ovid2.web.services import reports_svc
    from ovid2.web.templating import _current_ctx, has_cap

    ctx = _current_ctx(request)
    if ctx is None:
        raise HTTPException(status_code=401)
    try:
        report = reports_svc.get_report(
            report_id, reports_svc.Principal.of(ctx.user_id, ctx.role.value)
        )
    except reports_svc.ReportNotFound as exc:
        raise not_here("report", report_id) from exc
    return templates.TemplateResponse(
        request,
        "report_studio.html",
        {
            "report": report,
            "can_edit": bool(has_cap(request, "run_reports"))
            and report["permission"] in ("owner", "edit"),
            "is_owner": report["permission"] == "owner",
            # Roles a report can be shared with (U2: a select, not text).
            "shareable_roles": _shareable_roles(),
        },
    )


def _shareable_roles() -> list[str]:
    """Return the role names a report may be shared with (active roles only)."""
    from ovid2.web.auth.roles import Role

    return [r.value for r in Role if r not in (Role.GUEST, Role.PENDING)]


def _can_manage_config(request: Request) -> bool:
    """Return ``True`` when the caller may save specs (MANAGE_CONFIG)."""
    from ovid2.web.templating import has_cap

    return bool(has_cap(request, "manage_config"))


@router.get(
    "/pipeline-packages/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def pipeline_detail_page(request: Request, name: str) -> HTMLResponse:
    """Show one package: the pipelines that use it and what it holds."""
    from ovid2.cdm.registry import resolve_cdm_for_pipeline
    from ovid2.tools.pipeline_identity import IDENTITY_FIELDS
    from ovid2.tools.templates import TEMPLATES
    from ovid2.web import words

    pipeline = name
    detail = pipelines_meta_svc.get_pipeline(pipeline)
    if detail is None:
        raise not_here("package", pipeline)
    try:
        cdm = resolve_cdm_for_pipeline(pipeline).name
    except (ValueError, ImportError):
        cdm = ""
    known = {f.key: f for f in IDENTITY_FIELDS}
    return templates.TemplateResponse(
        request,
        "pipeline_detail.html",
        {
            "pipeline": detail,
            "cdm": cdm,
            "pipelines": _pipelines_where(lambda p: p.pipeline == pipeline),
            # The builder's names for the settings ("Datamart id" for DATAMARTID).
            "settings": [
                (
                    known[key].label if key in known else words.label(key),
                    words.value_text(value, listed=key in known and bool(known[key].choices)),
                )
                for key, value in detail.settings.items()
            ],
            "is_template_source": any(t.source_pipeline == pipeline for t in TEMPLATES.values()),
            "can_write": _can_manage_config(request),
        },
    )


@router.get(
    "/pipeline-packages/{name}/file",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def pipeline_file_preview_page(
    request: Request,
    name: str,
    relative_path: str = Query(...),
) -> HTMLResponse:
    """Render a whitelisted pipeline-package file as read-only text."""
    pipeline = name
    result = pipelines_meta_svc.read_pipeline_file(pipeline, relative_path)
    if result is None:
        raise HTTPException(
            status_code=404, detail="There is no such file in this package, or it may not be shown."
        )
    path, content = result
    return templates.TemplateResponse(
        request,
        "pipeline_file.html",
        {
            "pipeline": pipeline,
            "relative_path": relative_path,
            "absolute_path": str(path),
            "content": content,
            "size_bytes": path.stat().st_size,
        },
    )


# ---------------------------------------------------------------------------
# Formatters / mappers viewer
# ---------------------------------------------------------------------------


@router.get(
    "/pipeline-packages/{name}/formatters/new",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def formatter_new_page(
    request: Request, name: str, table: str = "", error: str | None = None
) -> HTMLResponse:
    """Render the form of a new formatter; ``?table=`` fills in its text."""
    return _new_spec_page(request, "formatter", name, table, error)


def _new_spec_page(
    request: Request, noun: str, package: str, table: str, error: str | None
) -> HTMLResponse:
    """Render the form of a new formatter or mapper (``noun``).

    The table comes first (UI rule U2: one of the data model's, and only
    those without one yet): the text then starts with its columns.
    """
    detail = pipelines_meta_svc.get_pipeline(package)
    if detail is None:
        raise not_here("package", package)
    have = {
        Path(f.name).stem for f in (detail.formatters if noun == "formatter" else detail.mappers)
    }
    cdm = _cdm_for(None, package)
    known = list(cdm.tables()) if cdm else []
    if table not in known or table in have:
        table = ""
    start = table or "my_table"
    return templates.TemplateResponse(
        request,
        f"{noun}_edit.html",
        {
            "mode": "new",
            "pipeline": package,
            "table": table,
            "tables": [t for t in known if t not in have],
            "any_table": not known,
            "raw_text": mappers_svc.start_text(start)
            if noun == "mapper"
            else formatters_svc.start_text(
                start, cdm.load_table_columns(table) if cdm and table else ()
            ),
            "error": error,
        },
    )


@router.get(
    "/pipeline-packages/{name}/formatters/{table}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def formatter_detail_page(
    request: Request,
    name: str,
    table: str,
) -> HTMLResponse:
    """Render one formatter spec (raw text + parsed structure)."""
    pipeline = name
    detail = formatters_svc.get_formatter(pipeline, table)
    if detail is None:
        raise not_here("formatter", f"{pipeline}/{table}")
    return templates.TemplateResponse(
        request,
        "formatter_detail.html",
        {"spec": detail},
    )


@router.get(
    "/pipeline-packages/{name}/formatters/{table}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def formatter_edit_page(
    request: Request,
    name: str,
    table: str,
    error: str | None = None,
) -> HTMLResponse:
    """Render the YAML editor for one formatter spec."""
    pipeline = name
    detail = formatters_svc.get_formatter(pipeline, table)
    if detail is None:
        raise not_here("formatter", f"{pipeline}/{table}")
    if detail.source_kind != "yaml":
        raise HTTPException(
            status_code=400,
            detail=f"The {table} formatter is written in Python. Edit its file on the server.",
        )
    return templates.TemplateResponse(
        request,
        "formatter_edit.html",
        {
            "mode": "edit",
            "pipeline": pipeline,
            "table": table,
            "raw_text": detail.raw_text,
            "error": error,
        },
    )


@router.post(
    "/pipeline-packages/{name}/formatters/new",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def formatter_create_post(request: Request, name: str) -> RedirectResponse:
    """Save a brand-new formatter YAML spec."""
    pipeline = name
    form = dict(await request.form())
    table = str(form.get("table", "")).strip()
    raw_text = str(form.get("raw_text", ""))
    try:
        payload = FormatterWrite(raw_text=raw_text)
        formatters_svc.save_formatter(pipeline, table, payload, actor="web", create_only=True)
    except (formatters_svc.FormatterError, ValueError) as exc:
        url = f"/pipeline-packages/{pipeline}/formatters/new?table={quote(table)}"
        return go_to(url, error=exc)
    return go_to(f"/pipeline-packages/{pipeline}/formatters/{table}", flash="Saved.")


@router.post(
    "/pipeline-packages/{name}/formatters/{table}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def formatter_update_post(request: Request, name: str, table: str) -> RedirectResponse:
    """Save an edited formatter YAML spec."""
    pipeline = name
    form = dict(await request.form())
    raw_text = str(form.get("raw_text", ""))
    try:
        payload = FormatterWrite(raw_text=raw_text)
        formatters_svc.save_formatter(pipeline, table, payload, actor="web")
    except (formatters_svc.FormatterError, ValueError) as exc:
        return go_to(f"/pipeline-packages/{pipeline}/formatters/{table}/edit", error=exc)
    return go_to(f"/pipeline-packages/{pipeline}/formatters/{table}", flash="Saved.")


@router.post(
    "/pipeline-packages/{name}/formatters/{table}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
def formatter_delete_post(request: Request, name: str, table: str) -> RedirectResponse:
    """Delete a formatter YAML spec."""
    pipeline = name
    try:
        formatters_svc.delete_formatter(pipeline, table, actor="web")
    except formatters_svc.FormatterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to(f"/pipeline-packages/{pipeline}", flash=f"Deleted the {table} formatter.")


@router.post(
    "/pipeline-packages/{name}/formatters/validate",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def formatter_validate_partial(request: Request, name: str) -> HTMLResponse:
    """HTMX target on the pipeline detail page — inline validation report."""
    pipeline = name
    report = formatters_svc.validate_pipeline(pipeline)
    return templates.TemplateResponse(
        request,
        "_formatter_validation.html",
        {"report": report, "kind": "formatter"},
    )


@router.get(
    "/pipeline-packages/{name}/mappers/new",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def mapper_new_page(
    request: Request, name: str, table: str = "", error: str | None = None
) -> HTMLResponse:
    """Render the form of a new mapper; ``?table=`` fills in its text."""
    return _new_spec_page(request, "mapper", name, table, error)


@router.get(
    "/pipeline-packages/{name}/mappers/{table}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def mapper_detail_page(
    request: Request,
    name: str,
    table: str,
) -> HTMLResponse:
    """Render one mapper spec."""
    pipeline = name
    detail = mappers_svc.get_mapper(pipeline, table)
    if detail is None:
        raise not_here("mapper", f"{pipeline}/{table}")
    return templates.TemplateResponse(
        request,
        "mapper_detail.html",
        {"spec": detail},
    )


@router.get(
    "/pipeline-packages/{name}/mappers/{table}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def mapper_edit_page(
    request: Request,
    name: str,
    table: str,
    error: str | None = None,
) -> HTMLResponse:
    """Render the YAML editor for one mapper spec."""
    pipeline = name
    detail = mappers_svc.get_mapper(pipeline, table)
    if detail is None:
        raise not_here("mapper", f"{pipeline}/{table}")
    if detail.source_kind != "yaml":
        raise HTTPException(
            status_code=400,
            detail=f"The {table} mapper is written in Python. Edit its file on the server.",
        )
    return templates.TemplateResponse(
        request,
        "mapper_edit.html",
        {
            "mode": "edit",
            "pipeline": pipeline,
            "table": table,
            "raw_text": detail.raw_text,
            "error": error,
        },
    )


@router.post(
    "/pipeline-packages/{name}/mappers/new",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def mapper_create_post(request: Request, name: str) -> RedirectResponse:
    """Save a brand-new mapper YAML spec."""
    pipeline = name
    form = dict(await request.form())
    table = str(form.get("table", "")).strip()
    raw_text = str(form.get("raw_text", ""))
    try:
        payload = MapperWrite(raw_text=raw_text)
        mappers_svc.save_mapper(pipeline, table, payload, actor="web", create_only=True)
    except (mappers_svc.MapperError, ValueError) as exc:
        url = f"/pipeline-packages/{pipeline}/mappers/new?table={quote(table)}"
        return go_to(url, error=exc)
    return go_to(f"/pipeline-packages/{pipeline}/mappers/{table}", flash="Saved.")


@router.post(
    "/pipeline-packages/{name}/mappers/{table}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def mapper_update_post(request: Request, name: str, table: str) -> RedirectResponse:
    """Save an edited mapper YAML spec."""
    pipeline = name
    form = dict(await request.form())
    raw_text = str(form.get("raw_text", ""))
    try:
        payload = MapperWrite(raw_text=raw_text)
        mappers_svc.save_mapper(pipeline, table, payload, actor="web")
    except (mappers_svc.MapperError, ValueError) as exc:
        return go_to(f"/pipeline-packages/{pipeline}/mappers/{table}/edit", error=exc)
    return go_to(f"/pipeline-packages/{pipeline}/mappers/{table}", flash="Saved.")


@router.post(
    "/pipeline-packages/{name}/mappers/{table}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
def mapper_delete_post(request: Request, name: str, table: str) -> RedirectResponse:
    """Delete a mapper YAML spec."""
    pipeline = name
    try:
        mappers_svc.delete_mapper(pipeline, table, actor="web")
    except mappers_svc.MapperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to(f"/pipeline-packages/{pipeline}", flash=f"Deleted the {table} mapper.")


@router.post(
    "/pipeline-packages/{name}/mappers/validate",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def mapper_validate_partial(request: Request, name: str) -> HTMLResponse:
    """HTMX target on the pipeline detail page — inline mapper validation."""
    pipeline = name
    report = mappers_svc.validate_pipeline(pipeline)
    return templates.TemplateResponse(
        request,
        "_formatter_validation.html",
        {"report": report, "kind": "mapper"},
    )


# ---------------------------------------------------------------------------
# Jobs — submit / cancel / rerun (W3)
# ---------------------------------------------------------------------------


def _resolve_submit_endpoint(
    mode: str,
    address: str,
    connection: str,
    location: str,
) -> str:
    """Return an address name for one submit endpoint (input or output).

    - ``mode == "browse"``: resolve-or-create an address from the
      chosen storage account (``connection``) + browsed folder
      (``location``). The browsed folder is stored as the address's
      ``location.path``.
    - anything else (``address``): return the saved-address
      ``<select>`` value verbatim.

    Raises:
        addresses_svc.AddressError: When browse mode is chosen but no
            connection was supplied, or the create fails.
    """
    if (mode or "").strip() == "browse":
        conn = (connection or "").strip()
        if not conn:
            raise addresses_svc.AddressError("Choose a storage account.")
        folder = (location or "").strip().strip("/")
        loc: dict[str, object] = {"path": folder} if folder else {}
        return addresses_svc.resolve_or_create_address(conn, loc, actor="web")
    return (address or "").strip()


def _chosen_side(form: dict[str, str], role: str) -> str:
    """Return the location a form chose for ``role``, as an address name.

    The shared picker (``_io.html``: ``browse``) fills either
    ``<role>_address``, a saved location, or ``<role>_connection`` and
    ``<role>_location``, a storage account and a folder in it. ``""`` when
    nothing was chosen.

    Raises:
        addresses_svc.AddressError: When the account does not exist.
    """
    connection = form.get(f"{role}_connection", "").strip()
    if connection:
        return _resolve_submit_endpoint("browse", "", connection, form.get(f"{role}_location", ""))
    return form.get(f"{role}_address", "").strip()


def _overwrite_confirm_page(
    request: Request,
    *,
    action: str,
    fields: list[tuple[str, str]],
    output_address: str,
    tables: list[str],
    back_url: str,
) -> HTMLResponse:
    """Render the overwrite confirmation for an occupied output.

    The address is the exact write location, so an occupied output is
    replaced by the run. The page re-posts ``fields`` to ``action`` with
    ``confirm_overwrite=true`` when the operator confirms.
    """
    return templates.TemplateResponse(
        request,
        "overwrite_confirm.html",
        {
            "action": action,
            "fields": [(k, v) for k, v in fields if k not in ("confirm_overwrite", "csrf_token")],
            "output_address": output_address,
            "tables": list(tables),
            "back_url": back_url,
        },
        status_code=409,
    )


def _overwrite_response(
    request: Request,
    exc: jobs_svc.OverwriteRequired,
    *,
    action: str,
) -> JSONResponse | HTMLResponse:
    """409 for an occupied output: JSON for ``fetch`` callers, else the confirm page."""
    if request.headers.get("x-requested-with", "").lower() == "fetch":
        return JSONResponse(
            {
                "status": "overwrite_required",
                "output_address": exc.output_address,
                "existing_tables": exc.tables,
                "message": str(exc),
                "confirm_url": action,
            },
            status_code=409,
        )
    return _overwrite_confirm_page(
        request,
        action=action,
        fields=[],
        output_address=exc.output_address,
        tables=exc.tables,
        back_url=request.headers.get("referer") or "/runs",
    )


async def _form_fields(request: Request) -> list[tuple[str, str]]:
    """Return the raw submitted form fields (multi-valued, order-preserving)."""
    form = await request.form()
    return [(str(k), str(v)) for k, v in form.multi_items() if isinstance(v, str)]


def _submit_package_kinds(
    preselect_pipeline: str, preselect_kind: str | None
) -> dict[str, list[str]]:
    """Map each pipeline package to the pipeline types it has saved pipelines of.

    Run a pipeline offers a package for a type only when a saved pipeline
    of that type references it, so switching ETL -> Analysis takes ETL-only
    packages away instead of leaving them selectable.

    Args:
        preselect_pipeline: Package pre-selected via ``?pipeline=``; it is
            always offered for ``preselect_kind`` so a "run now" hand-off
            keeps working.
        preselect_kind: Type pre-selected via ``?kind=`` (``etl`` when
            empty).

    Returns:
        Package name -> sorted type names.
    """
    by_package: dict[str, set[str]] = {}
    for cfg in pipelines_svc.list_pipelines():
        if cfg.pipeline:
            by_package.setdefault(cfg.pipeline, set()).add(cfg.kind)
    if preselect_pipeline:
        by_package.setdefault(preselect_pipeline, set()).add(normalize_kind(preselect_kind))
    return {name: sorted(kinds) for name, kinds in by_package.items()}


@router.get("/submit", response_class=HTMLResponse, include_in_schema=False)
def submit_form(
    request: Request,
    error: str | None = None,
    flash: str | None = None,
    pipeline: str | None = None,
    batch_id: str | None = None,
    kind: str | None = None,
    engine: str | None = None,
    input_address: str | None = None,
    output_address: str | None = None,
    tables: str | None = None,
    transformations: str | None = None,
    packages: str | None = None,
    workers: int | None = None,
) -> HTMLResponse:
    """Render Run a pipeline: the form for one run, now.

    The query params pre-select / pre-fill the form — used when an *open*
    pipeline is sent here from its "run now" action so the operator only
    has to choose the open storage side(s). ``pipeline`` is the installed
    package / generic label (as listed in the select), ``input_address``
    / ``output_address`` pre-fill any side that was bound at create time
    (the open side is left blank for the operator to choose), and
    ``tables`` / ``transformations`` / ``packages`` (space-separated) and
    ``workers`` are the saved ones.
    """
    from ovid2.cdm.registry import GENERIC_CDM_LABELS
    from ovid2.web.kinds import kind_choices
    from ovid2.web.services.pipeline_plan_svc import TRANSFORMATION_STAGES

    kinds = kind_choices()
    chosen_kind = normalize_kind(kind) if (kind or "").strip() else None
    if chosen_kind not in {k["name"] for k in kinds}:
        chosen_kind = None
    defaults = settings_svc.get_settings().defaults
    return templates.TemplateResponse(
        request,
        "submit.html",
        {
            "pipelines": pipelines_meta_svc.list_pipelines(),
            "package_kinds": _submit_package_kinds((pipeline or "").strip(), chosen_kind),
            "engines": engines_svc.list_engines(),
            "engine_types": [t.type for t in engines_svc.list_engine_types()],
            # Engine type → family so field_visibility.js can hide fields
            # that do not apply to the chosen engine (UI rule U1).
            "engine_families": _engine_families(),
            "kind_choices": kinds,
            # A health check may run on any database of a data model: the
            # model's label stands for a package there.
            "generic_labels": dict(sorted(GENERIC_CDM_LABELS.items())),
            "health_kinds": [k["name"] for k in kinds if k["health_selection"]],
            "health_packages": health_report_svc.list_packages(),
            "transformation_stages": list(TRANSFORMATION_STAGES),
            "default_engine": defaults.engine,
            "default_workers": defaults.workers,
            "error": error,
            "flash": flash,
            "preselect_pipeline": (pipeline or "").strip(),
            "preselect_batch_id": (batch_id or "").strip(),
            "preselect_kind": chosen_kind,
            "preselect_engine": (engine or "").strip() or None,
            "preselect_input_address": (input_address or "").strip() or None,
            "preselect_output_address": (output_address or "").strip() or None,
            "preselect_tables": (tables or "").split(),
            "preselect_stages": (transformations or "all").split(),
            "preselect_cycles": (packages or "").split(),
            "preselect_workers": workers,
        },
    )


@router.post(
    "/submit",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.SUBMIT_JOBS)), Depends(require_csrf)],
)
async def submit_form_post(
    request: Request,
    pipeline: str = Form(...),
    batch_id: str = Form(""),
    input_address: str = Form(""),
    output_address: str = Form(""),
    kind: str = Form("etl"),
    tables: str = Form("all"),
    transformations: str = Form("all"),
    packages: str = Form(""),
    checks: str = Form(""),
    engine: str = Form("pyspark"),
    workers: int = Form(25),
    sf_database: str = Form(""),
    sf_account: str = Form(""),
    sf_schema: str = Form(""),
    stderr_log: bool = Form(False),
    extra_mounts: str = Form(""),
    strict_types: bool = Form(False),
    # Storage selection mode. ``address`` (default) uses the saved
    # address <select>; ``browse`` resolves-or-creates an address from
    # the chosen storage account + browsed folder (see
    # ``addresses_svc.resolve_or_create_address``).
    input_mode: str = Form("address"),
    output_mode: str = Form("address"),
    input_connection: str = Form(""),
    input_location: str = Form(""),
    output_connection: str = Form(""),
    output_location: str = Form(""),
    prev_input_mode: str = Form("address"),
    prev_input_address: str = Form(""),
    prev_input_connection: str = Form(""),
    prev_input_location: str = Form(""),
    as_of: str = Form(""),
    confirm_overwrite: bool = Form(False),
) -> HTMLResponse | RedirectResponse:
    """Handle the submit form; redirect to the run detail page on success.

    ``batch_id`` is derived server-side from the input location (its
    complete Data Space path); the posted value is only a fallback label
    for legacy inputs. An occupied output renders the overwrite
    confirmation (409) instead of submitting.
    """

    raw_fields = await _form_fields(request)
    # The stages are tick boxes: every ticked one is posted.
    stages = " ".join(v for k, v in raw_fields if k == "transformations").split()

    def _error(message: str) -> RedirectResponse:
        return go_to(_keep_draft("/submit", dict(raw_fields)), error=message)

    try:
        kind_clean = normalize_kind(kind)

        # Resolve the input / output endpoints. In ``browse`` mode the
        # operator picked a storage account + folder; turn that into a
        # runnable address name (reusing an identical existing address
        # or minting a deterministic new one). In ``address`` mode we
        # use the saved-address <select> verbatim.
        resolved_input = _resolve_submit_endpoint(
            input_mode, input_address, input_connection, input_location
        )
        resolved_output = _resolve_submit_endpoint(
            output_mode, output_address, output_connection, output_location
        )
        if not resolved_input:
            return _error("Choose the input.")
        if not resolved_output:
            return _error("Choose the output.")

        # The submit payload shape is registry-driven: ``explicit``-tables
        # kinds (copy / move) accept extra_mounts / strict_types;
        # ``health_selection`` kinds carry a cycle-package picker; every
        # other kind is the ETL shape. See :mod:`ovid2.run_kinds`.
        from ovid2.web.kinds import get_kind as _get_kind

        _submit_spec = _get_kind(kind_clean)
        _explicit_tables = bool(_submit_spec and _submit_spec.tables_mode == "explicit")
        _health_shape = bool(_submit_spec and _submit_spec.health_selection)
        if _explicit_tables:
            table_list = [t for t in tables.split() if t and t != "all"]
            if not table_list:
                # ``all`` is accepted only when the input source's driver
                # type can expand it at run time (e.g. Access). Otherwise
                # copy/move need an explicit list.
                from ovid2.web.services._table_expand import (
                    source_supports_expand_all,
                )

                wants_all = "all" in tables.split()
                if wants_all and source_supports_expand_all(resolved_input):
                    # Try to resolve the *concrete* table roster now so the
                    # run page pre-seeds the real table names (like an ETL
                    # run's CDM roster) instead of the opaque ``all``
                    # sentinel. The executor still re-expands ``all`` at
                    # run time, so this is a display/selection nicety: if
                    # enumeration is unavailable in the web tier (no jars /
                    # unreadable file) we fall back to the sentinel and the
                    # run page fills reactively from ``table.*`` events.
                    from ovid2.web.services import source_tables_svc

                    seeded, _supported = source_tables_svc.tables_for_address(resolved_input)
                    table_list = seeded if seeded else ["all"]
                else:
                    return _error(
                        "Ovid2 cannot list the tables of this input. Pick the tables by name."
                        if wants_all
                        else "Pick at least one table."
                    )
            # The textarea is one mount per line; strip blanks and
            # comments so operators can annotate.
            mount_list = [
                line.strip()
                for line in (extra_mounts or "").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
            payload = JobSubmitRequest(
                kind=kind_clean,
                pipeline=pipeline.strip(),
                batch_id=batch_id.strip(),
                input_address=resolved_input,
                output_address=resolved_output,
                tables=table_list,
                transformations=[],
                engine=engine.strip() or "pyspark",
                workers=int(workers),
                sf_database=None,
                sf_account=None,
                sf_schema=None,
                stderr_log=False,
                confirm_overwrite=bool(confirm_overwrite),
                extra_mounts=mount_list,
                # strict_types is only honoured on kinds whose spec allows
                # it (move); server-side ``jobs_svc._validate_submit``
                # rejects it elsewhere so forwarding a stray ``True``
                # surfaces a clean 400 rather than a silent change.
                strict_types=(
                    bool(strict_types)
                    if (_submit_spec and _submit_spec.allows_strict_types)
                    else False
                ),
            )
        elif _health_shape:
            # Health reads the CDM tables as-is: no per-table selection,
            # no transformation stages. Selection travels via the
            # cycle-package picker (``packages``) and, optionally, an
            # explicit ``checks`` subset from the Advanced picker (which
            # overrides the package when non-empty); the worker's
            # ``_build_argv_health`` forwards both to ``ovid2 health``.
            package_list = [p for p in packages.split() if p]
            check_list = [c for c in checks.split() if c]
            payload = JobSubmitRequest(
                kind=kind_clean,
                pipeline=pipeline.strip(),
                batch_id=batch_id.strip(),
                input_address=resolved_input,
                output_address=resolved_output,
                tables=[],
                transformations=[],
                packages=package_list,
                checks=check_list,
                prev_input_address=_resolve_submit_endpoint(
                    prev_input_mode, prev_input_address, prev_input_connection, prev_input_location
                )
                or None,
                as_of=date.fromisoformat(as_of) if as_of.strip() else None,
                engine=engine.strip() or "pyspark",
                workers=int(workers),
                sf_account=sf_account.strip() or None,
                stderr_log=bool(stderr_log),
                confirm_overwrite=bool(confirm_overwrite),
            )
        else:
            from ovid2.web.services.pipeline_plan_svc import TRANSFORMATION_STAGES

            table_list = tables.split()
            transformation_list = stages or transformations.split()
            if set(transformation_list) >= set(TRANSFORMATION_STAGES):
                transformation_list = ["all"]
            # Guard against an empty selection. FastAPI turns an empty form
            # value back into the ``Form("all")`` default; ``__none__`` is
            # how a client says that nothing is picked.
            if table_list in ([], ["__none__"]):
                return _error("Pick at least one table.")
            if transformation_list in ([], ["__none__"]):
                return _error("Keep at least one stage.")
            payload = JobSubmitRequest(
                kind=kind_clean,
                pipeline=pipeline.strip(),
                batch_id=batch_id.strip(),
                input_address=resolved_input,
                output_address=resolved_output,
                tables=table_list,
                transformations=transformation_list,
                engine=engine.strip() or "pyspark",
                workers=int(workers),
                sf_account=sf_account.strip() or None,
                stderr_log=bool(stderr_log),
                confirm_overwrite=bool(confirm_overwrite),
                # extra_mounts is copy/move-only; deliberately not
                # forwarded on the ETL path so the html.py branch
                # mirrors the server-side kind gate in
                # jobs_svc._validate_submit. Same for strict_types.
            )
        if (sf_database or "").strip() or (sf_schema or "").strip():
            return _error("Choose DATABASE/SCHEMA as the input or the output, not as a setting.")
        response = jobs_svc.submit(payload, actor="web")
        assistant_drafts_svc.complete_from_form(
            request, dict(raw_fields), {"job_id": response.job_id}
        )
    except addresses_svc.AddressError as exc:
        return _error(str(exc))
    except jobs_svc.OverwriteRequired as exc:
        return _overwrite_confirm_page(
            request,
            action="/submit",
            fields=raw_fields,
            output_address=exc.output_address,
            tables=exc.tables,
            back_url="/submit",
        )
    except jobs_svc.SubmitError as exc:
        return _error(str(exc))
    except (ValueError, TypeError) as exc:  # invalid form encoding
        return _error(str(exc))
    return RedirectResponse(
        url=f"/runs/{response.instance_id}",
        status_code=303,
    )


@router.post(
    "/jobs/{job_id}/cancel",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.SUBMIT_JOBS)), Depends(require_csrf)],
)
def job_cancel_html(request: Request, job_id: str) -> RedirectResponse:
    """Cancel a job and redirect back to its detail page."""
    try:
        jobs_svc.cancel(job_id, actor="web")
    except jobs_svc.SubmitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    detail = jobs_svc.get_job(job_id)
    target = f"/runs/{detail.instance_id}" if detail and detail.instance_id else "/runs"
    return RedirectResponse(url=target, status_code=303)


@router.post(
    "/jobs/{job_id}/launch",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.SUBMIT_JOBS)), Depends(require_csrf)],
)
def job_launch_html(
    request: Request,
    job_id: str,
    confirm_overwrite: bool = Form(False),
) -> RedirectResponse | JSONResponse | HTMLResponse:
    """Launch a draft job (draft → queued) — the run page's ▶ button.

    Mirrors :func:`job_rerun_html`: a background ``X-Requested-With:
    fetch`` POST gets JSON so the console can flip in place; a plain
    form submit gets a 303 back to the same run page. An occupied output
    answers 409 (JSON for fetch callers, the confirmation page otherwise).
    """
    try:
        detail = jobs_svc.launch_draft(
            job_id, actor="web", confirm_overwrite=bool(confirm_overwrite)
        )
    except jobs_svc.OverwriteRequired as exc:
        return _overwrite_response(request, exc, action=f"/jobs/{job_id}/launch")
    except jobs_svc.SubmitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if request.headers.get("x-requested-with", "").lower() == "fetch":
        return JSONResponse(
            {"instance_id": detail.instance_id, "job_id": detail.job_id, "status": detail.status},
            status_code=200,
        )
    target = f"/runs/{detail.instance_id}" if detail.instance_id else "/runs"
    return RedirectResponse(url=target, status_code=303)


@router.post(
    "/jobs/{job_id}/discard",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.SUBMIT_JOBS)), Depends(require_csrf)],
)
def job_discard_html(request: Request, job_id: str) -> RedirectResponse:
    """Discard a draft job and return to the Jobs list."""
    try:
        jobs_svc.discard_draft(job_id, actor="web")
    except jobs_svc.SubmitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to("/runs", flash="The draft is discarded.")


@router.post(
    "/jobs/{job_id}/rerun",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.SUBMIT_JOBS)), Depends(require_csrf)],
)
def job_rerun_html(
    request: Request,
    job_id: str,
    confirm_overwrite: bool = Form(False),
) -> RedirectResponse | JSONResponse | HTMLResponse:
    """Rerun a job.

    Plain form submits (no-JS fallback) get a 303 redirect to the new
    run's detail page — a full navigation. When the terminal-console
    ▶ Rerun button posts this in the background (``X-Requested-With:
    fetch``), we instead return the new run's ``instance_id`` as JSON so
    the client can swap the new run page in place without a jarring
    full-document reload (see ``static/display/terminal/mount.js`` /
    ``static/live.js``).
    """
    try:
        response = jobs_svc.rerun(job_id, actor="web", confirm_overwrite=bool(confirm_overwrite))
    except jobs_svc.OverwriteRequired as exc:
        return _overwrite_response(request, exc, action=f"/jobs/{job_id}/rerun")
    except jobs_svc.SubmitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if request.headers.get("x-requested-with", "").lower() == "fetch":
        return JSONResponse(
            {"instance_id": response.instance_id, "job_id": response.job_id},
            status_code=201,
        )
    return RedirectResponse(
        url=f"/runs/{response.instance_id}",
        status_code=303,
    )


@router.get("/jobs", include_in_schema=False)
def jobs_page(
    request: Request,
    status: str | None = None,
    pipeline: str | None = None,
) -> RedirectResponse:
    """Legacy ``/jobs`` list — merged into the runs workspace.

    The standalone Jobs page was folded into ``/runs`` (one master-detail
    workspace). Preserve the URL as a redirect so bookmarks and any stale
    links keep working; carry the status/pipeline filters through.
    """
    query = []
    if status:
        query.append(f"status={status}")
    if pipeline:
        query.append(f"pipeline={pipeline}")
    target = "/runs" + ("?" + "&".join(query) if query else "")
    return RedirectResponse(url=target, status_code=302)


# ---------------------------------------------------------------------------
# Install wizard (W5)
# ---------------------------------------------------------------------------


@router.get("/install", response_class=HTMLResponse, include_in_schema=False)
def install_page(
    request: Request,
    flash: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """Render the install-wizard landing page."""
    status = install_svc.compute_status()
    builds = install_svc.list_image_builds(limit=5, offset=0)
    service_command = install_svc.get_service_command()
    pipelines = pipelines_meta_svc.list_pipelines()
    return templates.TemplateResponse(
        request,
        "install.html",
        {
            "status": status,
            "names": install_svc.STEP_NAMES,
            "required_keys": install_svc.SNOWFLAKE_REQUIRED_KEYS,
            "image": DOCKER_IMAGE,
            "builds": builds,
            "service_command": service_command,
            "pipelines": pipelines,
            "flash": flash,
            "error": error,
        },
    )


@router.post(
    "/install/bootstrap",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.ADMIN_ALL)), Depends(require_csrf)],
)
def install_bootstrap_html(request: Request) -> RedirectResponse:
    """Run the XDG bootstrap and redirect back to the wizard."""
    try:
        install_svc.run_bootstrap(actor="web")
    except install_svc.InstallError as exc:
        return go_to("/install", error=exc)
    return go_to("/install", flash="The folders are ready.")


@router.post(
    "/install/snowflake",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.ADMIN_ALL)), Depends(require_csrf)],
)
async def install_snowflake_html(request: Request) -> RedirectResponse:
    """Persist the Snowflake secret entered in the wizard form."""
    form = dict(await request.form())
    values: dict[str, str] = {}
    for key, raw in form.items():
        if not key.startswith("arg_key_"):
            continue
        idx = key.removeprefix("arg_key_")
        val = form.get(f"arg_val_{idx}", "")
        key_name = str(raw).strip()
        if not key_name:
            continue
        values[key_name] = str(val)
    try:
        payload = SecretWrite(values=values)
        install_svc.save_snowflake_secret(payload, actor="web")
    except (install_svc.InstallError, ValueError) as exc:
        return go_to("/install", error=exc)
    return go_to("/install", flash="The Snowflake sign-in is saved.")


@router.post(
    "/install/image/build",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.ADMIN_ALL)), Depends(require_csrf)],
)
async def install_image_build_html(request: Request) -> RedirectResponse:
    """Kick off a background docker build from the wizard."""
    form = dict(await request.form())
    tag = str(form.get("tag", "")).strip() or None
    context = str(form.get("context", "")).strip() or None
    dockerfile = str(form.get("dockerfile", "")).strip() or None
    try:
        install_svc.start_image_build(tag=tag, context=context, dockerfile=dockerfile, actor="web")
    except install_svc.InstallError as exc:
        return go_to("/install", error=exc)
    return go_to("/install", flash="The image is being built.")


@router.get(
    "/install/image/builds/{build_id}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def install_image_build_page(request: Request, build_id: str) -> HTMLResponse:
    """Detail page for one image build (tail of the log)."""
    detail = install_svc.get_image_build(build_id)
    if detail is None:
        raise not_here("image build", build_id)
    log_path = install_svc.image_build_log_path(build_id)
    log_text = ""
    if log_path.is_file():
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
    return templates.TemplateResponse(
        request,
        "install_image_build.html",
        {"build": detail, "log_text": log_text},
    )


@router.post(
    "/install/pipeline/verify",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.ADMIN_ALL)), Depends(require_csrf)],
)
async def install_pipeline_verify_html(request: Request) -> RedirectResponse:
    """Verify the selected pipeline and flash the outcome."""
    form = dict(await request.form())
    name = str(form.get("name", "")).strip()
    try:
        install_svc.verify_pipeline(name)
    except install_svc.InstallError as exc:
        return go_to("/install", error=exc)
    return go_to("/install", flash=f"{name} is complete.")


# ---------------------------------------------------------------------------
# Connections (W7)
# ---------------------------------------------------------------------------


def _parse_connection_form(form_body: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Split a submitted form into ``(args, secrets)``.

    The connection editor names every argument field ``arg_<key>`` and
    every secret field ``sec_<key>`` so the parser is unambiguous even
    if two fields share a display key by coincidence.
    """
    args: dict[str, str] = {}
    secrets: dict[str, str] = {}
    for k, v in form_body.items():
        value = str(v)
        if k.startswith("arg_"):
            key = k.removeprefix("arg_").strip()
            if key and value != "":
                args[key] = value
        elif k.startswith("sec_"):
            key = k.removeprefix("sec_").strip()
            if key and value != "":
                secrets[key] = value
    return args, secrets


@router.get("/storage", response_class=HTMLResponse, include_in_schema=False)
def storage_page(request: Request) -> HTMLResponse:
    """List every storage account (backed by connection configs)."""
    return templates.TemplateResponse(
        request,
        "storage.html",
        {"connections": connections_svc.list_connections()},
    )


@router.get("/connections", response_class=HTMLResponse, include_in_schema=False)
def connections_page(request: Request) -> RedirectResponse:
    """Legacy URL — storage accounts are the current concept."""
    return RedirectResponse(url="/storage", status_code=307)


@router.get("/connections/new", response_class=HTMLResponse, include_in_schema=False)
def connection_new_page(
    request: Request,
    type: str = "disc",
    error: str | None = None,
) -> HTMLResponse:
    """Render the "new connection" form with type-appropriate fields."""
    from ovid2.config import connections as _connections

    if type not in _connections.CONNECTION_TYPE_MAP:
        type = "disc"
    spec = _connections.connection_field_spec(type)
    return templates.TemplateResponse(
        request,
        "connection_edit.html",
        {
            "mode": "new",
            "name": "",
            "type": type,
            "all_types": _connections.list_connection_types(),
            "spec": spec,
            "args": {},
            "secrets": {},
            "error": error,
        },
    )


@router.post(
    "/connections",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
async def connection_create_post(request: Request) -> RedirectResponse:
    """Handle the "new connection" form submission."""
    form = dict(await request.form())
    name = str(form.get("name", "")).strip()
    type_name = str(form.get("type", "disc")).strip()
    args, secrets = _parse_connection_form({k: str(v) for k, v in form.items()})
    try:
        payload = ConnectionWrite(type=type_name, args=args, secrets=secrets)
        connections_svc.write_connection(name, payload, actor="web", create_only=True)
    except (connections_svc.ConnectionError, ValueError) as exc:
        return go_to(_keep_draft(f"/connections/new?type={type_name}", form), error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/connections/{name}", flash="Saved.")


@router.get(
    "/connections/{name}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def connection_edit_page(
    request: Request,
    name: str,
    error: str | None = None,
) -> HTMLResponse:
    """Render the edit form for an existing connection."""
    detail = connections_svc.get_connection(name)
    if detail is None:
        raise not_here("storage account", name)
    from ovid2.config import connections as _connections

    spec = _connections.connection_field_spec(detail.type)
    return templates.TemplateResponse(
        request,
        "connection_edit.html",
        {
            "mode": "edit",
            "name": name,
            "type": detail.type,
            "all_types": _connections.list_connection_types(),
            "spec": spec,
            "args": detail.args,
            "secrets": detail.secrets,
            "error": error,
        },
    )


@router.post(
    "/connections/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def connection_delete_post(request: Request, name: str) -> RedirectResponse:
    """Delete a connection and return to the index."""
    try:
        connections_svc.delete_connection(name, actor="web")
    except connections_svc.ConnectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to("/storage", flash=f"Deleted {name}.")


@router.post(
    "/connections/{name}/test",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def connection_test_post(request: Request, name: str) -> HTMLResponse:
    """Probe a connection and re-render the detail page with the report."""
    detail = connections_svc.get_connection(name)
    if detail is None:
        raise not_here("storage account", name)
    try:
        report = connections_svc.test_connection(name)
    except connections_svc.ConnectionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _connection_page(request, detail, report)


@router.get(
    "/connections/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def connection_detail_page(request: Request, name: str) -> HTMLResponse:
    """Render one connection detail page (masked secrets)."""
    detail = connections_svc.get_connection(name)
    if detail is None:
        raise not_here("storage account", name)
    return _connection_page(request, detail)


def _connection_page(
    request: Request, detail: ConnectionDetail, report: ConnectionTestReport | None = None
) -> HTMLResponse:
    """Render one storage account with its locations, and what a test said."""
    from ovid2.connections import registry

    try:
        fields = registry.connection_field_spec(detail.type)["args"]
    except KeyError:  # a type this version does not know
        fields = []
    return templates.TemplateResponse(
        request,
        "connection_detail.html",
        {
            "connection": detail,
            "fields": fields,
            "locations": [a for a in addresses_svc.list_addresses() if a.connection == detail.name],
            "test_result": report,
        },
    )


def _pipelines_where(
    wanted: Callable[[PipelineConfigSummary], bool],
) -> list[PipelineConfigSummary]:
    """Return the saved pipelines that fit, for the "used by" part of an item page."""
    try:
        return [p for p in pipelines_svc.list_pipelines() if wanted(p)]
    except (OSError, ValueError) as exc:  # a broken config must not hide the item
        logger.warning("used by: could not list pipeline configs: %s", exc)
        return []


@router.post(
    "/connections/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
async def connection_update_post(request: Request, name: str) -> RedirectResponse:
    """Handle the edit-form submission for a connection."""
    form = dict(await request.form())
    try:
        name = _rename_from_form("connection", name, form)
    except rename_svc.RenameError as exc:
        return go_to(f"/connections/{name}/edit", error=exc)
    type_name = str(form.get("type", "disc")).strip()
    args, secrets = _parse_connection_form({k: str(v) for k, v in form.items()})
    try:
        payload = ConnectionWrite(type=type_name, args=args, secrets=secrets)
        connections_svc.write_connection(name, payload, actor="web")
    except (connections_svc.ConnectionError, ValueError) as exc:
        return go_to(f"/connections/{name}/edit", error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/connections/{name}", flash="Saved.")


# ---------------------------------------------------------------------------
# Engines (E1)
# ---------------------------------------------------------------------------


def _resolve_field_choices(spec: dict[str, Any]) -> dict[str, Any]:
    """Resolve dynamic ``choices_from`` sources on a catalogue field spec.

    UI rule U2: a field whose value must name a saved resource renders as
    a ``<select>``. ``choices_from: "connections:<type>"`` lists the saved
    connections of that type (names only — never secrets).

    Args:
        spec: A ``{args, secrets}`` field spec (already a copy).

    Returns:
        The same dict with ``choices`` filled on every dynamic field.
    """
    for group in ("args", "secrets"):
        for field in spec.get(group) or []:
            source = str(field.get("choices_from") or "")
            if source.startswith("connections:"):
                wanted = source.split(":", 1)[1]
                field["choices"] = sorted(
                    c.name for c in connections_svc.list_connections() if c.type == wanted
                )
    return spec


@router.get("/engines", response_class=HTMLResponse, include_in_schema=False)
def engines_page(request: Request) -> HTMLResponse:
    """List every compute engine (Spark, Databricks, Snowpark, DuckDB…)."""
    return templates.TemplateResponse(
        request,
        "warehouses.html",
        {"engines": engines_svc.list_engines()},
    )


@router.get("/warehouses", response_class=HTMLResponse, include_in_schema=False)
def warehouses_page(request: Request) -> RedirectResponse:
    """Legacy URL — the compute page is called Engines now."""
    return RedirectResponse(url="/engines", status_code=307)


@router.get("/engines/new", response_class=HTMLResponse, include_in_schema=False)
def engine_new_page(
    request: Request,
    type: str = "pyspark",
    error: str | None = None,
) -> HTMLResponse:
    """Render the "new engine" form with type-appropriate fields."""
    from ovid2.config import engines as _engines_config

    known_types = _engines_config.list_engine_types()
    if type not in known_types:
        type = "pyspark"
    spec = _resolve_field_choices(_engines_config.engine_field_spec(type))
    return templates.TemplateResponse(
        request,
        "engine_edit.html",
        {
            "mode": "new",
            "name": "",
            "type": type,
            "all_types": known_types,
            "spec": spec,
            "args": {},
            "secrets": {},
            "error": error,
        },
    )


@router.post(
    "/engines",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
async def engine_create_post(request: Request) -> RedirectResponse:
    """Handle the "new engine" form submission."""
    form = dict(await request.form())
    name = str(form.get("name", "")).strip()
    type_name = str(form.get("type", "pyspark")).strip()
    args, secrets = _parse_connection_form({k: str(v) for k, v in form.items()})
    try:
        payload = EngineWrite(type=type_name, args=args, secrets=secrets)
        engines_svc.write_engine(name, payload, actor="web", create_only=True)
    except (engines_svc.EngineError, ValueError) as exc:
        return go_to(_keep_draft(f"/engines/new?type={type_name}", form), error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/engines/{name}", flash="Saved.")


@router.get(
    "/engines/{name}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def engine_edit_page(
    request: Request,
    name: str,
    error: str | None = None,
) -> HTMLResponse:
    """Render the edit form for an existing engine."""
    detail = engines_svc.get_engine(name)
    if detail is None:
        raise not_here("engine", name)
    from ovid2.config import engines as _engines_config

    spec = _resolve_field_choices(_engines_config.engine_field_spec(detail.type))
    return templates.TemplateResponse(
        request,
        "engine_edit.html",
        {
            "mode": "edit",
            "name": name,
            "type": detail.type,
            "all_types": _engines_config.list_engine_types(),
            "spec": spec,
            "args": detail.args,
            "secrets": detail.secrets,
            "error": error,
        },
    )


@router.post(
    "/engines/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def engine_delete_post(request: Request, name: str) -> RedirectResponse:
    """Delete an engine and return to the index."""
    try:
        engines_svc.delete_engine(name, actor="web")
    except engines_svc.EngineError as exc:
        return go_to(f"/engines/{name}", error=exc)
    return go_to("/engines", flash=f"Deleted {name}.")


@router.post(
    "/engines/{name}/test",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
def engine_test_post(request: Request, name: str) -> HTMLResponse:
    """Probe an engine and re-render the detail page with the report."""
    detail = engines_svc.get_engine(name)
    if detail is None:
        raise not_here("engine", name)
    try:
        report = engines_svc.test_engine(name)
    except engines_svc.EngineError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _engine_page(request, detail, report=report)


@router.get(
    "/engines/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def engine_detail_page(request: Request, name: str, error: str | None = None) -> HTMLResponse:
    """Render one engine detail page (masked secrets)."""
    detail = engines_svc.get_engine(name)
    if detail is None:
        raise not_here("engine", name)
    return _engine_page(request, detail, error=error)


def _engine_page(
    request: Request,
    detail: EngineDetail,
    *,
    report: EngineTestReport | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """Render one engine with the pipelines that run on it, and what a test said."""
    from ovid2.config import engines as _engines_config

    try:
        fields = _engines_config.engine_field_spec(detail.type)["args"]
    except KeyError:  # a type this version does not know
        fields = []
    return templates.TemplateResponse(
        request,
        "engine_detail.html",
        {
            "engine": detail,
            "fields": fields,
            "pipelines": _pipelines_where(lambda p: p.engine == detail.name),
            "test_result": report,
            "error": error,
        },
    )


@router.post(
    "/engines/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG)), Depends(require_csrf)],
)
async def engine_update_post(request: Request, name: str) -> RedirectResponse:
    """Handle the edit-form submission for an engine."""
    form = dict(await request.form())
    try:
        name = _rename_from_form("engine", name, form)
    except rename_svc.RenameError as exc:
        return go_to(f"/engines/{name}/edit", error=exc)
    type_name = str(form.get("type", "pyspark")).strip()
    args, secrets = _parse_connection_form({k: str(v) for k, v in form.items()})
    try:
        payload = EngineWrite(type=type_name, args=args, secrets=secrets)
        engines_svc.write_engine(name, payload, actor="web")
    except (engines_svc.EngineError, ValueError) as exc:
        return go_to(f"/engines/{name}/edit", error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/engines/{name}", flash="Saved.")


# ---------------------------------------------------------------------------
# CDMs (C1) — read-only inspection pages
# ---------------------------------------------------------------------------


@router.get("/cdms", response_class=HTMLResponse, include_in_schema=False)
def cdms_page(request: Request) -> HTMLResponse:
    """List every CDM registered in :mod:`ovid2.cdm.registry`."""
    return templates.TemplateResponse(request, "cdms.html", {"cdms": cdms_svc.list_cdms()})


@router.get(
    "/cdms/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def cdm_detail_page(request: Request, name: str) -> HTMLResponse:
    """Render the detail page for one CDM handle."""
    detail = cdms_svc.get_cdm_detail(name)
    if detail is None:
        raise not_here("data model", name)
    return templates.TemplateResponse(request, "cdm_detail.html", {"cdm": detail})


# ---------------------------------------------------------------------------
# Domain packs — read-only catalogue
# ---------------------------------------------------------------------------


@router.get(
    "/packs",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_RUNS))],
)
def packs_page(request: Request) -> HTMLResponse:
    """List every discovered domain pack (built-in, installed, folder)."""
    from ovid2.web.services import packs_svc

    return templates.TemplateResponse(request, "packs.html", {"packs": packs_svc.list_packs()})


@router.get(
    "/packs/{pack_id}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_RUNS))],
)
def pack_detail_page(request: Request, pack_id: str) -> HTMLResponse:
    """Render one domain pack: manifest, activation state and its checks."""
    from ovid2.web.services import health_report_svc, packs_svc

    detail = packs_svc.get_pack_detail(pack_id)
    if detail is None:
        raise not_here("domain pack", pack_id)
    checks = [c for c in health_report_svc.list_checks() if c.get("pack") == pack_id]
    return templates.TemplateResponse(
        request, "pack_detail.html", {"pack": detail, "checks": checks}
    )


# ---------------------------------------------------------------------------
# Pipelines (W7)
# ---------------------------------------------------------------------------


def _flatten_pipeline_edit_form(raw_form: Any) -> dict[str, str]:
    """Collapse the pipeline editor's multi-value fields into the flat shape.

    UI rule U2: the editor renders stages as ``transformations`` checkboxes
    and (for ``tables_mode=all`` kinds) tables as a ``tables_mode`` choice +
    ``tables_pick`` checkboxes. :func:`_build_pipeline_write` reads
    space-separated strings, so join the lists here:

    - ``transformations`` — every ticked stage, or ``all`` when all five
      are ticked;
    - ``packages`` — every ticked report cycle (absent when the form does
      not show them, which keeps the saved ones);
    - ``tables`` — ``all`` for ``tables_mode=all``, the ticked tables for
      ``tables_mode=pick``; copy / move post a plain ``tables`` text field
      (no ``tables_mode``) which passes through unchanged;
    - what is chosen at run time (``input_open`` / ``output_open`` /
      ``tables_open``) is saved as empty.

    Args:
        raw_form: The Starlette ``FormData``.

    Returns:
        A ``{name: str}`` dict.
    """
    from ovid2.web.services.pipeline_plan_svc import TRANSFORMATION_STAGES

    form = {k: str(v) for k, v in raw_form.items()}
    stages = [str(v) for v in raw_form.getlist("transformations") if str(v).strip()]
    if stages:
        form["transformations"] = (
            "all" if set(stages) >= set(TRANSFORMATION_STAGES) else " ".join(stages)
        )
    if "packages" in form:
        form["packages"] = " ".join(str(v) for v in raw_form.getlist("packages") if str(v).strip())
    mode = form.pop("tables_mode", "")
    picked = [str(v) for v in raw_form.getlist("tables_pick") if str(v).strip()]
    form.pop("tables_pick", None)
    if mode == "all":
        form["tables"] = "all"
    elif mode == "pick":
        if not picked:
            form["__error__"] = "Pick at least one table, or run all of them."
        form["tables"] = " ".join(picked)
    for side in ("input", "output"):
        if form.pop(f"{side}_open", "") == "1":
            form[f"{side}_address"] = ""
    if form.pop("tables_open", "") == "1":
        form["tables"] = ""
    return form


def _build_pipeline_write(form: dict[str, str]) -> PipelineWrite:
    """Parse a pipeline form dict into a :class:`PipelineWrite`."""
    if form.get("__error__"):
        raise ValueError(form["__error__"])
    trigger_type = str(form.get("trigger_type", "manual")).strip() or "manual"
    trigger_kwargs: dict[str, object] = {"type": trigger_type}
    if trigger_type == "cron":
        cron = str(form.get("cron", "")).strip()
        trigger_kwargs["cron"] = cron or None
    if trigger_type == "interval":
        raw = str(form.get("interval_minutes", "")).strip()
        trigger_kwargs["interval_minutes"] = int(raw) if raw else None
    if trigger_type == "watch":
        raw = str(form.get("watch_min_wait_minutes", "")).strip()
        trigger_kwargs["watch_min_wait_minutes"] = int(raw) if raw else None
    cdm_value = str(form.get("cdm", "")).strip() or None
    input_cdm_value = str(form.get("input_cdm", "")).strip() or None
    kind = normalize_kind(form.get("kind"))
    # copy/move cannot use ``all`` (``ovid2 tools copy|move`` has no such
    # sentinel), so never default their tables to ``["all"]`` — an empty
    # field is a valid "open" choice validated as such by
    # ``pipelines_svc._validate_kind``. Every other kind keeps the
    # ``["all"]`` fallback.
    parsed_tables = [t for t in str(form.get("tables", "")).split() if t]
    from ovid2.web.kinds import get_kind as _get_kind

    _spec = _get_kind(kind)
    if _spec and _spec.tables_mode == "explicit":
        _input_addr = str(form.get("input_address", "")).strip()
        if parsed_tables == ["all"]:
            from ovid2.web.services._table_expand import (
                source_supports_expand_all,
            )

            # Preserve the ``all`` sentinel only for sources that can
            # expand it (validated again in ``write_pipeline``); every
            # other explicit source drops a stray ``all`` token.
            tables = ["all"] if source_supports_expand_all(_input_addr) else []
        else:
            tables = [t for t in parsed_tables if t != "all"]
    else:
        tables = parsed_tables or ["all"]
    return PipelineWrite(
        kind=kind,
        cdm=cdm_value,
        input_cdm=input_cdm_value,
        pipeline=str(form.get("pipeline", "")).strip(),
        input_address=str(form.get("input_address", "")).strip(),
        output_address=str(form.get("output_address", "")).strip(),
        tables=tables,
        packages=str(form.get("packages", "")).split(),
        transformations=[t for t in str(form.get("transformations", "")).split() if t] or ["all"],
        engine=str(form.get("engine", "pyspark")).strip() or "pyspark",
        workers=int(form.get("workers", "25") or 25),
        sf_database=(str(form.get("sf_database", "")).strip() or None),
        sf_account=(str(form.get("sf_account", "")).strip() or None),
        sf_schema=(str(form.get("sf_schema", "")).strip() or None),
        stderr_log=bool(form.get("stderr_log")),
        allow_overwrite=bool(form.get("allow_overwrite")),
        enabled=bool(form.get("enabled")),
        trigger=PipelineTrigger(**trigger_kwargs),
    )


def _build_new_pipeline_write(
    form: dict[str, str],
    *,
    name: str,
    kind: str,
    cdm: str | None,
    input_address: str,
    output_address: str,
    pipeline: str | None = None,
) -> PipelineWrite:
    """Build a :class:`PipelineWrite` from the simplified new-pipeline form.

    The new-pipeline form asks only for name / type / cdm / storage /
    warehouse / trigger. ``pipeline`` defaults to ``name`` (the package
    is scaffolded under that name for ETL); for ``analysis`` the caller
    passes the chosen existing package so the run reuses its formatters +
    dictionaries.     For ``dq_checks`` the operator picks EDC report-cycle
    packages (the pipeline's 'type') instead — read from the ``packages``
    form field. Tables and transformations default to ``all``; the
    operator refines them later on the edit form. The form does not ask for
    ``workers``, so they are the ones of the settings.

    ``copy`` / ``move`` are the exception: ``ovid2 tools copy|move``
    cannot expand ``all``, so we never default their tables to ``all``.
    The wizard's copy/move Tables card submits a whitespace-separated
    ``tables`` list (with any stray ``all`` token dropped); an empty
    list is a deliberate "open" choice (tables are picked on the
    ``/submit`` form). ``pipelines_svc._validate_kind`` accepts the
    empty list and rejects only the literal ``['all']``.
    """
    trigger_type = form.get("trigger_type", "watch").strip() or "watch"
    cron: str | None = None
    interval_minutes: int | None = None
    watch_min_wait_minutes: int | None = None
    if trigger_type == "cron":
        cron = form.get("cron", "").strip() or None
    if trigger_type == "interval":
        raw = form.get("interval_minutes", "").strip()
        interval_minutes = int(raw) if raw else None
    if trigger_type == "watch":
        raw = form.get("watch_min_wait_minutes", "").strip()
        watch_min_wait_minutes = int(raw) if raw else None
    # EDC report-cycle packages arrive as a whitespace/comma-separated
    # list (the radio/checkbox picker submits space-joined ids).
    packages = [p.strip() for p in form.get("packages", "").replace(",", " ").split() if p.strip()]
    # copy/move cannot use ``all`` — read the wizard's explicit list and
    # drop any stray ``all`` token. An empty list is a valid "open"
    # choice (tables picked on the /submit form). Every other kind keeps
    # the ``PipelineWrite`` default of ``["all"]``.
    extra: dict[str, object] = {}
    from ovid2.web.kinds import get_kind as _get_kind

    _spec = _get_kind(kind)
    if _spec and _spec.tables_mode == "explicit":
        extra["tables"] = [t for t in form.get("tables", "").split() if t and t != "all"]
    elif form.get("etl_tables", "").strip():
        # Wizard ETL table subset (``all`` when not narrowed).
        extra["tables"] = form["etl_tables"].split()
    defaults = settings_svc.get_settings().defaults
    return PipelineWrite(
        kind=kind,
        cdm=cdm,
        pipeline=pipeline or name,
        input_address=input_address,
        output_address=output_address,
        packages=packages,
        engine=form.get("engine", "").strip() or defaults.engine,
        workers=int(form.get("workers") or defaults.workers),
        allow_overwrite=bool(form.get("allow_overwrite")),
        enabled=bool(form.get("enabled")),
        trigger=PipelineTrigger(
            type=trigger_type,
            cron=cron,
            interval_minutes=interval_minutes,
            watch_min_wait_minutes=watch_min_wait_minutes,
        ),
        **extra,
    )


def _list_registered_cdms() -> list[str]:
    """Return the sorted list of registered CDM names for form <select>s.

    Local helper (rather than a module-level import) so
    ``test_web_no_pipeline_imports`` remains satisfied — the CDM
    package is not on its forbidden roots list, but keeping the import
    inline documents the intent that this is a read-only lookup.
    """
    from ovid2.cdm import registered_cdms

    return sorted(registered_cdms())


@router.get("/routes", response_class=HTMLResponse, include_in_schema=False)
def routes_page_redirect() -> RedirectResponse:
    """Back-compat: the legacy ``/routes`` list moved to ``/pipelines``.

    Kept as a 307 redirect so bookmarked ``/routes`` links keep
    resolving after the config object was renamed to *pipeline*.
    """
    return RedirectResponse(url="/pipelines", status_code=307)


def _lists_tables(kind: str, input_address: str | None) -> bool:
    """Whether a pipeline that names its tables may leave them out.

    That works for a type with an explicit list (copy, move) whose input
    can list its own tables: the run then takes all of them.
    """
    from ovid2.web.kinds import get_kind
    from ovid2.web.services._table_expand import source_supports_expand_all

    spec = get_kind(kind)
    return (
        spec is not None
        and spec.tables_mode == "explicit"
        and bool(input_address)
        and source_supports_expand_all(str(input_address))
    )


@router.get("/pipelines", response_class=HTMLResponse, include_in_schema=False)
def pipelines_page(request: Request) -> HTMLResponse:
    """List every pipeline (backed by pipeline configs), grouped by type."""
    rows = pipelines_svc.list_pipelines()
    return templates.TemplateResponse(
        request,
        "pipelines.html",
        {
            "groups": pipelines_svc.list_pipelines_grouped(),
            "pipeline_configs": rows,
            "lists_tables": {r.name for r in rows if _lists_tables(r.kind, r.input_address)},
            # Packages the "Customize" builder can open.
            "package_names": set(pipelines_meta_svc.discover_pipelines()),
            # UI rule U2: the CDM filter is a select over registered CDMs.
            "cdms": _list_registered_cdms(),
        },
    )


def _new_pipeline_context(
    *,
    error: str | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, object]:
    """Build the template context for the "new pipeline" form.

    Shared by the GET handler (:func:`pipeline_config_new_page`) and the
    POST error path (:func:`pipeline_config_create_post`) so the choices
    offered (templates, storage accounts, kinds, packages, CDMs) stay in
    sync between a fresh render and a re-render after a validation error.

    ``form`` carries the operator's submitted values back into the
    template (as ``values``) so an error never wipes the form — every
    field re-populates from it. It is ``None`` on the initial GET (blank
    form with static defaults) and the raw submitted dict on an error
    re-render.

    Args:
        error: A flash-error message to surface at the top of the form.
        form: The submitted form values to re-populate fields with, or
            ``None`` for a fresh (blank) form.

    Returns:
        The Jinja2 template context dict.
    """
    from ovid2.web.kinds import kind_choices

    return {
        "templates": templates_svc.list_pipeline_templates(),
        "kind_choices": kind_choices(),
        "installed_packages": pipelines_meta_svc.discover_pipelines(),
        "cycle_packages": health_report_svc.list_packages(),
        "cdms": _list_registered_cdms(),
        # The engine select offers the engines that are set up, then every
        # registered engine type, so a fresh install is not limited to the
        # default engine. Read-only summaries only; no pipeline / core
        # import (test_web_no_pipeline_imports.py).
        "engines": engines_svc.list_engines(),
        "engine_types": [t.type for t in engines_svc.list_engine_types()],
        "engine_families": _engine_families(),
        "default_engine": settings_svc.get_settings().defaults.engine,
        # Identity overrides submitted on an error re-render
        # (``identity__<KEY>`` fields) — re-applied over template defaults.
        "identity_prefill": {
            k[len("identity__") :]: v for k, v in (form or {}).items() if k.startswith("identity__")
        },
        "is_preset": False,
        "error": error,
        "values": form,
    }


def _kind_choices() -> list[dict[str, Any]]:
    """Return :func:`ovid2.web.kinds.kind_choices` (lazy import)."""
    from ovid2.web.kinds import kind_choices

    return kind_choices()


def _engine_uses_workers(engine: str | None) -> bool:
    """Return ``True`` when ``engine`` is sized by the *Workers* field (Spark)."""
    from ovid2.config.engines import engine_uses_workers

    return engine_uses_workers(engine)


def _engine_families() -> dict[str, str]:
    """Return ``{engine_type: family}`` for every registered engine type."""
    from ovid2.config.engines import engine_family, list_engine_types

    return {t: engine_family(t) or "" for t in list_engine_types()}


@router.get("/pipelines/new", response_class=HTMLResponse, include_in_schema=False)
def pipeline_config_new_page(
    request: Request,
    error: str | None = None,
    kind: str | None = None,
    template: str | None = None,
) -> HTMLResponse:
    """Render the "new pipeline" form.

    The create form asks only for what a pipeline needs: a name, a
    pipeline type (kind), a CDM + template (ETL only), input / output
    storage accounts (browsed with the storage picker), a warehouse, and
    a trigger (defaulting to ``watch``). For ETL the matching pipeline
    package is scaffolded from the chosen template on submit — the
    operator never picks from a list of installed packages (the package
    is named after the pipeline). See :func:`pipeline_config_create_post`.
    """
    preset: dict[str, str] | None = None
    if kind or template:
        # ``?kind=`` / ``?template=`` preselect (e.g. from the packages page).
        preset = {"kind": normalize_kind(kind) if kind else "etl", "template": template or ""}
    context = _new_pipeline_context(error=error, form=preset)
    context["is_preset"] = preset is not None
    return templates.TemplateResponse(request, "pipeline_new_config.html", context)


@router.post(
    "/pipelines",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def pipeline_config_create_post(
    request: Request,
) -> HTMLResponse | RedirectResponse:
    """Create a brand-new pipeline.

    For ``kind=etl`` this first scaffolds a pipeline package named after
    the pipeline (cloning the chosen template) so the config's
    ``pipeline`` field — which the worker uses to select the
    formatter/mapper/fixer package — resolves to a real, installed
    package. Every kind binds ``pipeline == name``; there is no
    package-selection dropdown.

    On any validation error the form is **re-rendered in place** (HTTP
    400) with the operator's submitted values threaded back through the
    template, so a mistake never wipes what they entered. Only a
    successful create redirects (Post/Redirect/Get) to the new pipeline.
    """
    raw_form = await request.form()
    form = {k: str(v) for k, v in raw_form.items()}
    # ``packages`` is a multi-value checkbox group (the EDC cycle picker
    # for dq_checks). ``.items()`` above collapses repeats to the last
    # value, so re-read all of them and fold into a single space-joined
    # string — both the config builder and the error re-render then read
    # ``form['packages']`` uniformly.
    picked_packages = [str(v) for v in raw_form.getlist("packages") if str(v).strip()]
    if picked_packages:
        form["packages"] = " ".join(picked_packages)
    # ETL table subset (wizard "Tables" picker): every checked table, or
    # the ``all`` sentinel when the operator kept every configured table.
    picked_tables = [str(v) for v in raw_form.getlist("etl_tables") if str(v).strip()]
    if picked_tables and form.get("etl_tables_mode", "all") == "pick":
        form["etl_tables"] = " ".join(picked_tables)
    else:
        form.pop("etl_tables", None)
    name = form.get("name", "").strip()

    def _error(message: str) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "pipeline_new_config.html",
            _new_pipeline_context(error=message, form=form),
            status_code=400,
        )

    kind = normalize_kind(form.get("kind"))
    cdm = form.get("cdm", "").strip() or None
    # The create flow is registry-driven: each kind's
    # :attr:`~ovid2.run_kinds.KindSpec.create_flow` selects one of four
    # behaviours. ``name`` is always the config label; ``pipeline`` is
    # the installed package (``pick_package``) or the label itself
    # (every other flow).
    from ovid2.web.kinds import get_kind as _get_kind

    _spec = _get_kind(kind)
    _create_flow = _spec.create_flow if _spec else "plain"
    pipeline_name = name
    try:
        # scaffold_package (etl): scaffold a package = the pipeline name
        # from a template — unless a package with that name already
        # exists (e.g. scaffolded earlier via /pipeline-packages/new or
        # the CLI), in which case reuse it and only create the config.
        if _create_flow == "scaffold_package" and name not in set(
            pipelines_meta_svc.discover_pipelines()
        ):
            template_id = form.get("template", "").strip()
            if not template_id:
                return _error("Choose a template.")
            identity = {
                k[len("identity__") :]: v.strip()
                for k, v in form.items()
                if k.startswith("identity__") and v.strip()
            }
            scaffold = templates_svc.scaffold_pipeline(
                ScaffoldPipelineRequest(name=name, template=template_id, identity=identity),
                actor="web",
            )
            # Default the CDM to the template's target when unset.
            cdm = cdm or scaffold.cdm
        elif _create_flow == "pick_package":
            # analysis runs over an existing installed package, chosen on
            # the form. ``pipeline`` is that package; ``name`` remains the
            # config label so several configs can target one package.
            pipeline_name = form.get("package", "").strip()
            if not pipeline_name:
                return _error("Choose a package.")
        elif _create_flow == "cycle_packages":
            # dq_checks is package-free: it runs EDC report-cycle checks
            # (the pipeline's 'type'), so require at least one cycle
            # package selection. ``pipeline`` stays bound to ``name``.
            picked = [p for p in form.get("packages", "").replace(",", " ").split() if p.strip()]
            if not picked:
                return _error("Choose at least one report cycle.")

        # 2. The two sides, as address names. A side that is chosen at run
        #    time (input_open / output_open == "1") stays empty.
        sides = ("input", "output")
        at_run_time = {r for r in sides if form.get(f"{r}_open", "").strip() in ("1", "true", "on")}
        for role in sides:
            picked_here = form.get(f"{role}_connection") or form.get(f"{role}_address")
            if role not in at_run_time and not (picked_here or "").strip():
                return _error(f"Choose the {role}, now or at run time.")
        resolved = {r: "" if r in at_run_time else _chosen_side(form, r) for r in sides}

        # 3. Build the config. ``pipeline`` is the chosen package for
        #    analysis/dq_checks, else it is bound to ``name``.
        payload = _build_new_pipeline_write(
            form,
            name=name,
            kind=kind,
            cdm=cdm,
            input_address=resolved["input"],
            output_address=resolved["output"],
            pipeline=pipeline_name,
        )
        pipelines_svc.write_pipeline(name, payload, actor="web", create_only=True)
        assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    except (
        pipelines_svc.PipelineError,
        templates_svc.ScaffoldError,
        addresses_svc.AddressError,
        ValueError,
    ) as exc:
        return _error(str(exc))
    return go_to(f"/pipelines/{name}", flash="Saved.")


@router.get(
    "/pipelines/{name}/edit",
    response_class=HTMLResponse,
    include_in_schema=False,
)
def pipeline_config_edit_page(
    request: Request, name: str, error: str | None = None
) -> HTMLResponse:
    """Render the edit form for an existing pipeline."""
    detail = pipelines_svc.get_pipeline(name)
    if detail is None:
        raise not_here("pipeline", name)
    from ovid2.web.kinds import kind_choices
    from ovid2.web.services.pipeline_plan_svc import TRANSFORMATION_STAGES

    auto = _cdm_for(None, detail.pipeline)
    return templates.TemplateResponse(
        request,
        "pipeline_edit.html",
        {
            "name": name,
            "pipeline_config": detail,
            "has_package": detail.pipeline in set(pipelines_meta_svc.discover_pipelines()),
            # What "Auto" stands for in the two data model selects.
            "auto_cdm": auto.name if auto else "",
            "package_input_cdm": pipelines_meta_svc.package_input_cdm(detail.pipeline),
            "cycle_packages": health_report_svc.list_packages(),
            "kind_choices": kind_choices(),
            "cdms": _list_registered_cdms(),
            # UI rule U2 — engine / stages / tables are pickers.
            "engines": engines_svc.list_engines(),
            "engine_types": [t.type for t in engines_svc.list_engine_types()],
            "engine_families": _engine_families(),
            "transformation_stages": list(TRANSFORMATION_STAGES),
            "cdm_tables": _cdm_tables_for(detail.cdm, detail.pipeline),
            "error": error,
        },
    )


def _cdm_for(cdm: str | None, pipeline: str) -> CdmHandle | None:
    """Return the data model ``cdm`` (or the one the package uses).

    Read-only registry lookup for the table pickers; an unresolvable one is
    ``None``, so the page still renders.
    """
    from ovid2.cdm.registry import get_cdm, resolve_cdm_for_pipeline

    try:
        return get_cdm(cdm) if cdm else resolve_cdm_for_pipeline(pipeline)
    except (ValueError, ImportError):
        return None


def _cdm_tables_for(cdm: str | None, pipeline: str) -> list[str]:
    """Return the tables of :func:`_cdm_for`, ``[]`` when there is none."""
    handle = _cdm_for(cdm, pipeline)
    return list(handle.tables()) if handle else []


@router.post(
    "/pipelines/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
def pipeline_config_delete_post(request: Request, name: str) -> RedirectResponse:
    """Delete a pipeline and return to the index."""
    try:
        pipelines_svc.delete_pipeline(name, actor="web")
    except pipelines_svc.PipelineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return go_to("/pipelines", flash=f"Deleted {name}.")


@router.post(
    "/pipelines/{name}/run",
    response_class=HTMLResponse,
    response_model=None,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.SUBMIT_JOBS))],
)
async def pipeline_config_run_post(
    request: Request,
    name: str,
    batch_id: str = Form(""),
    tables: str = Form(""),
    confirm_overwrite: bool = Form(False),
) -> HTMLResponse | RedirectResponse:
    """Start a run of a saved pipeline and go to the run's page.

    ``batch_id`` is *derived* by ``jobs_svc`` from the input address: the
    complete Data Space path of the input location (storage account +
    folder path / ``DATABASE/SCHEMA``). Every address is the exact
    location of its data — the batch id is a label and is never appended
    to an address. A posted ``batch_id`` is only a fallback label for
    legacy (connectionless) inputs.

    An occupied output renders the overwrite confirmation (409) instead
    of submitting.

    A pipeline may leave its input or output *open*. The run window
    (``_run_window.html``) asks for an open side (:func:`_chosen_side`),
    for this one run. A side that is still open goes to Run a pipeline
    with everything the pipeline has saved, so it can be chosen there.

    ``tables`` names the tables of this one run, for the ``copy`` /
    ``move`` pipelines that leave them open (logical names or
    ``LOGICAL=SOURCE``). Empty keeps the saved tables; ``all`` works when
    the input can list its tables (``jobs_svc`` says so when it cannot).
    """
    raw_fields = await _form_fields(request)
    detail = pipelines_svc.get_pipeline(name)
    if detail is None:
        raise not_here("pipeline", name)
    page_url = f"/pipelines/{quote(name)}"

    input_address = (detail.input_address or "").strip()
    output_address = (detail.output_address or "").strip()
    try:
        chosen_input = "" if input_address else _chosen_side(dict(raw_fields), "input")
        chosen_output = "" if output_address else _chosen_side(dict(raw_fields), "output")
    except addresses_svc.AddressError as exc:
        return go_to(page_url, error=exc)

    named = [t for t in tables.split() if t != "all"]
    if not (input_address or chosen_input) or not (output_address or chosen_output):
        saved = [t for t in detail.tables if t != "all"]
        asked = {
            # The package (or the label), not the name of the pipeline.
            "pipeline": detail.pipeline,
            "kind": detail.kind,
            "engine": detail.engine,
            "input_address": chosen_input or input_address,
            "output_address": chosen_output or output_address,
            "batch_id": batch_id.strip(),
            "tables": " ".join(named or saved),
            "transformations": " ".join(detail.transformations),
            "packages": " ".join(detail.packages),
            "workers": detail.workers,
        }
        return RedirectResponse(
            url="/submit?" + urlencode({k: v for k, v in asked.items() if v}, quote_via=quote),
            status_code=303,
        )

    try:
        response = pipelines_svc.run_now(
            name,
            actor="web",
            batch_id=batch_id.strip() or None,
            input_address=chosen_input or None,
            output_address=chosen_output or None,
            tables=named or (["all"] if tables.strip() else None),
            confirm_overwrite=confirm_overwrite,
        )
    except pipelines_svc.OverwriteRequired as exc:
        return _overwrite_confirm_page(
            request,
            action=f"{page_url}/run",
            fields=raw_fields,
            output_address=exc.output_address,
            tables=exc.tables,
            back_url=page_url,
        )
    except pipelines_svc.PipelineError as exc:
        return go_to(page_url, error=exc)
    return RedirectResponse(url=f"/runs/{response.instance_id}", status_code=303)


@router.post(
    "/pipelines/{name}/enable",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.SUBMIT_JOBS))],
)
def pipeline_config_enable_post(request: Request, name: str) -> RedirectResponse:
    """Enable a pipeline and redirect to its detail page."""
    try:
        pipelines_svc.set_enabled(name, True, actor="web")
    except pipelines_svc.PipelineError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(url=f"/pipelines/{name}", status_code=303)


@router.post(
    "/pipelines/{name}/disable",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.SUBMIT_JOBS))],
)
def pipeline_config_disable_post(request: Request, name: str) -> RedirectResponse:
    """Disable a pipeline and redirect to its detail page."""
    try:
        pipelines_svc.set_enabled(name, False, actor="web")
    except pipelines_svc.PipelineError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(url=f"/pipelines/{name}", status_code=303)


@router.get("/pipelines/{name}", response_class=HTMLResponse, include_in_schema=False)
def pipeline_config_detail_page(
    request: Request, name: str, flash: str | None = None
) -> HTMLResponse:
    """Render one pipeline's page: its flow, its facts and its newest runs."""
    from ovid2.web.services import atlas_svc

    detail = pipelines_svc.get_pipeline(name)
    if detail is None:
        raise not_here("pipeline", name)
    return templates.TemplateResponse(
        request,
        "pipeline_config_detail.html",
        {
            "pipeline_config": detail,
            "flash": flash,
            "has_package": detail.pipeline in set(pipelines_meta_svc.discover_pipelines()),
            "uses_workers": _engine_uses_workers(detail.engine),
            "lists_tables": _lists_tables(detail.kind, detail.input_address),
            "links": _flow_links(detail.input_address, detail.engine, detail.output_address),
            "recent_runs": atlas_svc.config_runs(name, limit=5)["runs"],
        },
    )


def _flow_links(
    input_name: str | None, engine: str | None, output_name: str | None
) -> dict[str, str]:
    """Return the page behind each box of a flow (``""`` where there is none).

    A run keeps the names it was started with, so a location or an engine
    may have been deleted since. An engine *type* (``duckdb``) is a valid
    engine without a page of its own.
    """

    def _location_url(name: str | None) -> str:
        known = bool(name) and addresses_svc.get_address(str(name)) is not None
        return f"/addresses/{quote(str(name))}" if known else ""

    engine_known = bool(engine) and engines_svc.get_engine(str(engine)) is not None
    return {
        "input": _location_url(input_name),
        "engine": f"/engines/{quote(str(engine))}" if engine_known else "",
        "output": _location_url(output_name),
    }


@router.post(
    "/pipelines/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
async def pipeline_config_update_post(request: Request, name: str) -> RedirectResponse:
    """Save an edited pipeline."""
    raw_form = await request.form()
    form = _flatten_pipeline_edit_form(raw_form)
    try:
        name = _rename_from_form("pipeline", name, form)
    except rename_svc.RenameError as exc:
        return go_to(f"/pipelines/{name}/edit", error=exc)
    try:
        payload = _build_pipeline_write(form)
        saved = pipelines_svc.get_pipeline(name)
        if saved is not None and "packages" not in form:
            payload.packages = list(saved.packages)
        pipelines_svc.write_pipeline(name, payload, actor="web")
    except (pipelines_svc.PipelineError, ValueError) as exc:
        return go_to(f"/pipelines/{name}/edit", error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/pipelines/{name}", flash="Saved.")


# ---------------------------------------------------------------------------
# Settings (W7)
# ---------------------------------------------------------------------------


@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
def settings_page(
    request: Request,
    flash: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """Render the global settings form."""
    from ovid2.web import words
    from ovid2.web.services import profiles_svc

    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "settings": settings_svc.get_settings(),
            "connections": connections_svc.list_connections(),
            # UI rule U2 — engine / secret ref / timezone are selects.
            "engines": engines_svc.list_engines(),
            "engine_types": [t.type for t in engines_svc.list_engine_types()],
            "engine_families": _engine_families(),
            # The names a settings profile gives the same settings.
            "labels": words.profile_labels(profiles_svc.schema()),
            # Secret *file names* only (the /secrets page lists them too);
            # never keys or values.
            "secret_refs": [s.name for s in secrets_svc.list_secrets()],
            "timezones": _timezones(),
            "flash": flash,
            "error": error,
        },
    )


@router.get(
    "/settings/profiles",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.ADMIN_ALL))],
)
def settings_profiles_page(request: Request, name: str | None = None) -> HTMLResponse:
    """Render the settings profiles: the list, or the form of profile ``?name=``.

    Both pages write through ``/api/v1/settings/profiles``. The form's fields
    are drawn from the profile schema; this route supplies the closed value
    lists its selects need (UI rule U2) and the names of its settings.
    Secrets appear as file *names* only.
    """
    from ovid2.packs import discovery as packs_discovery
    from ovid2.web import words
    from ovid2.web.services import llms_svc, profiles_svc

    listing = profiles_svc.list_profiles()
    if not name:
        return templates.TemplateResponse(request, "settings_profiles.html", {"listing": listing})
    if name not in {p["name"] for p in listing["profiles"]}:
        raise not_here("profile", name)

    def named(kinds: list[str]) -> list[tuple[str, str]]:
        return [(kind, words.type_name(kind)) for kind in kinds]

    engine_types = named([t.type for t in engines_svc.list_engine_types()])
    engines = sorted(e.name for e in engines_svc.list_engines())
    choices = {
        "connection_types": named([t.type for t in connections_svc.list_connection_types()]),
        "engine_types": engine_types,
        "engines": [*engines, *(t for t in engine_types if t[0] not in engines)],
        "llm_providers": named([p.provider for p in llms_svc.list_providers()]),
        "secrets": [s.name for s in secrets_svc.list_secrets()],
        "packs": sorted(p.id for p in packs_discovery.all_packs()),
        "timezones": _timezones(),
    }
    return templates.TemplateResponse(
        request,
        "settings_profile.html",
        {
            "name": name,
            "active": listing["active"] == name,
            "choices": choices,
            "labels": words.profile_labels(profiles_svc.schema()),
        },
    )


def _timezones() -> list[str]:
    """Return every IANA timezone name, ``UTC`` first (settings ``<select>``)."""
    from zoneinfo import available_timezones

    names = sorted(t for t in available_timezones() if "/" in t and not t.startswith("Etc/"))
    return ["UTC", *names]


@router.post(
    "/settings",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.ADMIN_ALL))],
)
async def settings_post(request: Request, _csrf: None = Depends(require_csrf)) -> RedirectResponse:
    """Persist the settings form."""
    form = dict(await request.form())
    # Preserve subsections that the form does not surface (ods,
    # fs_picker) so a save through this page doesn't silently reset
    # them to defaults.
    current = settings_svc.get_settings()
    try:
        payload = GlobalSettings(
            defaults=SettingsDefaults(
                engine=str(form.get("defaults_engine", "pyspark")).strip() or "pyspark",
                workers=int(_form_text(form.get("defaults_workers", "25")) or 25),
            ),
            worker=SettingsWorker(
                poll_interval_seconds=float(_form_text(form.get("worker_poll", "2.0")) or 2.0),
                route_dispatch_enabled=bool(form.get("route_dispatch_enabled")),
            ),
            ui=SettingsUi(
                dashboard_poll_ms=int(_form_text(form.get("ui_dash", "3000")) or 3000),
                run_events_poll_ms=int(_form_text(form.get("ui_run", "2000")) or 2000),
                display_timezone=(
                    str(form.get("ui_tz", "America/New_York")).strip() or "America/New_York"
                ),
            ),
            notifications=SettingsNotifications(
                smtp_host=str(form.get("smtp_host", "")).strip(),
                smtp_port=int(_form_text(form.get("smtp_port", "25")) or 25),
                smtp_from=str(form.get("smtp_from", "")).strip(),
                smtp_to=[t for t in str(form.get("smtp_to", "")).split() if t],
                smtp_secret_ref=(str(form.get("smtp_secret_ref", "")).strip() or None),
            ),
            retention=SettingsRetention(
                event_log_days=int(_form_text(form.get("event_log_days", "30")) or 30),
                web_jobs_days=int(_form_text(form.get("web_jobs_days", "90")) or 90),
            ),
            ods=current.ods,
            fs_picker=current.fs_picker,
            llm=current.llm,
            # The form never edits auth; dropping it would silently reset
            # providers / cookie name / the enabled flag to defaults.
            auth=current.auth,
            admin=SettingsAdmin(
                storage_account=(str(form.get("admin_storage_account", "")).strip() or None),
            ),
        )
        settings_svc.save_settings(payload, actor="web")
        assistant_drafts_svc.complete_from_form(request, form, {})
    except (settings_svc.SettingsError, ValueError) as exc:
        return go_to("/settings", error=exc)
    return go_to("/settings", flash="Saved.")


# ---------------------------------------------------------------------------
# Ovid Data Space
# ---------------------------------------------------------------------------


@router.get(
    "/dataspace",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PIPELINE_DATA))],
)
def dataspace_root_page(request: Request) -> HTMLResponse:
    """Render the Data Space explorer at the root (every storage account)."""
    return _dataspace_page(request, "/")


@router.get(
    "/dataspace/{ods_path:path}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PIPELINE_DATA))],
)
def dataspace_path_page(request: Request, ods_path: str) -> HTMLResponse:
    """Render the explorer opened at ``/<account>/<path…>`` (folder, schema or table).

    The page is a client-side explorer (``static/dataspace_explorer.js``):
    a collapsible tree of every storage account (grouped by storage type
    or sorted by name) plus a detail pane. The server renders the shell,
    the storage-account list and the initial path; the browser fetches
    folder listings and table details from ``/api/v1/dataspace*``.
    """
    return _dataspace_page(request, "/" + ods_path.strip("/"))


def _dataspace_page(request: Request, path: str) -> HTMLResponse:
    """Shared renderer for the Data Space explorer shell."""
    try:
        target = dataspace_svc.resolve_path(path)
        accounts = dataspace_svc.list_path("/")
    except dataspace_svc.OdsServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    crumbs: list[tuple[str, str]] = []
    acc = ""
    for part in [p for p in target.path.split("/") if p]:
        acc += "/" + part
        crumbs.append((part, acc))
    from ovid2.web.services import dataspace_table_svc
    from ovid2.web.templating import has_cap

    can_submit = has_cap(request, "submit_jobs")
    return templates.TemplateResponse(
        request,
        "dataspace.html",
        {
            "target": target,
            "accounts": accounts.entries,
            "crumbs": crumbs,
            "can_submit": can_submit,
            "boot": {
                "path": target.path,
                "connection": target.connection,
                "type": target.type,
                "accounts": [
                    {"name": a.name, "path": a.path, "type": a.type} for a in accounts.entries
                ],
                "export_limits": dataspace_table_svc.export_limits(),
                "can_submit": can_submit,
            },
        },
    )


# ---------------------------------------------------------------------------
# Filesystem picker HTMX partial
# ---------------------------------------------------------------------------


@router.get("/fs/picker", response_class=HTMLResponse, include_in_schema=False)
def fs_picker_partial(
    request: Request,
    target: str = Query(..., description="ID of the form field to populate."),
    path: str | None = Query(None, description="Directory to list."),
    show_hidden: bool | None = Query(None),
) -> HTMLResponse:
    """Render the directory-picker modal body for an HTMX swap."""
    context: dict[str, object] = {"target": target}
    try:
        roots = fs_svc.list_roots()
    except Exception:
        roots = None
    context["roots"] = roots.roots if roots is not None else []
    try:
        listing = fs_svc.list_dir(path, show_hidden=show_hidden)
    except fs_svc.FsPickerDisabledError as exc:
        context["error"] = f"Filesystem picker is disabled: {exc}"
        return templates.TemplateResponse(request, "_fs_picker.html", context)
    except fs_svc.FsNotFoundError as exc:
        context["error"] = str(exc)
        return templates.TemplateResponse(request, "_fs_picker.html", context)
    except fs_svc.FsAccessError as exc:
        context["error"] = str(exc)
        return templates.TemplateResponse(request, "_fs_picker.html", context)
    context["listing"] = listing
    return templates.TemplateResponse(request, "_fs_picker.html", context)


# ---------------------------------------------------------------------------
# Dev-only: <ovid-mark> demo (``/dev/ovid-mark``)
# ---------------------------------------------------------------------------


@router.get(
    "/dev/ovid-mark",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PUBLIC))],
)
def dev_ovid_mark(request: Request) -> HTMLResponse:
    """Render the ``<ovid-mark>`` demo (every state, autoplay, four sizes).

    Only served when ``OVID2_DEPLOYMENT=dev``; any other deployment answers
    404 so the page never ships as a public surface.

    Args:
        request: The incoming request.

    Returns:
        The rendered demo page.

    Raises:
        HTTPException: 404 outside a dev deployment.
    """
    from ovid2.config import deployment

    if not deployment.is_dev():
        raise HTTPException(status_code=404, detail="Not Found")
    states = [
        "idle",
        "extract",
        "transform",
        "load",
        "running",
        "sync",
        "success",
        "warning",
        "error",
    ]
    return templates.TemplateResponse(
        request, "dev_ovid_mark.html", {"states": states, "sizes": [300, 96, 48, 24]}
    )
