"""Rename a saved config and every reference to it, in one save.

An edit page shows the item's *Name*; saving it under a new name calls
:func:`rename` before the page's own update. Kinds and what names them:

================  ===========================================================
kind              references rewritten
================  ===========================================================
``pipeline``      workflow steps (``steps[].pipeline``); the pipeline's
                  runtime state row (``web_pipelines_state``) moves with it
``address``       pipeline configs (``input_address`` / ``output_address``),
                  workflow step overrides
``connection``    addresses whose ``connection`` it is
``engine``        pipeline configs (``engine``), ``settings.defaults.engine``
``llm``           ``settings.llm.general`` / ``settings.llm.system1``
================  ===========================================================

Rules:

* The new name is checked with the kind's own name rule and must be free in
  the active workspace.
* Only a config in the workspace's writable directory can be renamed (a
  system-wide file under ``/etc`` is the operator's).
* A pipeline or address a queued / running job uses is refused.
* A secret is never read, moved or renamed: a connection / engine / LLM
  with a secret already names it in its stored ``secret_ref``, which the
  move keeps.
* Job and run history keep the old name (it is history).
* Pipelines, workflows and settings are rewritten through their own
  validated writers; an address's ``connection`` field and the moved file
  itself are rewritten in place (atomic, mode 0o644). Any failure undoes
  every step already taken, so a rename is all or nothing.
* One ``web_audit`` row ``<kind>.renamed`` records ``{from, to}``.
"""

from __future__ import annotations

import functools
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ovid2.web import db as web_db
from ovid2.workspaces import active_workspace

__all__ = ["RENAMABLE_KINDS", "RenameError", "rename"]

logger = logging.getLogger(__name__)

#: Kinds an edit page may rename.
RENAMABLE_KINDS: tuple[str, ...] = ("pipeline", "address", "connection", "engine", "llm")

_ACTIVE_JOB_STATUSES = ("queued", "running")


class RenameError(ValueError):
    """A rename was refused (bad / taken name, busy item, system file)."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise RenameError(f"{path.name} is not a JSON object.")
    return data


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    """Atomically write ``doc`` to ``path`` (mode 0o644)."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _jobs_using(column: str, value: str) -> int:
    """Count queued / running jobs of this workspace whose ``column`` is ``value``."""
    if column not in ("input_address", "output_address"):
        raise ValueError(column)
    web_db.ensure_schema()
    sql = (
        "SELECT COUNT(*) FROM web_jobs WHERE workspace_id = ? AND status IN (?, ?) AND "
        + column
        + " = ?"
    )
    with web_db.connect() as conn:
        row = conn.execute(sql, (active_workspace(), *_ACTIVE_JOB_STATUSES, value)).fetchone()
    return int(row[0]) if row else 0


def _job_active(job_id: str | None) -> bool:
    if not job_id:
        return False
    web_db.ensure_schema()
    with web_db.connect() as conn:
        row = conn.execute(
            "SELECT status FROM web_jobs WHERE workspace_id = ? AND job_id = ?",
            (active_workspace(), job_id),
        ).fetchone()
    return bool(row) and str(row[0]) in _ACTIVE_JOB_STATUSES


class _Undo:
    """Steps already taken, undone in reverse order on failure."""

    def __init__(self) -> None:
        self._steps: list[Callable[[], None]] = []

    def push(self, step: Callable[[], None]) -> None:
        self._steps.append(step)

    def run(self) -> None:
        for step in reversed(self._steps):
            try:
                step()
            except Exception:  # best-effort rollback; logged, never raised
                logger.exception("rename rollback step failed")


def _move_file(old_path: Path, new_path: Path, doc: dict[str, Any], undo: _Undo) -> None:
    """Write ``doc`` at ``new_path`` and remove ``old_path`` (undoable)."""
    original = old_path.read_bytes()
    _write_json(new_path, doc)
    undo.push(lambda: new_path.unlink(missing_ok=True))
    old_path.unlink()

    def _restore() -> None:
        old_path.write_bytes(original)
        os.chmod(old_path, 0o644)

    undo.push(_restore)


# ---------------------------------------------------------------------------
# Per-kind renames
# ---------------------------------------------------------------------------


def _rename_workflow_refs(
    match: Callable[[dict[str, Any]], bool],
    change: Callable[[dict[str, Any]], None],
    actor: str,
    undo: _Undo,
) -> list[str]:
    """Rewrite workflow steps for which ``match(step)``; returns the workflow names."""
    from ovid2.web.services import workflows_svc as wf

    changed: list[str] = []
    for summary in wf.list_workflows():
        path = wf._locate(summary.name)
        if path is None:
            continue
        doc = _read_json(path)
        steps = doc.get("steps") or []
        hit = False
        for step in steps:
            if isinstance(step, dict) and match(step):
                change(step)
                hit = True
        if not hit:
            continue
        before = _read_json(path)
        wf.write_workflow(summary.name, wf._payload_from_doc(doc), actor=actor)
        undo.push(functools.partial(_write_json, path, before))
        changed.append(summary.name)
    return changed


