"""The Edit pipeline form keeps what it does not ask, and saves "at run time".

Exercises ``GET /pipelines/{name}/edit`` and ``POST /pipelines/{name}`` with
the fields the page posts (``templates/pipeline_edit.html``), and what New
pipeline takes from the settings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ovid2.web.services import health_report_svc, pipelines_svc, settings_svc


def _write(xdg: Path, kind: str, name: str, doc: dict[str, Any]) -> None:
    folder = xdg / "config" / "ovid2" / kind
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps(doc))


@pytest.fixture()
def places(isolated_xdg: Path, tmp_path: Path) -> Path:
    """A storage account with two locations, and one pipeline of each kind."""
    root = tmp_path / "files"
    (root / "raw").mkdir(parents=True)
    _write(isolated_xdg, "connections", "files", {"type": "disc", "args": {"host_path": str(root)}})
    for name, path in (("raw", "raw"), ("clean", "clean")):
        _write(isolated_xdg, "configs", name, {"connection": "files", "location": {"path": path}})
    base = {
        "input_address": "raw",
        "output_address": "clean",
        "engine": "duckdb",
        "workers": 7,
        "trigger": {"type": "manual"},
        "enabled": True,
    }
    cycle = str(health_report_svc.list_packages()[0]["id"])
    _write(
        isolated_xdg,
        "pipelines",
        "checks",
        base | {"kind": "dq_checks", "pipeline": "checks", "packages": [cycle]},
    )
    _write(
        isolated_xdg,
        "pipelines",
        "transfer",
        base | {"kind": "copy", "pipeline": "transfer", "tables": ["visit", "person"]},
    )
    return isolated_xdg


def _form(name: str) -> dict[str, Any]:
    """What the page posts when nothing on it is changed."""
    from ovid2.web.auth import csrf

    saved = pipelines_svc.get_pipeline(name)
    assert saved is not None
    return {
        "csrf_token": csrf.issue_token(),
        "name": name,
        "kind": saved.kind,
        "pipeline": saved.pipeline,
        "input_address": saved.input_address,
        "output_address": saved.output_address,
        "engine": saved.engine,
        "workers": str(saved.workers),
        "trigger_type": "manual",
        "enabled": "on",
    }


def _save(client: Any, name: str, **fields: Any) -> pipelines_svc.PipelineDetail:
    answer = client.post(f"/pipelines/{name}", data=_form(name) | fields, follow_redirects=False)
    assert answer.status_code == 303, answer.text
    assert "error=" not in answer.headers["location"], answer.headers["location"]
    saved = pipelines_svc.get_pipeline(name)
    assert saved is not None
    return saved


@pytest.mark.unit
def test_the_page_shows_the_flow_filled_in(web_client: Any, places: Path) -> None:
    body = web_client.get("/pipelines/transfer/edit").text
    assert "Edit transfer" in body
    assert body.index('data-flow-box="input"') < body.index('id="engine"')
    assert body.index('id="engine"') < body.index('data-flow-box="output"')
    assert '<input type="hidden" name="input_address" value="raw" data-keep>' in body
    assert 'name="tables" value="visit person"' in body
    assert '<option value="duckdb" data-type="duckdb" data-family="duckdb" selected>' in body


@pytest.mark.unit
def test_report_cycles_stay_when_the_form_does_not_ask(web_client: Any, places: Path) -> None:
    before = pipelines_svc.get_pipeline("checks")
    assert before is not None and before.packages
    assert _save(web_client, "checks").packages == before.packages


@pytest.mark.unit
def test_report_cycles_can_be_changed(web_client: Any, places: Path) -> None:
    ids = [str(p["id"]) for p in health_report_svc.list_packages()][:2]
    assert _save(web_client, "checks", packages=["", *ids]).packages == ids
    assert _save(web_client, "checks", packages="").packages == []


@pytest.mark.unit
def test_sides_and_tables_chosen_at_run_time_are_saved_empty(web_client: Any, places: Path) -> None:
    saved = _save(
        web_client, "transfer", input_open="1", output_open="0", tables_open="1", tables="visit"
    )
    assert saved.input_address == ""
    assert saved.output_address == "clean"
    assert saved.tables == []


@pytest.mark.unit
def test_a_run_may_replace_the_output_only_when_ticked(web_client: Any, places: Path) -> None:
    assert _save(web_client, "transfer", tables="visit", allow_overwrite="on").allow_overwrite
    assert not _save(web_client, "transfer", tables="visit").allow_overwrite


@pytest.mark.unit
def test_new_pipeline_starts_with_the_engine_of_the_settings(web_client: Any, places: Path) -> None:
    settings = settings_svc.get_settings()
    defaults = settings.defaults.model_copy(update={"engine": "duckdb", "workers": 4})
    settings_svc.save_settings(settings.model_copy(update={"defaults": defaults}))
    body = web_client.get("/pipelines/new").text
    assert '<option value="duckdb" data-type="duckdb" data-family="duckdb" selected>' in body
    form = _form("transfer") | {
        "name": "second",
        "input_connection": "files",
        "input_location": "raw",
        "output_connection": "files",
        "output_location": "second",
        "tables": "visit",
        "allow_overwrite": "on",
    }
    form.pop("workers")
    answer = web_client.post("/pipelines", data=form, follow_redirects=False)
    assert answer.status_code == 303, answer.text
    saved = pipelines_svc.get_pipeline("second")
    assert saved is not None
    assert (saved.engine, saved.workers, saved.allow_overwrite) == ("duckdb", 4, True)
