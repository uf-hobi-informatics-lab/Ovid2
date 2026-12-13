"""Assistant drafts: one operation opened pre-filled for the human to confirm.

The System 1 router (or the general model's ``open_operation_draft``
tool) emits a ``draft_form`` event. :mod:`llm_chat_svc` hands it to
:func:`open_draft`, which — in the trusted web tier —

1. looks the operation up in the closed catalogue
   (:mod:`ovid2.agent_tools.operations`);
2. checks the chatting user's *own* role holds the operation's
   capability (``insufficient_role`` refusal otherwise);
3. re-validates every slot against the live names (a value that is not
   one of the options becomes *missing*; secret slots are always dropped);
4. persists the draft (owner + workspace scoped, 24 h expiry) and returns
   the page URL (``…?assistant_draft=<id>``) or the API draft request.

The page renders the stored values into its form (``base.html`` reads
:func:`page_prefill` through a Jinja global; ``assistant_draft.js`` fills
the fields, marks what is missing and adds a hidden ``assistant_draft``
input). Nothing is saved until the human submits; the page's own POST
handler (RBAC, CSRF, audit, approvals unchanged) then calls
:func:`complete_from_form` with what it created, which is what a plan
verifies before opening its next step.

ADR: the adr-assistant-operation-router design note.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ovid2.agent_tools.operations import (
    Operation,
    clean_slots,
    draft_path,
    form_values,
    get_operation,
    page_url,
    refusal_message,
)
from ovid2.web import db as web_db
from ovid2.web.auth.roles import Capability, Role, has_capability
from ovid2.workspaces import active_workspace

logger = logging.getLogger(__name__)

__all__ = [
    "DRAFT_TTL",
    "Draft",
    "DraftError",
    "DraftRefusedError",
    "complete",
    "complete_from_form",
    "get_draft",
    "live_choices",
    "open_draft",
    "page_prefill",
]

#: How long an unsubmitted draft can be opened.
DRAFT_TTL = timedelta(hours=24)

#: Form field carrying the draft id into the page's POST.
FORM_FIELD = "assistant_draft"


class DraftError(LookupError):
    """Raised when a draft does not exist for this user / workspace (→ 404)."""


class DraftRefusedError(PermissionError):
    """Raised when the operation may not be opened for this user.

    Attributes:
        code: Refusal code from the closed catalogue vocabulary.
        message: User-facing text.
    """

    def __init__(self, code: str, reason: str = "") -> None:
        self.code = code
        self.message = refusal_message(code, reason)
        super().__init__(self.message)


@dataclass(frozen=True)
class Draft:
    """One stored draft."""

    draft_id: str
    user_id: str
    operation: str
    values: dict[str, Any]
    missing: list[str]
    status: str
    outputs: dict[str, Any]
    plan_id: str | None
    step_no: int | None
    created_at: str
    expires_at: str

    @property
    def op(self) -> Operation | None:
        """The catalogue operation (``None`` if it was removed since)."""
        return get_operation(self.operation)


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Live names (web tier: read straight from the services)
# ---------------------------------------------------------------------------


def live_choices(sources: set[str]) -> dict[str, set[str]]:
    """Return the current names for each ``choices_from`` source in ``sources``.

    A source that cannot be listed is left out (its slot is then only
    shape-checked; the page's own select still refuses unknown values).
    """
    from ovid2.run_kinds import all_kinds

    out: dict[str, set[str]] = {}
    for source in sources & _LISTABLE:
        try:
            out[source] = _names_for(source, all_kinds)
        except Exception:  # a listing failure must not break the chat
            logger.warning("Assistant: could not list %s", source, exc_info=True)
    return out


#: Sources the web tier lists itself. Others (report templates, which depend
#: on the caller's ACL) are only shape-checked here; the target route
#: re-validates them.
_LISTABLE = frozenset(
    {
        "kinds",
        "pipeline_packages",
        "pipeline_configs",
        "connections",
        "connection_types",
        "addresses",
        "engines",
        "engine_types",
        "cdms",
        "workflows",
        "report_sources",
    }
)


def _names_for(source: str, all_kinds: Any) -> set[str]:
    from ovid2.web.services import (
        addresses_svc,
        cdms_svc,
        connections_svc,
        engines_svc,
        pipelines_meta_svc,
        pipelines_svc,
        report_sources_svc,
        workflows_svc,
    )

    if source == "kinds":
        return set(all_kinds())
    if source == "pipeline_packages":
        from ovid2.cdm.registry import GENERIC_CDM_LABELS

        return set(pipelines_meta_svc.discover_pipelines()) | set(GENERIC_CDM_LABELS)
    if source == "pipeline_configs":
        return {p.name for p in pipelines_svc.list_pipelines()}
    if source == "connections":
        return {c.name for c in connections_svc.list_connections()}
    if source == "connection_types":
        return {t.type for t in connections_svc.list_connection_types()}
    if source == "addresses":
        return {a.name for a in addresses_svc.list_addresses()}
    if source == "engines":
        return {e.name for e in engines_svc.list_engines()} | {
            t.type for t in engines_svc.list_engine_types()
        }
    if source == "engine_types":
        return {t.type for t in engines_svc.list_engine_types()}
    if source == "cdms":
        return {c.name for c in cdms_svc.list_cdms()}
    if source == "workflows":
        return {w.name for w in workflows_svc.list_workflows()}
    if source == "report_sources":
        page = report_sources_svc.list_sources(limit=500)
        return {str(s.get("source_id") or s.get("id")) for s in page.get("sources", [])}
    raise KeyError(source)


def _map_keys(op: Operation, slots: dict[str, Any]) -> dict[str, set[str]]:
    """Allowed ``field_map`` keys (non-secret field names) for the chosen type."""
    out: dict[str, set[str]] = {}
    for slot in op.slots:
        if not slot.is_map:
            continue
        try:
            keys = _spec_keys(slot.map_spec, slots)
        except (KeyError, ValueError, ImportError):
            # The type is not known yet (e.g. a plan step whose connection an
            # earlier step creates): keep the keys, shape-checked only — the
            # draft is re-validated once the reference resolves.
            continue
        out[slot.map_spec] = keys
    return out


def _spec_keys(spec: str, slots: dict[str, Any]) -> set[str]:
    if spec == "connection_args":
        from ovid2.config import connections as _connections

        fs = _connections.connection_field_spec(str(slots.get("type") or ""))
        return {str(f["name"]) for f in fs["args"]}
    if spec == "engine_args":
        from ovid2.config import engines as _engines

        fs = _engines.engine_field_spec(str(slots.get("type") or ""))
        return {str(f["name"]) for f in fs["args"]}
    if spec == "llm_args":
        from ovid2.config import llms as _llms

        fs = _llms.llm_field_spec(str(slots.get("provider") or ""))
        return {str(f["name"]) for f in fs["args"]}
    if spec == "address_location":
        from ovid2.connections.registry import location_field_spec
        from ovid2.web.services import connections_svc

        detail = connections_svc.get_connection(str(slots.get("connection") or ""))
        if detail is None:
            raise KeyError("connection not known yet")
        return {str(f["name"]) for f in location_field_spec(detail.type)}
    raise KeyError(spec)


# ---------------------------------------------------------------------------
# Create / read / complete
# ---------------------------------------------------------------------------


def _check_role(op: Operation, role: Role) -> None:
    try:
        cap = Capability(op.capability)
    except ValueError as exc:
        raise DraftRefusedError("unsupported_operation", op.id) from exc
    if not has_capability(role, cap):
        raise DraftRefusedError("insufficient_role", op.label)


def validate(
    operation: str, slots: Any, missing: Any, role: Role
) -> tuple[Operation, dict[str, Any], list[str]]:
    """Validate one operation for ``role``; return ``(op, values, missing)``.

    Raises:
        DraftRefusedError: Unknown / general-only operation or insufficient role.
    """
    op = get_operation(str(operation or ""))
    if op is None or op.handler == "general":
        raise DraftRefusedError("unsupported_operation", str(operation or "")[:64])
    _check_role(op, role)
    given = slots if isinstance(slots, dict) else {}
    sources = {s.choices_from for s in op.slots if s.choices_from}
    values, bad = clean_slots(
        op, given, choices=live_choices(sources), map_keys=_map_keys(op, given)
    )
    told = [str(m) for m in (missing or []) if isinstance(m, str) and op.slot(str(m))]
    merged = list(dict.fromkeys([*told, *bad]))
    merged = [m for m in merged if m not in values]
    return op, values, merged


def _labels(op: Operation, names: list[str]) -> list[str]:
    out = []
    for name in names:
        slot = op.slot(name)
        out.append(slot.label if slot else name)
    return out


def open_draft(
    *,
    user_id: str,
    role: Role,
    operation: str,
    slots: Any,
    missing: Any = None,
    session_id: str | None = None,
    plan_id: str | None = None,
    step_no: int | None = None,
) -> dict[str, Any]:
    """Validate, persist and describe one draft.

    Returns:
        ``{draft_id, operation, label, handler, url, draft, missing,
        missing_labels}``. ``url`` is the page to open (``page`` handler)
        or ``None``; ``draft`` is ``{method, path, body}`` for an
        ``api_draft`` handler. ``url`` and ``draft`` are both ``None``
        when a path slot is missing (the browser shows what to provide).

    Raises:
        DraftRefusedError: See :func:`validate`.
    """
    op, values, still = validate(operation, slots, missing, role)
    # Unresolved plan references never reach a page.
    values = {k: v for k, v in values.items() if not (isinstance(v, str) and "{steps." in v)}
    draft_id = uuid.uuid4().hex
    now = _now()
    web_db.ensure_schema()
    with web_db.connect() as conn:
        conn.execute(
            "INSERT INTO web_assistant_drafts (draft_id, user_id, session_id, plan_id, step_no, "
            "operation, values_json, missing_json, status, outputs_json, created_at, updated_at, "
            "expires_at, workspace_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', '{}', ?, ?, ?, ?)",
            (
                draft_id,
                user_id,
                session_id,
                plan_id,
                step_no,
                op.id,
                json.dumps(values),
                json.dumps(still),
                now.isoformat(),
                now.isoformat(),
                (now + DRAFT_TTL).isoformat(),
                active_workspace(),
            ),
        )
    api: dict[str, Any] | None = None
    if op.handler == "api_draft":
        built = draft_path(op, values)
        if built is not None:
            api = {"method": op.draft_method, "path": built[0], "body": built[1]}
    return {
        "draft_id": draft_id,
        "operation": op.id,
        "label": op.label,
        "handler": op.handler,
        "url": page_url(op, values, draft_id),
        "draft": api,
        "missing": still,
        "missing_labels": _labels(op, still),
    }


def _row_to_draft(row: Any) -> Draft:
    return Draft(
        draft_id=str(row["draft_id"]),
        user_id=str(row["user_id"]),
        operation=str(row["operation"]),
        values=json.loads(str(row["values_json"] or "{}")),
        missing=json.loads(str(row["missing_json"] or "[]")),
        status=str(row["status"]),
        outputs=json.loads(str(row["outputs_json"] or "{}")),
        plan_id=(str(row["plan_id"]) if row["plan_id"] else None),
        step_no=(int(row["step_no"]) if row["step_no"] is not None else None),
        created_at=str(row["created_at"]),
        expires_at=str(row["expires_at"]),
    )


def get_draft(user_id: str, draft_id: str) -> Draft:
    """Return the caller's draft in the active workspace.

    Raises:
        DraftError: Absent, another user's / workspace's (→ 404).
    """
    web_db.ensure_schema()
    with web_db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM web_assistant_drafts WHERE draft_id = ? AND user_id = ? "
            "AND workspace_id = ?",
            (str(draft_id), user_id, active_workspace()),
        ).fetchone()
    if row is None:
        raise DraftError("Draft not found.")
    return _row_to_draft(row)


def complete(user_id: str, draft_id: str, outputs: dict[str, Any]) -> Draft:
    """Mark the caller's draft ``submitted`` with what was created.

    Only ``name`` / ``job_id`` / ``report_id`` are kept (short strings).

    Raises:
        DraftError: See :func:`get_draft`.
    """
    draft = get_draft(user_id, draft_id)
    clean = {
        k: str(v)[:256]
        for k, v in (outputs or {}).items()
        if k in ("name", "job_id", "report_id") and v not in (None, "")
    }
    merged = {**draft.outputs, **clean}
    with web_db.connect() as conn:
        conn.execute(
            "UPDATE web_assistant_drafts SET status = 'submitted', outputs_json = ?, "
            "updated_at = ? WHERE draft_id = ? AND user_id = ? AND workspace_id = ?",
            (json.dumps(merged), _now().isoformat(), draft.draft_id, user_id, active_workspace()),
        )
    return get_draft(user_id, draft_id)


def complete_from_form(request: Any, form: Any, outputs: dict[str, Any]) -> None:
    """Record a successful page submit made from an assistant draft.

    Called by the page's own POST handler *after* it saved / submitted;
    a missing, foreign or malformed draft id is ignored (the submit
    already succeeded on its own merits).
    """
    try:
        draft_id = str((form or {}).get(FORM_FIELD) or "").strip()
    except AttributeError:
        return
    if not draft_id or len(draft_id) > 64 or not draft_id.isalnum():
        return
    try:
        from ovid2.web.auth import deps

        ctx = deps.current_user(request)
        if ctx is None:
            return
        complete(ctx.user_id, draft_id, outputs)
    except Exception:  # bookkeeping only; the submit succeeded
        return


def page_prefill(request: Any) -> dict[str, Any] | None:
    """Return the draft to render on this page (Jinja global), or ``None``.

    Reads ``?assistant_draft=<id>``; only the caller's own, open,
    unexpired draft in the active workspace renders.
    """
    try:
        draft_id = str(request.query_params.get(FORM_FIELD) or "").strip()
    except AttributeError:
        return None
    if not draft_id or len(draft_id) > 64 or not draft_id.isalnum():
        return None
    try:
        from ovid2.web.auth import deps

        ctx = deps.current_user(request)
        if ctx is None:
            return None
        draft = get_draft(ctx.user_id, draft_id)
    except Exception:  # a bad id renders the page without a draft
        return None
    op = draft.op
    if op is None or op.handler != "page":
        return None
    if draft.status != "open" or draft.expires_at < _now().isoformat():
        return None
    missing_fields: list[str] = []
    for name in draft.missing:
        slot = op.slot(name)
        if slot is not None and slot.field:
            missing_fields.append(slot.field)
    action = op.form_action
    if "{" in action:
        built = page_url(
            Operation(
                id=op.id,
                label=op.label,
                summary=op.summary,
                handler="page",
                capability=op.capability,
                slots=op.slots,
                page=op.form_action,
            ),
            {k: v for k, v in draft.values.items() if (s := op.slot(k)) and s.path},
        )
        action = (built or "").split("?")[0]
    return {
        "draft_id": draft.draft_id,
        "operation": op.id,
        "label": op.label,
        "form_action": action,
        "values": form_values(op, draft.values),
        "missing_fields": missing_fields,
        "missing_labels": _labels(op, draft.missing),
        "plan_id": draft.plan_id,
        "step_no": draft.step_no,
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by the ovid2 web services.")