def _rename_pipeline_field_refs(
    field: str, old: str, new: str, actor: str, undo: _Undo
) -> list[str]:
    """Point every pipeline config whose ``field`` is ``old`` at ``new``."""
    from ovid2.web.services import pipelines_svc as ps

    changed: list[str] = []
    for summary in ps.list_pipelines():
        detail = ps.get_pipeline(summary.name)
        if detail is None or getattr(detail, field, None) != old:
            continue
        path = Path(detail.path)
        before = _read_json(path)
        ps.write_pipeline(summary.name, ps._detail_to_write(detail, **{field: new}), actor=actor)
        undo.push(functools.partial(_write_json, path, before))
        changed.append(summary.name)
    return changed


def _save_settings(update: Callable[[Any], Any], actor: str, undo: _Undo) -> None:
    from ovid2.web.services import settings_svc

    before = settings_svc.get_settings()
    settings_svc.save_settings(update(before), actor=actor)

    def _back() -> None:
        settings_svc.save_settings(before, actor=actor)

    undo.push(_back)


def _rename_pipeline(old: str, new: str, actor: str, undo: _Undo) -> dict[str, Any]:
    from ovid2.web.services import pipelines_svc as ps

    try:
        ps._validate_name(new)
    except ps.PipelineError as exc:
        raise RenameError(str(exc)) from exc
    path = ps._locate(old)
    if path is None:
        raise RenameError(f"There is no pipeline called '{old}'.")
    if ps._locate(new) is not None:
        raise RenameError(f"A pipeline called '{new}' already exists.")
    target = ps._writable_path(old)
    if path.resolve() != target.resolve():
        raise RenameError(
            f"Pipeline '{old}' belongs to the whole server, so it cannot be renamed here."
        )
    state = ps._read_state(old)
    if state and _job_active(state.get("last_job_id")):
        raise RenameError(
            f"Pipeline '{old}' is running or queued. Rename it when that run has ended."
        )
    _move_file(path, ps._writable_path(new), _read_json(path), undo)
    if state is not None:
        ps._ensure_state_schema()
        with web_db.connect() as conn:
            conn.execute(
                "UPDATE web_pipelines_state SET name = ? WHERE name = ?",
                (web_db.state_key(new), web_db.state_key(old)),
            )

        def _state_back() -> None:
            with web_db.connect() as conn:
                conn.execute(
                    "UPDATE web_pipelines_state SET name = ? WHERE name = ?",
                    (web_db.state_key(old), web_db.state_key(new)),
                )

        undo.push(_state_back)
    workflows = _rename_workflow_refs(
        lambda s: s.get("pipeline") == old, lambda s: s.__setitem__("pipeline", new), actor, undo
    )
    return {"workflows": workflows}


def _rename_address(old: str, new: str, actor: str, undo: _Undo) -> dict[str, Any]:
    from ovid2.web.services import addresses_svc as ad

    try:
        ad._validate_name(new)
    except ad.AddressError as exc:
        raise RenameError(str(exc)) from exc
    path = ad._locate(old)
    if path is None:
        raise RenameError(f"There is no location called '{old}'.")
    if ad._locate(new) is not None:
        raise RenameError(f"A location called '{new}' already exists.")
    if path.resolve() != ad._writable_path(old).resolve():
        raise RenameError(
            f"Location '{old}' belongs to the whole server, so it cannot be renamed here."
        )
    if _jobs_using("input_address", old) or _jobs_using("output_address", old):
        raise RenameError(
            f"Location '{old}' is used by a run that is queued or running. Rename it when that run has ended."
        )
    _move_file(path, ad._writable_path(new), _read_json(path), undo)
    pipelines = sorted(
        set(_rename_pipeline_field_refs("input_address", old, new, actor, undo))
        | set(_rename_pipeline_field_refs("output_address", old, new, actor, undo))
    )

    def _match(step: dict[str, Any]) -> bool:
        o = step.get("overrides") or {}
        return isinstance(o, dict) and old in (o.get("input_address"), o.get("output_address"))

    def _change(step: dict[str, Any]) -> None:
        o = step["overrides"]
        for key in ("input_address", "output_address"):
            if o.get(key) == old:
                o[key] = new

    workflows = _rename_workflow_refs(_match, _change, actor, undo)
    return {"pipelines": pipelines, "workflows": workflows}


