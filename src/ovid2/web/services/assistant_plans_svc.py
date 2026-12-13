"""Assistant plans: several operations in order, each opened once the last is verified.

A ``plan`` event (System 1 or the general model's ``propose_plan`` tool)
becomes a row in ``web_assistant_plans``. Every step is validated against
the operation catalogue and the chatting user's own role **up front** —
one step the user may not do refuses the whole plan, so nobody is left
with half a plan.

Lifecycle of a step::

    pending → drafted (draft opened) → submitted (page / draft confirmed)
            → running (job queued / running) → done
                                             ↘ failed (plan paused)
    any → skipped (the user skipped it)

:func:`advance` is called whenever the browser asks for the plan state
(the plan strip polls it on every page). It runs the current step's
catalogue ``verify`` rule — the named config exists, the job reached
``done``, the report was saved — and when it holds, records the step's
outputs, resolves the next step's ``{steps.N.outputs.<key>}`` references
and opens that step's draft. The browser then navigates there (auto
advance) — the human still confirms every step.

ADR: the adr-assistant-operation-router design note.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from ovid2.agent_tools.operations import get_operation, link_plan_steps, resolve_refs
from ovid2.web import db as web_db
from ovid2.web.auth.roles import Role
from ovid2.web.services import assistant_drafts_svc as drafts
from ovid2.workspaces import active_workspace

__all__ = [
    "MAX_STEPS",
    "PlanError",
    "advance",
    "cancel",
    "create_plan",
    "get",
    "list_active",
    "retry",
    "skip",
]

MAX_STEPS = 8

#: Step states, in lifecycle order.
STEP_STATES = ("pending", "drafted", "submitted", "running", "done", "failed", "skipped")


class PlanError(LookupError):
    """Raised when a plan does not exist for this user / workspace (→ 404)."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _load(user_id: str, plan_id: str) -> dict[str, Any]:
    web_db.ensure_schema()
    with web_db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM web_assistant_plans WHERE plan_id = ? AND user_id = ? "
            "AND workspace_id = ?",
            (str(plan_id), user_id, active_workspace()),
        ).fetchone()
    if row is None:
        raise PlanError("Plan not found.")
    return {
        "plan_id": str(row["plan_id"]),
        "title": str(row["title"]),
        "steps": json.loads(str(row["steps_json"] or "[]")),
        "current": int(row["current"]),
        "status": str(row["status"]),
        "session_id": row["session_id"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _save(user_id: str, plan: dict[str, Any]) -> None:
    with web_db.connect() as conn:
        conn.execute(
            "UPDATE web_assistant_plans SET steps_json = ?, current = ?, status = ?, "
            "updated_at = ? WHERE plan_id = ? AND user_id = ? AND workspace_id = ?",
            (
                json.dumps(plan["steps"]),
                int(plan["current"]),
                plan["status"],
                _now(),
                plan["plan_id"],
                user_id,
                active_workspace(),
            ),
        )


def _public(plan: dict[str, Any], opened: dict[str, Any] | None = None) -> dict[str, Any]:
    steps = [
        {
            "no": i + 1,
            "operation": s["operation"],
            "label": s["label"],
            "status": s["status"],
            "missing_labels": s.get("missing_labels") or [],
            "outputs": s.get("outputs") or {},
            "error": s.get("error"),
            "url": s.get("url"),
        }
        for i, s in enumerate(plan["steps"])
    ]
    out = {
        "plan_id": plan["plan_id"],
        "title": plan["title"],
        "status": plan["status"],
        "current": plan["current"] + 1 if plan["status"] in ("active", "paused") else None,
        "total": len(steps),
        "steps": steps,
        "open": opened,
    }
    return out


def _open_step(user_id: str, role: Role, plan: dict[str, Any]) -> dict[str, Any] | None:
    """Open the current step's draft; return what the browser should open."""
    idx = plan["current"]
    step = plan["steps"][idx]
    outputs = [s.get("outputs") or {} for s in plan["steps"]]
    values = _job_sources(resolve_refs(dict(step.get("slots") or {}), outputs))
    try:
        opened = drafts.open_draft(
            user_id=user_id,
            role=role,
            operation=step["operation"],
            slots=values,
            missing=step.get("missing") or [],
            session_id=plan.get("session_id"),
            plan_id=plan["plan_id"],
            step_no=idx + 1,
        )
    except drafts.DraftRefusedError as exc:
        step.update(status="failed", error=exc.message)
        plan["status"] = "paused"
        return None
    step.update(
        status="drafted",
        draft_id=opened["draft_id"],
        url=opened.get("url"),
        missing_labels=opened.get("missing_labels") or [],
        error=None,
    )
    return {
        "step": idx + 1,
        "draft_id": opened["draft_id"],
        "operation": opened["operation"],
        "label": opened["label"],
        "handler": opened["handler"],
        "url": opened.get("url"),
        "draft": opened.get("draft"),
        "missing_labels": opened.get("missing_labels") or [],
    }


def _job_sources(values: dict[str, Any]) -> dict[str, Any]:
    """Map a ``source_id`` that names a *job* onto that run's report source.

    "Run it, then make a report" references the run step's ``job_id``; the
    report needs the source ingested from that run (newest first).
    """
    ref = values.get("source_id")
    if not isinstance(ref, str) or not ref:
        return values
    from ovid2.web.services import jobs_svc, report_sources_svc

    try:
        job = jobs_svc.get_job(ref)
        if job is None or not job.instance_id:
            return values
        page = report_sources_svc.list_sources(instance_id=job.instance_id, limit=1)
    except Exception:  # an unreadable source leaves the slot to the human
        return values
    sources = page.get("sources") or []
    out = dict(values)
    if sources:
        out["source_id"] = str(sources[0].get("source_id") or sources[0].get("id"))
    else:
        out.pop("source_id", None)
    return out


def create_plan(
    *,
    user_id: str,
    role: Role,
    title: str,
    steps: Any,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Validate every step, persist the plan and open step 1.

    Raises:
        drafts.DraftRefusedError: When any step is unknown, general-only or
            beyond the user's role (the message names the step).
        ValueError: When ``steps`` is empty or longer than :data:`MAX_STEPS`.
    """
    raw = [s for s in (steps or []) if isinstance(s, dict)]
    if not raw or len(raw) > MAX_STEPS:
        raise ValueError(f"A plan has 1 to {MAX_STEPS} steps.")
    known = [
        (op, step.get("slots"))
        for step in raw
        if (op := get_operation(str(step.get("operation") or ""))) is not None
    ]
    linked = iter(link_plan_steps(known))
    stored: list[dict[str, Any]] = []
    for i, step in enumerate(raw, 1):
        slots = next(linked) if get_operation(str(step.get("operation") or "")) else {}
        try:
            op, values, missing = drafts.validate(
                str(step.get("operation") or ""), slots, step.get("missing"), role
            )
        except drafts.DraftRefusedError as exc:
            raise drafts.DraftRefusedError(exc.code, f"step {i}") from exc
        # Keep plan references for later resolution (validate() keeps them).
        stored.append(
            {
                "operation": op.id,
                "label": op.label,
                "slots": values,
                "missing": missing,
                "status": "pending",
                "draft_id": None,
                "outputs": {},
                "error": None,
            }
        )
    plan_id = uuid.uuid4().hex
    clean_title = " ".join(str(title or "").split())[:160] or " → ".join(s["label"] for s in stored)
    now = _now()
    web_db.ensure_schema()
    with web_db.connect() as conn:
        conn.execute(
            "INSERT INTO web_assistant_plans (plan_id, user_id, session_id, title, steps_json, "
            "current, status, created_at, updated_at, workspace_id) "
            "VALUES (?, ?, ?, ?, ?, 0, 'active', ?, ?, ?)",
            (
                plan_id,
                user_id,
                session_id,
                clean_title,
                json.dumps(stored),
                now,
                now,
                active_workspace(),
            ),
        )
    plan = _load(user_id, plan_id)
    opened = _open_step(user_id, role, plan)
    _save(user_id, plan)
    return _public(plan, opened)


def _verify(step: dict[str, Any], user_id: str, role: Role) -> tuple[str, str | None]:
    """Return ``(state, error)`` for the step's draft.

    States: ``waiting`` (draft not confirmed yet), ``submitted`` (confirmed,
    result not verified yet), ``running`` (job running), ``ok``, ``failed``.
    """
    op = get_operation(step["operation"])
    if op is None or not step.get("draft_id"):
        return "waiting", None
    try:
        draft = drafts.get_draft(user_id, step["draft_id"])
    except drafts.DraftError:
        return "failed", "The step's draft is gone."
    step["outputs"] = draft.outputs
    if draft.status != "submitted":
        return "waiting", None
    kind = op.verify_kind
    if kind == "submitted":
        return "ok", None
    if kind == "exists":
        name = str(draft.outputs.get("name") or "")
        return ("ok", None) if name and _exists(op.verify_store, name) else ("submitted", None)
    if kind == "job_status":
        from ovid2.web.services import jobs_svc

        job_id = str(draft.outputs.get("job_id") or "")
        job = jobs_svc.get_job(job_id) if job_id else None
        if job is None:
            return "submitted", None
        if job.status == jobs_svc.STATUS_DONE:
            return "ok", None
        if job.status in (jobs_svc.STATUS_FAILED, jobs_svc.STATUS_CANCELLED):
            return "failed", f"Job {job_id[:8]} {job.status}" + (
                f": {job.error}" if job.error else ""
            )
        if job.status == jobs_svc.STATUS_DRAFT:
            return "submitted", None
        return "running", None
    if kind == "report_saved":
        from ovid2.web.services import reports_svc

        report_id = str(draft.outputs.get("report_id") or "")
        if not report_id:
            return "submitted", None
        try:
            report = reports_svc.get_report(
                report_id, reports_svc.Principal.of(user_id, role.value)
            )
        except Exception:  # an unreadable report is not verified yet
            return "submitted", None
        return ("ok", None) if report.get("status") == "saved" else ("submitted", None)
    return "submitted", None


def _exists(store: str, name: str) -> bool:
    from ovid2.web.services import (
        addresses_svc,
        connections_svc,
        engines_svc,
        llms_svc,
        pipelines_svc,
        workflows_svc,
    )

    getters = {
        "connections": connections_svc.get_connection,
        "addresses": addresses_svc.get_address,
        "engines": engines_svc.get_engine,
        "pipelines": pipelines_svc.get_pipeline,
        "llms": llms_svc.get_llm,
        "workflows": workflows_svc.get_workflow,
    }
    getter = getters.get(store)
    try:
        return bool(getter and getter(name) is not None)
    except Exception:  # a store read failure means "not verified yet"
        return False


def advance(user_id: str, role: Role, plan_id: str) -> dict[str, Any]:
    """Verify the current step and, when it holds, open the next one.

    Returns the public plan state; ``open`` is set when a new step was
    just opened (the browser navigates there).

    Raises:
        PlanError: See :func:`_load`.
    """
    plan = _load(user_id, plan_id)
    if plan["status"] != "active":
        return _public(plan)
    opened: dict[str, Any] | None = None
    step = plan["steps"][plan["current"]]
    state, error = _verify(step, user_id, role)
    if state == "failed":
        step.update(status="failed", error=error)
        plan["status"] = "paused"
    elif state in ("running", "submitted"):
        step["status"] = state
    elif state == "ok":
        step["status"] = "done"
        opened = _next(user_id, role, plan)
    _save(user_id, plan)
    return _public(plan, opened)


def _next(user_id: str, role: Role, plan: dict[str, Any]) -> dict[str, Any] | None:
    plan["current"] += 1
    if plan["current"] >= len(plan["steps"]):
        plan["current"] = len(plan["steps"]) - 1
        plan["status"] = "done"
        return None
    return _open_step(user_id, role, plan)


def skip(user_id: str, role: Role, plan_id: str) -> dict[str, Any]:
    """Skip the current step and open the next one.

    Raises:
        PlanError: See :func:`_load`.
    """
    plan = _load(user_id, plan_id)
    if plan["status"] not in ("active", "paused"):
        return _public(plan)
    plan["steps"][plan["current"]]["status"] = "skipped"
    plan["status"] = "active"
    opened = _next(user_id, role, plan)
    _save(user_id, plan)
    return _public(plan, opened)


def retry(user_id: str, role: Role, plan_id: str) -> dict[str, Any]:
    """Re-open the current (failed) step as a fresh draft.

    Raises:
        PlanError: See :func:`_load`.
    """
    plan = _load(user_id, plan_id)
    if plan["status"] not in ("active", "paused"):
        return _public(plan)
    plan["status"] = "active"
    opened = _open_step(user_id, role, plan)
    _save(user_id, plan)
    return _public(plan, opened)


def cancel(user_id: str, plan_id: str) -> dict[str, Any]:
    """Cancel the plan (nothing already created is undone).

    Raises:
        PlanError: See :func:`_load`.
    """
    plan = _load(user_id, plan_id)
    if plan["status"] in ("active", "paused"):
        plan["status"] = "cancelled"
        _save(user_id, plan)
    return _public(plan)


def get(user_id: str, plan_id: str) -> dict[str, Any]:
    """Return the plan state without verifying.

    Raises:
        PlanError: See :func:`_load`.
    """
    return _public(_load(user_id, plan_id))


def list_active(user_id: str) -> list[dict[str, Any]]:
    """Return the caller's active / paused plans in the active workspace, newest first."""
    web_db.ensure_schema()
    with web_db.connect() as conn:
        rows = conn.execute(
            "SELECT plan_id FROM web_assistant_plans WHERE user_id = ? AND workspace_id = ? "
            "AND status IN ('active', 'paused') ORDER BY updated_at DESC LIMIT 5",
            (user_id, active_workspace()),
        ).fetchall()
    return [_public(_load(user_id, str(r["plan_id"]))) for r in rows]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by the ovid2 web services.")
