"""Renaming a saved config from its edit page (``rename_svc``).

A rename moves the config and rewrites every reference to it in one save
(all or nothing); a taken name, a busy item or a system file is refused.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from ovid2.web import db as web_db
from ovid2.web.models import (
    PipelineTrigger,
    PipelineWrite,
    WorkflowStep,
    WorkflowStepOverrides,
    WorkflowWrite,
)
from ovid2.web.services import pipelines_svc, rename_svc, workflows_svc
from ovid2.workspaces import active_workspace


@pytest.fixture()
def env(isolated_xdg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A disc storage account, two locations, an engine, a pipeline and a workflow."""
    root = tmp_path / "store"
    for sub in ("a", "b"):
        (root / sub).mkdir(parents=True)
    connections = Path(os.environ["OVID2_CONNECTIONS_DIR"])
    (connections / "store.json").write_text(
        json.dumps({"type": "disc", "args": {"host_path": str(root)}}), encoding="utf-8"
    )
    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    for sub in ("a", "b"):
        (configs / f"addr_{sub}.json").write_text(
            json.dumps({"connection": "store", "location": {"path": sub}, "description": sub}),
            encoding="utf-8",
        )
    engines = Path(os.environ["OVID2_ENGINES_DIR"])
    (engines / "eng.json").write_text(json.dumps({"type": "duckdb", "args": {}}), encoding="utf-8")
    monkeypatch.setenv("OVID2_WORKFLOWS_DIR", str(isolated_xdg / "config" / "ovid2" / "workflows"))
    monkeypatch.setenv("OVID2_PIPELINES_DIR", str(isolated_xdg / "config" / "ovid2" / "pipelines"))
    pipelines_svc.write_pipeline(
        "acme",
        PipelineWrite(
            kind="copy",
            pipeline="acme",
            input_address="addr_a",
            output_address="addr_b",
            tables=["person"],
            engine="eng",
            trigger=PipelineTrigger(type="manual"),
        ),
        actor="test",
        create_only=True,
    )
    workflows_svc.write_workflow(
        "wf",
        WorkflowWrite(
            steps=[
                WorkflowStep(
                    id="s1",
                    pipeline="acme",
                    overrides=WorkflowStepOverrides(output_address="addr_b"),
                )
            ]
        ),
        actor="test",
        create_only=True,
    )
    return {"configs": configs, "connections": connections, "engines": engines, "root": root}


def _wf_step() -> dict[str, Any]:
    detail = workflows_svc.get_workflow("wf")
    assert detail is not None
    return detail.steps[0].model_dump()


def _audit(action: str) -> list[dict[str, Any]]:
    with web_db.connect() as conn:
        rows = conn.execute(
            "SELECT target, detail_json FROM web_audit WHERE action = ?", (action,)
        ).fetchall()
    return [{"target": r[0], **json.loads(r[1])} for r in rows]


@pytest.mark.unit
def test_rename_pipeline_moves_it_and_its_workflow_steps(env: dict[str, Path]) -> None:
    pipelines_svc.set_enabled("acme", False, actor="test")
    out = rename_svc.rename("pipeline", "acme", "acme_v2", actor="test")
    assert out["workflows"] == ["wf"]
    assert pipelines_svc.get_pipeline("acme") is None
    moved = pipelines_svc.get_pipeline("acme_v2")
    assert moved is not None and moved.input_address == "addr_a"
    assert moved.enabled is False, "runtime state moves with the pipeline"
    assert _wf_step()["pipeline"] == "acme_v2"
    assert _audit("pipeline.renamed")[0] == {
        "target": "acme_v2",
        "from": "acme",
        "to": "acme_v2",
        "workflows": ["wf"],
    }


@pytest.mark.unit
def test_rename_address_rewrites_pipelines_and_overrides(env: dict[str, Path]) -> None:
    out = rename_svc.rename("address", "addr_b", "addr_out", actor="test")
    assert out["pipelines"] == ["acme"] and out["workflows"] == ["wf"]
    assert not (env["configs"] / "addr_b.json").exists()
    assert json.loads((env["configs"] / "addr_out.json").read_text())["description"] == "b"
    detail = pipelines_svc.get_pipeline("acme")
    assert detail is not None and detail.output_address == "addr_out"
    assert _wf_step()["overrides"]["output_address"] == "addr_out"