def _rename_connection(old: str, new: str, actor: str, undo: _Undo) -> dict[str, Any]:
    from ovid2.config import connections as _connections
    from ovid2.web.services import addresses_svc as ad
    from ovid2.web.services import connections_svc as cs

    try:
        cs._validate_name(new)
    except cs.ConnectionError as exc:
        raise RenameError(str(exc)) from exc
    path = _connections.locate_connection(old)
    if path is None:
        raise RenameError(f"There is no storage account called '{old}'.")
    if _connections.locate_connection(new) is not None:
        raise RenameError(f"A storage account called '{new}' already exists.")
    if path.resolve() != cs._writable_path(old).resolve():
        raise RenameError(
            f"Storage account '{old}' belongs to the whole server, so it cannot be renamed here."
        )
    users = [a.name for a in ad.list_addresses() if getattr(a, "connection", None) == old]
    for name in users:
        if _jobs_using("input_address", name) or _jobs_using("output_address", name):
            raise RenameError(
                f"Storage account '{old}' is used by a run that is queued or running (location '{name}'). Rename it when that run has ended."
            )
    _move_file(path, cs._writable_path(new), _read_json(path), undo)
    changed: list[str] = []
    for name in users:
        apath = ad._locate(name)
        if apath is None:
            continue
        before = _read_json(apath)
        after = {**before, "connection": new}
        _write_json(apath, after)
        undo.push(functools.partial(_write_json, apath, before))
        changed.append(name)
    return {"addresses": changed}


def _rename_engine(old: str, new: str, actor: str, undo: _Undo) -> dict[str, Any]:
    from ovid2.config import engines as _engines
    from ovid2.web.services import engines_svc as es

    try:
        es._validate_name(new)
    except es.EngineError as exc:
        raise RenameError(str(exc)) from exc
    path = _engines.locate_engine(old)
    if path is None:
        raise RenameError(f"There is no engine called '{old}'.")
    if _engines.locate_engine(new) is not None:
        raise RenameError(f"An engine called '{new}' already exists.")
    if path.resolve() != es._writable_path(old).resolve():
        raise RenameError(
            f"Engine '{old}' belongs to the whole server, so it cannot be renamed here."
        )
    _move_file(path, es._writable_path(new), _read_json(path), undo)
    pipelines = _rename_pipeline_field_refs("engine", old, new, actor, undo)
    from ovid2.web.services import settings_svc

    settings_changed = False
    if settings_svc.get_settings().defaults.engine == old:

        def _update(s: Any) -> Any:
            return s.model_copy(update={"defaults": s.defaults.model_copy(update={"engine": new})})

        _save_settings(_update, actor, undo)
        settings_changed = True
    return {"pipelines": pipelines, "settings": ["defaults.engine"] if settings_changed else []}


def _rename_llm(old: str, new: str, actor: str, undo: _Undo) -> dict[str, Any]:
    from ovid2.config import llms as _llms
    from ovid2.web.services import llms_svc as ls
    from ovid2.web.services import settings_svc

    try:
        ls._validate_name(new)
    except ls.LlmError as exc:
        raise RenameError(str(exc)) from exc
    path = _llms.llms_dir() / f"{old}.json"
    if not path.is_file():
        raise RenameError(f"There is no LLM called '{old}'.")
    if (_llms.llms_dir() / f"{new}.json").exists():
        raise RenameError(f"An LLM called '{new}' already exists.")
    _move_file(path, _llms.llms_dir() / f"{new}.json", _read_json(path), undo)
    llm = settings_svc.get_settings().llm
    slots = [slot for slot in ("general", "system1") if getattr(llm, slot) == old]
    if slots:

        def _update(s: Any) -> Any:
            return s.model_copy(update={"llm": s.llm.model_copy(update=dict.fromkeys(slots, new))})

        _save_settings(_update, actor, undo)
    return {"settings": [f"llm.{s}" for s in slots]}


_RENAMERS: dict[str, Callable[[str, str, str, _Undo], dict[str, Any]]] = {
    "pipeline": _rename_pipeline,
    "address": _rename_address,
    "connection": _rename_connection,
    "engine": _rename_engine,
    "llm": _rename_llm,
}


def rename(kind: str, old: str, new: str, *, actor: str = "web") -> dict[str, Any]:
    """Rename the ``kind`` config ``old`` to ``new`` and rewrite its references.

    Args:
        kind: One of :data:`RENAMABLE_KINDS`.
        old: Current name.
        new: New name.
        actor: Audit actor.

    Returns:
        ``{"from", "to", <reference kind>: [names changed], …}``.

    Raises:
        RenameError: When the rename is refused; nothing has changed then.
    """
    if kind not in _RENAMERS:
        raise RenameError(f"'{kind}' cannot be renamed.")
    new = (new or "").strip()
    if not new:
        raise RenameError("Enter the new name.")
    if new == old:
        return {"from": old, "to": new}
    undo = _Undo()
    try:
        changed = _RENAMERS[kind](old, new, actor, undo)
    except RenameError:
        undo.run()
        raise
    except Exception as exc:
        undo.run()
        raise RenameError(f"Could not rename '{old}' to '{new}': {exc}") from exc
    web_db.ensure_schema()
    web_db.audit(
        actor=actor,
        action=f"{kind}.renamed",
        target=new,
        detail_json=json.dumps({"from": old, "to": new, **changed}, sort_keys=True),
    )
    logger.info("Renamed %s %s -> %s (%s)", kind, old, new, changed)
    return {"from": old, "to": new, **changed}


if __name__ == "__main__":  # pragma: no cover - library module
    raise SystemExit("rename_svc is a library module")
