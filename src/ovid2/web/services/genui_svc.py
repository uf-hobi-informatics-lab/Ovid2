"""Check and render generative-UI components for voice mode in Agent Ovid.

In voice mode Agent Ovid may only *pick* one existing component from
the closed catalogue (:mod:`ovid2.genui`) and fill its props, which are
references (an address, a workflow, a run id, a fixer…). This service is
the gate between what the model said and what the browser shows:

1. **Shape**: props are checked against the component's JSON schema.
2. **Role**: the user's *own* role must hold the component's capability.
3. **Live names**: every reference must name something that exists now
   (addresses, workflows, pipeline configs / packages, fixers).
4. **Facts**: the service reads the status, tables, failed checks and the
   fixer chain itself; nothing the model wrote is shown as a fact.
5. **Render**: only the existing partials ``templates/genui/_<id>.html``,
   which call the shared card / form markup.

A component that fails any step raises :class:`~ovid2.genui.GenuiError`; the
chat relay turns it into a refusal notice and nothing is drawn.

Buttons in a rendered component (Run, Apply) carry a server-built
``method`` / ``path`` / ``body`` for an *existing* ``/api/v1`` route; the
browser runs it only when the human clicks. There is no second write path.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import yaml

from ovid2.genui import Component, GenuiError, validate_props
from ovid2.web.auth.roles import Capability, Role, has_capability

logger = logging.getLogger(__name__)

__all__ = ["GenuiError", "check", "render", "render_event", "stage_ids"]

#: Workflow-run / job statuses that will not change any more.
_TERMINAL = frozenset(
    {
        "succeeded",
        "completed",
        "failed",
        "error",
        "cancelled",
        "rolled_back",
        "rollback_failed",
    }
)
_OK = frozenset({"succeeded", "completed", "done"})
_BAD = frozenset({"failed", "error", "rolled_back", "rollback_failed"})


def _tone(status: str) -> str:
    if status in _OK:
        return "ok"
    if status in _BAD:
        return "err"
    if status in ("cancelled", "skipped"):
        return "off"
    return "warn" if status in ("queued", "waiting") else ""


# ---------------------------------------------------------------------------
# Live names
# ---------------------------------------------------------------------------


def _names(source: str) -> set[str] | None:
    """Current names for one ``choices`` source (``None`` = cannot list)."""
    if source == "fixers":
        from ovid2.config.fixers_catalogue import FIXER_CATALOGUE

        return set(FIXER_CATALOGUE)
    from ovid2.web.services import assistant_drafts_svc

    listed = assistant_drafts_svc.live_choices({source})
    return listed.get(source)


def _check_references(comp: Component, props: dict[str, Any]) -> None:
    for prop, source in comp.choices.items():
        value = props.get(prop)
        if value is None:
            continue
        names = _names(source)
        if names is None:
            raise GenuiError("unknown_reference", f"cannot list {source} right now")
        if str(value) not in names:
            raise GenuiError("unknown_reference", f"{comp.id}: no {prop} called '{value}'")


# ---------------------------------------------------------------------------
# Facts, per component
# ---------------------------------------------------------------------------


def _dataset_card(props: dict[str, Any]) -> dict[str, Any]:
    from ovid2.web.services import addresses_svc, storage_browse_svc

    detail = addresses_svc.get_address(str(props["address"]))
    if detail is None:
        raise GenuiError("not_found", f"there is no location called '{props['address']}'")
    tables: list[dict[str, Any]] = []
    note = ""
    if detail.connection:
        prefix = str((detail.location or {}).get("path") or "")
        try:
            listing = storage_browse_svc.browse_storage(detail.connection, prefix or None)
        except Exception:  # a listing failure must not break the page
            logger.warning("genui: could not list %s", detail.name, exc_info=True)
            listing = None
        if listing is not None and listing.supported:
            for entry in listing.entries[:40]:
                tables.append(
                    {
                        "name": entry.name.rsplit(".", 1)[0]
                        if entry.kind == "file"
                        else entry.name,
                        "kind": entry.kind,
                        "size_bytes": entry.size_bytes,
                        "row_count": entry.row_count,
                    }
                )
        elif listing is not None:
            note = listing.message or "This storage cannot be listed."
    return {
        "address": detail.name,
        "connection": detail.connection or detail.src_name,
        "path": str((detail.location or {}).get("path") or detail.path or ""),
        "tables": tables,
        "note": note,
    }


def _run_form(props: dict[str, Any]) -> dict[str, Any]:
    from ovid2.web.services import pipelines_svc, workflows_svc

    body: dict[str, Any] = {}
    if props.get("input_address"):
        body["input_address"] = str(props["input_address"])
    if props.get("workflow"):
        wf = workflows_svc.get_workflow(str(props["workflow"]))
        if wf is None:
            raise GenuiError("not_found", f"there is no workflow called '{props['workflow']}'")
        steps = [s.label or s.pipeline for s in wf.steps]
        return {
            "kind": "workflow",
            "name": wf.name,
            "steps": steps,
            "input_address": body.get("input_address", ""),
            "action": {
                "method": "POST",
                "path": f"/api/v1/workflows/{wf.name}/run",
                "body": body,
                "then": "workflow_run",
            },
        }
    name = str(props["pipeline_config"])
    cfg = pipelines_svc.get_pipeline(name)
    if cfg is None:
        raise GenuiError("not_found", f"there is no pipeline called '{name}'")
    return {
        "kind": "pipeline_config",
        "name": name,
        "steps": [name],
        "input_address": body.get("input_address", ""),
        "action": {
            "method": "POST",
            "path": f"/api/v1/pipelines/{name}/run",
            "body": body,
            "then": "job",
        },
    }


def _health_summary(instance_id: str | None) -> dict[str, Any] | None:
    from ovid2.web.services import health_report_svc

    if not instance_id or not health_report_svc.report_available(instance_id):
        return None
    ctx = health_report_svc.repair_context(instance_id, include_row_values=False)
    if ctx is None:
        return None
    return {"instance_id": instance_id, "failures": int(ctx["summary"]["failures"])}


def _run_card(props: dict[str, Any]) -> dict[str, Any]:
    from ovid2.web.services import jobs_svc, workflow_runner_svc

    if props.get("workflow_run_id"):
        run = workflow_runner_svc.get_run(str(props["workflow_run_id"]))
        if run is None:
            raise GenuiError("not_found", f"there is no workflow run '{props['workflow_run_id']}'")
        steps = []
        health: list[dict[str, Any]] = []
        for step in run.steps:
            h = _health_summary(step.instance_id)
            if h is not None:
                health.append(h)
            steps.append(
                {
                    "label": step.pipeline,
                    "status": step.status,
                    "href": f"/runs/{step.instance_id}" if step.instance_id else "",
                    "failures": h["failures"] if h else None,
                }
            )
        status, tone = _health_outcome(run.status, health)
        return {
            "title": run.workflow,
            "status": status,
            "tone": tone,
            "href": f"/workflows/{run.workflow}",
            "steps": steps,
            "health": health,
            "live": run.status not in _TERMINAL,
            "ids": {
                "workflow_runs": [run.run_id],
                "jobs": [s.job_id for s in run.steps if s.job_id],
                "health_instances": [h["instance_id"] for h in health],
            },
            "props": {"workflow_run_id": run.run_id},
        }
    job = jobs_svc.get_job(str(props["job_id"]))
    if job is None:
        raise GenuiError("not_found", f"there is no job '{props['job_id']}'")
    h = _health_summary(job.instance_id)
    status, tone = _health_outcome(job.status, [h] if h else [])
    return {
        "title": job.pipeline,
        "status": status,
        "tone": tone,
        "href": f"/runs/{job.instance_id or job.batch_id}",
        "steps": [
            {
                "label": job.pipeline,
                "status": job.status,
                "href": f"/runs/{job.instance_id}" if job.instance_id else "",
                "failures": h["failures"] if h else None,
            }
        ],
        "health": [h] if h else [],
        "live": job.status not in _TERMINAL,
        "ids": {
            "workflow_runs": [],
            "jobs": [job.job_id],
            "health_instances": [h["instance_id"]] if h else [],
        },
        "props": {"job_id": job.job_id},
    }


def _health_outcome(status: str, health: list[dict[str, Any]]) -> tuple[str, str]:
    """Status text and tone of a settled run, counting failed health checks.

    A failing warning-severity check does not fail its job, so a run can end
    ``succeeded`` with failed checks; the card must still read as a problem.
    """
    failed = sum(int(h["failures"]) for h in health)
    if status in _TERMINAL and failed:
        return f"{failed} failed check{'s' if failed != 1 else ''}", "err"
    return status, _tone(status)


_SEVERITY_RANK = {"blocker": 0, "warning": 1, "info": 2}


def _repair(instance_id: str) -> dict[str, Any]:
    from ovid2.web.services import health_report_svc

    ctx = health_report_svc.repair_context(instance_id, include_row_values=False)
    if ctx is None:
        raise GenuiError("not_found", f"no health report for run '{instance_id}'")
    return ctx


def _check_table(props: dict[str, Any]) -> dict[str, Any]:
    ctx = _repair(str(props["instance_id"]))
    floor = _SEVERITY_RANK.get(str(props.get("severity_min") or "info"), 2)
    rows = []
    for f in ctx["failures"]:
        if _SEVERITY_RANK.get(str(f["severity"]), 9) > floor:
            continue
        metrics = f["metrics"] or [{}]
        for m in metrics[:5]:
            rows.append(
                {
                    "check": f["name"] or f["check_id"],
                    "check_id": f["check_id"],
                    "severity": f["severity"],
                    "table": m.get("source_table") or "",
                    "metric": m.get("metric") or "",
                    "columns": ", ".join(f"{c} ({n})" for c, n in (m.get("columns") or {}).items()),
                    "value": m.get("value_num"),
                    "threshold": m.get("threshold_num"),
                    "fix": ", ".join(f["remediation"]["fixers"] or f["remediation"]["transforms"]),
                    "hint": f["remediation"]["hint"],
                }
            )
    return {
        "instance_id": ctx["instance_id"],
        "pipeline": ctx.get("pipeline") or "",
        "failures": ctx["summary"]["failures"],
        "rows": rows,
        "href": f"/runs/{ctx['instance_id']}/report",
        "ids": {"workflow_runs": [], "jobs": [], "health_instances": [ctx["instance_id"]]},
    }


#: Fixers whose second argument follows from the table, by CDM convention:
#: ``future_date_to_null`` compares against the harvest refresh date of the
#: table's domain (``REFRESH_<TABLE>_DATE``, a column of ``harvest``).
_DERIVED_ARGS: dict[str, tuple[str, str, str]] = {
    "future_date_to_null": ("src2", "harvest", "REFRESH_{TABLE}_DATE"),
}


def _single_column_fixer(fixer: str) -> bool:
    """``True`` when ``fixer`` takes one target column in ``src1`` and no tables.

    A second argument is allowed only when it is derived (``_DERIVED_ARGS``).
    """
    from ovid2.config.fixers_catalogue import FIXER_COLUMN_ROLES

    roles = FIXER_COLUMN_ROLES.get(fixer)
    if not isinstance(roles, dict) or roles.get("scope") != "field" or roles.get("tables"):
        return False
    refs = [r for key in ("inplace", "reads") for r in roles.get(key) or []]
    return "src1" in refs and not any(r.startswith("src") and r != "src1" for r in refs)


def _derived_args(fixer: str, table: str, cdm: str) -> dict[str, str]:
    """The derived arguments of ``fixer`` for ``table`` (checked against the CDM)."""
    rule = _DERIVED_ARGS.get(fixer)
    if rule is None:
        return {}
    key, ref_table, pattern = rule
    value = pattern.replace("{TABLE}", table.upper())
    if cdm:
        from ovid2.cdm.registry import get_cdm

        try:
            columns = {c.upper() for c in get_cdm(cdm).load_table_columns(ref_table)}
        except (ValueError, KeyError, FileNotFoundError):
            columns = set()
        if columns and value not in columns:
            raise GenuiError(
                "not_allowed", f"'{fixer}' needs {ref_table}.{value}, which this CDM does not have"
            )
    return {key: value}


def _fix_form(props: dict[str, Any]) -> dict[str, Any]:
    from ovid2.web.services import builder_svc

    instance_id = str(props["instance_id"])
    package, table = str(props["package"]), str(props["table"]).lower()
    fixer, column = str(props["fixer"]), str(props["column"]).upper()
    ctx = _repair(instance_id)
    evidence = [f for f in ctx["failures"] if fixer in f["remediation"]["fixers"]]
    if not evidence:
        raise GenuiError(
            "not_allowed", f"no failed check in run '{instance_id}' recommends '{fixer}'"
        )
    tables = {str(m.get("source_table") or "").lower() for f in evidence for m in f["metrics"]}
    if table not in tables:
        raise GenuiError(
            "not_allowed",
            f"'{fixer}' was recommended for {', '.join(sorted(t for t in tables if t)) or 'no table'}, "
            f"not '{table}'",
        )
    flagged = {
        str(c).upper()
        for f in evidence
        for m in f["metrics"]
        if str(m.get("source_table") or "").lower() == table
        for c in (m.get("columns") or {})
    }
    if flagged and column not in flagged:
        raise GenuiError(
            "not_allowed",
            f"the failed check flagged {', '.join(sorted(flagged))} in '{table}', not '{column}'",
        )
    if not _single_column_fixer(fixer):
        raise GenuiError("not_allowed", f"'{fixer}' needs more than one column; use the builder")
    cdm = str(ctx.get("cdm") or "")
    if cdm:
        from ovid2.cdm.registry import get_cdm

        try:
            columns = {c.upper() for c in get_cdm(cdm).load_table_columns(table)}
        except (ValueError, KeyError, FileNotFoundError):
            columns = set()
        if columns and column not in columns:
            raise GenuiError("unknown_reference", f"table '{table}' has no column '{column}'")
    try:
        current = builder_svc.get_fixers(package)
    except builder_svc.BuilderError as exc:
        raise GenuiError("not_found", str(exc)) from None
    doc = yaml.safe_load(current["raw_text"]) or {}
    if not isinstance(doc, dict):
        raise GenuiError("not_allowed", f"'{package}' fixer chains cannot be read")
    doc.setdefault("v", 1)
    chains = doc.setdefault("fixer_chains", {}) or {}
    doc["fixer_chains"] = chains
    before = [dict(e) for e in chains.get(table) or [] if isinstance(e, dict)]
    entry = {"fix": fixer, "src1": column, **_derived_args(fixer, table, cdm)}
    present = any(
        e.get("fix") == fixer and str(e.get("src1", "")).upper() == column for e in before
    )
    after = before if present else [*before, entry]
    chains[table] = after
    hint = next((f["remediation"]["hint"] for f in evidence if f["remediation"]["hint"]), "")
    return {
        "package": package,
        "table": table,
        "fixer": fixer,
        "column": column,
        "hint": hint,
        "before": [_entry_text(e) for e in before],
        "after": [_entry_text(e) for e in after],
        "added": _entry_text(entry),
        "present": present,
        "action": None
        if present
        else {
            "method": "PUT",
            "path": f"/api/v1/pipeline-packages/{package}/fixers",
            "body": {"raw_text": yaml.safe_dump(doc, sort_keys=False)},
            "then": "applied",
        },
    }


def _entry_text(entry: dict[str, Any]) -> str:
    args = [str(entry[k]) for k in ("src1", "src2") if entry.get(k)]
    return f"{entry.get('fix')}({', '.join(args)})" if args else str(entry.get("fix"))


_FACTS = {
    "dataset_card": _dataset_card,
    "run_form": _run_form,
    "run_card": _run_card,
    "check_table": _check_table,
    "fix_form": _fix_form,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def check(component: str, props: Any, role: Role) -> tuple[Component, dict[str, Any]]:
    """Run every check on one component call and return its facts.

    Returns:
        ``(component, facts)`` ready for :func:`render`.

    Raises:
        GenuiError: When the component must not be drawn.
    """
    comp, clean = validate_props(component, props)
    try:
        cap = Capability(comp.capability)
    except ValueError:
        raise GenuiError("not_allowed", f"{comp.id}: unknown capability") from None
    if not has_capability(role, cap):
        raise GenuiError("not_allowed", f"your role cannot use {comp.label.lower()}")
    _check_references(comp, clean)
    facts = _FACTS[comp.id](clean)
    return comp, facts


def render(comp: Component, facts: dict[str, Any]) -> str:
    """Render the component's existing partial with server-read ``facts``."""
    from ovid2.web.templating import templates

    template = templates.env.get_template(f"genui/_{comp.id}.html")
    return str(template.render(c=facts, component=comp.id, action_json=_action_json(facts)))