@pytest.mark.unit
def test_rename_connection_rewrites_its_locations(env: dict[str, Path]) -> None:
    out = rename_svc.rename("connection", "store", "lake", actor="test")
    assert sorted(out["addresses"]) == ["addr_a", "addr_b"]
    assert not (env["connections"] / "store.json").exists()
    for sub in ("a", "b"):
        doc = json.loads((env["configs"] / f"addr_{sub}.json").read_text())
        assert doc["connection"] == "lake" and doc["location"] == {"path": sub}


@pytest.mark.unit
def test_rename_engine_rewrites_pipelines(env: dict[str, Path]) -> None:
    out = rename_svc.rename("engine", "eng", "duck_small", actor="test")
    assert out["pipelines"] == ["acme"]
    detail = pipelines_svc.get_pipeline("acme")
    assert detail is not None and detail.engine == "duck_small"
    assert (env["engines"] / "duck_small.json").is_file()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("kind", "old", "new", "why"),
    [
        ("pipeline", "acme", "acme", None),
        ("address", "addr_a", "addr_b", "already exists"),
        ("pipeline", "acme", "bad name!", "Invalid pipeline name"),
        ("pipeline", "nope", "x", "There is no pipeline"),
        ("secret", "s", "t", "cannot be renamed"),
    ],
)
def test_refusals(env: dict[str, Path], kind: str, old: str, new: str, why: str | None) -> None:
    if why is None:
        assert rename_svc.rename(kind, old, new) == {"from": old, "to": new}
        return
    with pytest.raises(rename_svc.RenameError, match=why):
        rename_svc.rename(kind, old, new)


@pytest.mark.unit
def test_a_location_a_running_job_uses_is_refused(env: dict[str, Path]) -> None:
    web_db.ensure_schema()
    with web_db.connect() as conn:
        conn.execute(
            "INSERT INTO web_jobs (job_id, submitted_at, pipeline, batch_id, input_address, "
            "output_address, tables_json, transformations_json, status, workspace_id) "
            "VALUES ('j1', '2026-12-20T00:00:00Z', 'acme', 'b', 'addr_a', 'addr_b', '[]', '[]', "
            "'running', ?)",
            (active_workspace(),),
        )
    with pytest.raises(rename_svc.RenameError, match="queued or running"):
        rename_svc.rename("address", "addr_b", "addr_out")
    assert (env["configs"] / "addr_b.json").is_file()


@pytest.mark.unit
def test_a_failed_reference_update_undoes_everything(
    env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_a: object, **_k: object) -> None:
        raise workflows_svc.WorkflowError("disk full")

    monkeypatch.setattr(workflows_svc, "write_workflow", _boom)
    with pytest.raises(rename_svc.RenameError, match="disk full"):
        rename_svc.rename("address", "addr_b", "addr_out")
    assert (env["configs"] / "addr_b.json").is_file()
    assert not (env["configs"] / "addr_out.json").exists()
    detail = pipelines_svc.get_pipeline("acme")
    assert detail is not None and detail.output_address == "addr_b"
    assert not _audit("address.renamed")


@pytest.mark.unit
def test_edit_page_shows_name_and_post_renames(web_client: Any, env: dict[str, Path]) -> None:
    from ovid2.web.auth import csrf

    page = web_client.get("/pipelines/acme/edit")
    assert page.status_code == 200
    assert 'name="name"' in page.text and 'value="acme"' in page.text
    assert "data-assistant-form" in page.text
    form = {
        "csrf_token": csrf.issue_token(),
        "name": "acme_v2",
        "kind": "copy",
        "pipeline": "acme",
        "input_address": "addr_a",
        "output_address": "addr_b",
        "tables": "person",
        "engine": "eng",
        "trigger_type": "manual",
    }
    resp = web_client.post("/pipelines/acme", data=form, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    assert resp.headers["location"] == "/pipelines/acme_v2?flash=Saved."
    assert pipelines_svc.get_pipeline("acme_v2") is not None
    assert pipelines_svc.get_pipeline("acme") is None
    assert _wf_step()["pipeline"] == "acme_v2"
