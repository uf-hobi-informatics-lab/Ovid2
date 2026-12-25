"""HTML pages for workflows (adr-workflows.md).

- ``GET /workflows`` — the index (cards with a mini DAG, run / duplicate /
  delete / enable actions).
- ``GET /workflows/new`` and ``GET /workflows/{name}`` — the canvas editor
  (``static/workflow_canvas.js``). Everything after first paint goes
  through the JSON API under ``/api/v1/workflows``.
- ``GET /workflows/{name}/runs/{run_id}`` — a live, read-only canvas of
  one run with per-step status and the rollback timeline.
- ``POST /workflows/{name}/delete`` / ``…/duplicate`` / ``…/run`` /
  ``…/enable`` / ``…/disable`` — form fallbacks for the index actions.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ovid2.web.auth.csrf import require_csrf
from ovid2.web.auth.deps import require_capability
from ovid2.web.auth.roles import Capability
from ovid2.web.models import WorkflowSummary
from ovid2.web.routes._say import go_to, not_here
from ovid2.web.services import (
    addresses_svc,
    assistant_drafts_svc,
    pipelines_svc,
    workflow_runner_svc,
    workflows_svc,
)
from ovid2.web.templating import starts, templates

router = APIRouter()

#: Trigger choices offered on the canvas (U2: a select, never free text).
TRIGGER_TYPES: tuple[str, ...] = ("manual", "cron", "interval", "watch")


def _editor_catalog() -> dict[str, Any]:
    """Pipelines + addresses + kind flags the canvas needs (all names, no secrets)."""
    from ovid2.web.kinds import kind_choices
    from ovid2.web.services._table_expand import _driver_type_for_address

    pipelines = [
        {
            "name": p.name,
            "kind": p.kind,
            "engine": p.engine,
            "engine_type": p.engine_type,
            "description": p.description,
            "input_address": p.input_address,
            "output_address": p.output_address,
            "tables": p.tables,
            "trigger_type": p.trigger_type,
        }
        for p in pipelines_svc.list_pipelines()
    ]
    addresses = []
    for a in addresses_svc.list_addresses():
        driver = _driver_type_for_address(a.name) or a.src_name
        rollback: bool | None
        try:
            from ovid2.drivers.registry import load_class

            rollback = bool(load_class(driver).supports_workflow_rollback()) if driver else None
        except (KeyError, ImportError):
            rollback = None
        addresses.append(
            {"name": a.name, "type": driver, "connection": a.connection, "rollback": rollback}
        )
    from ovid2.config.workflow_conditions import catalogue as condition_catalogue

    return {
        "pipelines": pipelines,
        "addresses": addresses,
        "kinds": kind_choices(),
        "triggers": list(TRIGGER_TYPES),
        "conditions": condition_catalogue(),
    }


def _can(request: Request, cap: str) -> bool:
    from ovid2.web.templating import has_cap

    return bool(has_cap(request, cap))


@router.get(
    "/workflows",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PIPELINE_DATA))],
)
def workflows_page(
    request: Request, flash: str | None = None, error: str | None = None
) -> HTMLResponse:
    """The workflows index."""
    workflows = workflows_svc.list_workflows()
    return templates.TemplateResponse(
        request,
        "workflows.html",
        {
            "workflows": workflows,
            "step_order": {w.name: _step_order(w) for w in workflows},
            "recent_runs": workflow_runner_svc.list_runs(limit=8).runs,
            "flash": flash,
            "error": error,
            "can_write": _can(request, "manage_config"),
            "can_run": _can(request, "submit_jobs"),
        },
    )


def _step_order(workflow: WorkflowSummary) -> list[list[str]]:
    """Return a workflow's steps in the order they start.

    Args:
        workflow: A row of the workflows index.

    Returns:
        One list per turn: a step comes one turn after the last step it
        waits for, and steps in the same turn may run side by side.
    """
    waits_for: dict[str, set[str]] = {s.id: set() for s in workflow.steps}
    for edge in workflow.edges:
        if edge.source in waits_for and edge.target in waits_for:
            waits_for[edge.target].add(edge.source)
    names = {s.id: s.label or s.pipeline for s in workflow.steps}
    turns: list[list[str]] = []
    done: set[str] = set()
    while len(done) < len(names):
        # A saved workflow has no circle; if one slips in, stop there.
        ready = [i for i in names if i not in done and waits_for[i] <= done] or [
            i for i in names if i not in done
        ]
        turns.append([names[i] for i in ready])
        done.update(ready)
    return turns


def _editor(request: Request, name: str | None, *, draft: bool = False) -> HTMLResponse:
    detail = workflows_svc.get_workflow(name) if name else None
    if name and detail is None:
        raise not_here("workflow", name)
    response = templates.TemplateResponse(
        request,
        "workflow_editor.html",
        {
            "name": name or "",
            "workflow": detail.model_dump(by_alias=True) if detail else None,
            "catalog": _editor_catalog(),
            "draft": draft,
            "triggers": TRIGGER_TYPES,
            "starts_text": starts(detail.trigger) if detail else "",
            "can_write": _can(request, "manage_config"),
            "can_run": _can(request, "submit_jobs"),
            "runs": [
                r.model_dump() for r in workflow_runner_svc.list_runs(workflow=name, limit=10).runs
            ]
            if name
            else [],
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get(
    "/workflows/new",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PIPELINE_DATA))],
)
def workflow_new_page(request: Request) -> HTMLResponse:
    """A blank canvas."""
    return _editor(request, None)


@router.get(
    "/workflows/{name}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_PIPELINE_DATA))],
)
def workflow_edit_page(request: Request, name: str, draft: int = 0) -> HTMLResponse:
    """The canvas editor for one workflow."""
    return _editor(request, name, draft=bool(draft))


@router.get(
    "/workflows/{name}/runs/{run_id}",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.VIEW_RUNS))],
)
def workflow_run_page(request: Request, name: str, run_id: str) -> HTMLResponse:
    """A live, read-only canvas of one run."""
    run = workflow_runner_svc.get_run(run_id)
    if run is None or run.workflow != name:
        raise not_here("workflow run", run_id)
    trigger = run.definition.trigger if run.definition else None
    by_itself = trigger is not None and run.trigger == trigger.type and run.trigger != "manual"
    response = templates.TemplateResponse(
        request,
        "workflow_run.html",
        {
            "name": name,
            "run": run.model_dump(by_alias=True),
            "started_because": starts(trigger) if by_itself else "Someone started it",
            "server_now_ms": int(time.time() * 1000),
            "catalog": _editor_catalog(),
            "can_run": _can(request, "submit_jobs"),
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post(
    "/workflows/{name}/delete",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
def workflow_delete_post(name: str) -> RedirectResponse:
    """Delete a workflow (a human action from the index)."""
    try:
        workflows_svc.delete_workflow(name, actor="web")
    except workflows_svc.WorkflowError as exc:
        return go_to("/workflows", error=exc)
    return go_to("/workflows", flash=f"Deleted {name}.")


@router.post(
    "/workflows/{name}/duplicate",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.MANAGE_CONFIG))],
)
def workflow_duplicate_post(name: str, new_name: str = Form("")) -> RedirectResponse:
    """Duplicate a workflow and open the copy on the canvas."""
    try:
        result = workflows_svc.duplicate_workflow(name, new_name or None, actor="web")
    except workflows_svc.WorkflowError as exc:
        return go_to("/workflows", error=exc)
    return RedirectResponse(url=f"/workflows/{result.name}", status_code=303)


@router.post(
    "/workflows/{name}/run",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.SUBMIT_JOBS))],
)
async def workflow_run_post(request: Request, name: str) -> RedirectResponse:
    """Start a run and open its live view."""
    detail = workflows_svc.get_workflow(name)
    if detail is None:
        return go_to("/workflows", error=f"There is no workflow called '{name}'.")
    try:
        run_id = workflow_runner_svc.start_run(detail, trigger="manual", actor="web")
    except workflow_runner_svc.WorkflowRunError as exc:
        return go_to("/workflows", error=exc)
    form = {k: str(v) for k, v in (await request.form()).items()}
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return RedirectResponse(url=f"/workflows/{name}/runs/{run_id}", status_code=303)


@router.post(
    "/workflows/{name}/toggle",
    response_class=HTMLResponse,
    include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_capability(Capability.SUBMIT_JOBS))],
)
def workflow_toggle_post(name: str, enabled: str = Form("0")) -> RedirectResponse:
    """Enable / disable a workflow's trigger."""
    on = enabled in ("1", "true", "on")
    try:
        workflows_svc.set_enabled(name, on, actor="web")
    except workflows_svc.WorkflowError as exc:
        return go_to("/workflows", error=exc)
    return go_to("/workflows", flash=f"{'Enabled' if on else 'Disabled'} {name}.")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("Routes module; mounted by ovid2.web.app.")
