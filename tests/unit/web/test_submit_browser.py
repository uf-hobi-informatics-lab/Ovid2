"""Run a pipeline (/submit): the page, and what it is opened with.

A form page with a flow: input, pipeline (type, package and engine) and
output are the three boxes on top; what the run leaves out is below.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

_WEB = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web"


def _write_disc_connection(xdg: Path, name: str, host_path: str) -> None:
    conndir = xdg / "config" / "ovid2" / "connections"
    conndir.mkdir(parents=True, exist_ok=True)
    (conndir / f"{name}.json").write_text(
        json.dumps(
            {
                "type": "disc",
                "args": {
                    "host_path": host_path,
                    "container_path": "/data",
                    "mount_mode": "rw",
                },
            }
        )
    )


@pytest.mark.unit
def test_the_page_is_a_form_with_the_flow_on_top(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/submit")
    assert r.status_code == 200
    body = r.text
    assert "<title>Run a pipeline" in body
    # The three boxes, in order; the middle one holds what runs.
    order = [body.index(f'data-flow-box="{role}"') for role in ("input", "pipeline", "output")]
    assert order == sorted(order)
    panel = body[body.index('data-flow-panel="pipeline"') : body.index('data-flow-panel="output"')]
    for field in ('id="kind" name="kind"', 'id="package" name="pipeline"', 'id="engine"'):
        assert field in panel
    # Types carry the registry labels and descriptions.
    assert re.search(r'<option value="etl" title="[^"]+" selected>ETL</option>', panel)
    # What a run may leave out, each shown only for the types that have it.
    assert 'id="tables-block" data-show-kind-flag="tables_mode!=none"' in body
    assert 'id="stages-block" data-show-kind-flag="uses_transformations"' in body
    assert 'id="checks-block" data-show-kind-flag="health_selection"' in body
    # The button is never greyed out: the save bar says what is missing.
    assert re.search(r'<button type="submit" class="button primary" id="builder-submit">Run<', body)
    assert "data-form-todo" in body


@pytest.mark.unit
def test_the_page_starts_with_the_engine_of_the_settings(web_client) -> None:  # type: ignore[no-untyped-def]
    from ovid2.web.services import settings_svc

    settings = settings_svc.get_settings()
    defaults = settings.defaults.model_copy(update={"engine": "duckdb", "workers": 9})
    settings_svc.save_settings(settings.model_copy(update={"defaults": defaults}))
    body = web_client.get("/submit").text
    assert re.search(r'<option value="duckdb"[^>]* selected>', body)
    assert re.search(r'name="workers"[^>]* value="9"', body)


@pytest.mark.unit
def test_what_a_saved_pipeline_leaves_out_is_filled_in(web_client) -> None:  # type: ignore[no-untyped-def]
    """The hand-off of an open pipeline keeps its tables, stages and workers."""
    body = web_client.get(
        "/submit?kind=etl&pipeline=x&tables=visit+person&transformations=format+map&workers=3"
    ).text
    assert re.search(r'name="tables_mode" value="pick" checked', body)
    assert 'id="tables-field" value="visit person"' in body
    ticked = re.findall(r'name="transformations" value="(\w+)" checked', body)
    assert ticked == ["format", "map"]
    assert re.search(r'name="workers"[^>]* value="3"', body)


@pytest.mark.unit
def test_submit_page_location_pickers(web_client, isolated_xdg: Path, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "disc_data"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "local_disc", str(root))
    r = web_client.get("/submit")
    assert r.status_code == 200
    body = r.text
    assert "/static/submit_builder.js" in body
    assert 'data-location-picker="input"' in body
    assert 'data-location-picker="output"' in body
    # The shared location picker loads accounts from the API (rule U5).
    assert "/static/location_picker.js" in body
    opts = web_client.get("/api/v1/addresses:options").json()
    acct = next(a for a in opts["accounts"] if a["name"] == "local_disc")
    assert acct["meta"]["type"] == "disc" and acct["meta"]["pick"] == "folder"
    # Every hidden field of the POST contract exists once per side.
    for role in ("input", "output"):
        for suffix in ("mode", "address", "connection", "location"):
            assert body.count(f'name="{role}_{suffix}"') == 1, (role, suffix)


@pytest.mark.unit
def test_submit_page_preselect_address(web_client) -> None:  # type: ignore[no-untyped-def]
    body = web_client.get("/submit?input_address=in_x&pipeline=foo&kind=copy").text
    assert 'name="input_address" value="in_x"' in body
    # A copy has a name of its own instead of a package.
    assert 'id="pipeline-free" name="pipeline" value="foo"' in body
    assert re.search(r'<option value="copy" title="[^"]+" selected>', body)
    # A package that is not installed is still offered for the type it came with.
    body = web_client.get("/submit?pipeline=foo&kind=etl").text
    assert '<option value="foo" data-kinds="etl" selected>foo</option>' in body


@pytest.fixture()
def kind_packages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_xdg: Path):  # type: ignore[no-untyped-def]
    """Two installed packages: ``sb_etl`` (ETL pipeline) and ``sb_ana`` (analysis)."""
    import os
    import sys

    from ovid2.web.models import PipelineTrigger, PipelineWrite
    from ovid2.web.services import pipelines_svc

    root = tmp_path / "pipelines_root"
    for name in ("sb_etl", "sb_ana"):
        pkg = root / "ovid2_pipelines" / name
        (pkg / "formatters").mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "pipeline_settings.py").write_text(
            "mappers_type = 'pcornet_mappers'\n", encoding="utf-8"
        )
    monkeypatch.syspath_prepend(str(root))
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]
    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    for nm in ("in_k", "out_k"):
        (configs / f"{nm}.json").write_text(
            json.dumps({"src_name": "disc", "src_args": {"path": str(tmp_path / nm)}}),
            encoding="utf-8",
        )
    for cfg, kind, pkg_name in (("cfg_etl", "etl", "sb_etl"), ("cfg_ana", "analysis", "sb_ana")):
        pipelines_svc.write_pipeline(
            cfg,
            PipelineWrite(
                kind=kind,
                cdm="pcornet_7_0" if kind == "etl" else None,
                pipeline=pkg_name,
                input_address="in_k",
                output_address="out_k",
                trigger=PipelineTrigger(type="manual"),
            ),
            actor="test",
            create_only=True,
        )
    yield
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]


@pytest.mark.unit
def test_packages_carry_the_types_of_their_saved_pipelines(web_client, kind_packages) -> None:  # type: ignore[no-untyped-def]
    """Regression: switching ETL -> Analysis left ETL-only packages selectable."""
    body = web_client.get("/submit").text
    assert '<option value="sb_etl" data-kinds="etl">sb_etl</option>' in body
    assert '<option value="sb_ana" data-kinds="analysis">sb_ana</option>' in body
    # A health check needs only the data model.
    assert '<option value="pcornet_edc" data-kinds="dq_checks health">' in body
    # What the script shows when a type has no package.
    assert "data-no-package hidden" in body


@pytest.mark.unit
def test_every_ticked_stage_counts(web_client, kind_packages) -> None:  # type: ignore[no-untyped-def]
    """The stages are tick boxes of one name: a run gets all that are ticked."""
    from ovid2.web.auth import csrf
    from ovid2.web.services import jobs_svc

    def stages(*ticked: str) -> list[str]:
        form = {
            "csrf_token": csrf.issue_token(),
            "kind": "etl",
            "pipeline": "sb_etl",
            "input_address": "in_k",
            "output_address": "out_k",
            "batch_id": "B1",
            "engine": "duckdb",
            "transformations": list(ticked),
        }
        answer = web_client.post("/submit", data=form, follow_redirects=False)
        assert answer.status_code == 303 and "/runs/" in answer.headers["location"], answer.headers
        instance = answer.headers["location"].rsplit("/", 1)[1]
        job = next(j for j in jobs_svc.list_jobs().jobs if j.instance_id == instance)
        return list(job.transformations)

    assert stages("format", "map") == ["format", "map"]
    assert stages("format", "deduplicate", "transform", "map", "fix") == ["all"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "asset, needles",
    [
        ("location_picker.js", ["/addresses:options", "ovid2:slot-change", "connectionField"]),
        ("submit_builder.js", ["/pipeline-packages/", "/sources/tables", "/health/checks"]),
        ("logos.js", ["snowflake", "databricks", "azure_blob", "s3"]),
    ],
)
def test_builder_assets_served(web_client, asset: str, needles: list[str]) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get(f"/static/{asset}")
    assert r.status_code == 200
    for n in needles:
        assert n in r.text, (asset, n)


@pytest.mark.unit
def test_no_use_link_buttons_in_web_ui() -> None:
    """Selection is by clicking an icon; no "use" link-buttons remain."""
    offenders: list[str] = []
    for path in list((_WEB / "static").glob("*.js")) + list((_WEB / "templates").glob("*.html")):
        text = path.read_text(encoding="utf-8")
        if "data-use=" in text or re.search(r">\s*use\s*<", text) or "Use this folder" in text:
            offenders.append(path.name)
    assert not offenders, f"'use' link-buttons found in: {offenders}"