def _action_json(facts: dict[str, Any]) -> str:
    action = facts.get("action")
    return json.dumps(action, separators=(",", ":")) if action else ""


def stage_ids(facts: dict[str, Any]) -> dict[str, list[str]]:
    """Ids a component puts on the stage (fed back as voice context)."""
    ids = facts.get("ids") or {}
    return {
        k: [str(v) for v in ids.get(k) or []] for k in ("workflow_runs", "jobs", "health_instances")
    }


def render_event(event: dict[str, Any], role: Role) -> dict[str, Any]:
    """Turn an executor ``ui_component`` event into what the browser gets.

    Returns:
        The event plus ``html`` and ``stage`` on success, or a ``notice``
        event naming the reason when any check fails (nothing is drawn).
        Props never reach the audit row; only the component id does.
    """
    try:
        comp, facts = check(str(event.get("component") or ""), event.get("props"), role)
        html = render(comp, facts)
    except GenuiError as exc:
        logger.info("genui: rejected %s (%s)", event.get("component"), exc.code)
        return {"type": "notice", "message": f"Not shown: {exc.message}."}
    return {
        "type": "ui_component",
        "id": event.get("id"),
        "component": comp.id,
        "props": facts.get("props") or event.get("props") or {},
        "html": html,
        "stage": stage_ids(facts),
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by the ovid2 web services.")
