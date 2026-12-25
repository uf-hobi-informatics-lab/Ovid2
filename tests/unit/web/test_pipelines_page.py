"""The Pipelines list page: one row per pipeline, filters in one bar (rule U4)."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

from ovid2.web.models import PipelineTrigger, PipelineWrite
from ovid2.web.services import pipelines_svc


@pytest.fixture()
def two_pipelines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_xdg: Path) -> str:
    """Register a pipeline package + two routes of different kinds."""
    root = tmp_path / "pipelines_root"
    pkg = root / "ovid2_pipelines" / "tp_grp"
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
    for nm in ("in_g", "out_g"):
        (configs / f"{nm}.json").write_text(
            json.dumps({"src_name": "disc", "src_args": {"path": str(tmp_path / nm)}}),
            encoding="utf-8",
        )
    pipelines_svc.write_pipeline(
        "etl_one",
        PipelineWrite(
            kind="etl",
            cdm="pcornet_7_0",
            pipeline="tp_grp",
            input_address="in_g",
            output_address="out_g",
            trigger=PipelineTrigger(type="manual"),
        ),
        actor="test",
        create_only=True,
    )
    pipelines_svc.write_pipeline(
        "copy_one",
        PipelineWrite(
            kind="copy",
            pipeline="tp_grp",
            input_address="in_g",
            output_address="out_g",
            tables=["demographic"],
            trigger=PipelineTrigger(type="manual"),
        ),
        actor="test",
        create_only=True,
    )
    yield "tp_grp"
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]


# --------------------------------------------------------------------------- #
# grouping service
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_list_pipelines_grouped_groups_by_kind(two_pipelines: str) -> None:
    groups = pipelines_svc.list_pipelines_grouped()
    kinds = [g.kind for g in groups]
    assert "etl" in kinds
    assert "copy" in kinds
    # etl precedes copy (PIPELINE_KINDS order).
    assert kinds.index("etl") < kinds.index("copy")
    etl = next(g for g in groups if g.kind == "etl")
    assert [r.name for r in etl.pipelines] == ["etl_one"]


@pytest.mark.unit
def test_list_pipelines_grouped_omits_empty_kinds(two_pipelines: str) -> None:
    groups = pipelines_svc.list_pipelines_grouped()
    assert all(g.pipelines for g in groups)
    assert "analysis" not in {g.kind for g in groups}


# --------------------------------------------------------------------------- #
# page render
# --------------------------------------------------------------------------- #


def _row(body: str, name: str) -> str:
    """Return the markup of one row of the list."""
    found = re.search(
        rf'<li class="[^"]*pipeline-row[^"]*"[^>]*data-name="{name}".*?</li>', body, re.S
    )
    assert found, f"no row for {name}"
    return found.group(0)


@pytest.mark.unit
def test_pipelines_page_has_one_row_per_pipeline(web_client: object, two_pipelines: str) -> None:
    r = web_client.get("/pipelines")  # type: ignore[attr-defined]
    assert r.status_code == 200
    # Every row is server-rendered (JS-off shows them all): the name opens
    # the pipeline, the flow stands under it, type and start beside it.
    etl = _row(r.text, "etl_one")
    assert '<a class="pg-row-name" href="/pipelines/etl_one">etl_one</a>' in etl
    flow = re.sub(r"<[^>]+>", "", etl[etl.index("pg-row-sub") :].split("</div>", 1)[0])
    assert flow.split("&rarr;")[0].endswith("in_g ") and flow.endswith(" out_g")
    assert "ETL, on demand" in etl and ">Enabled<" in etl
    assert "Copy, on demand" in _row(r.text, "copy_one")
    # The count is a line of text beside the search box, not a number box.
    assert "2 pipelines, 2 enabled" in r.text and "pl-stat" not in r.text


@pytest.mark.unit
def test_pipelines_page_has_filter_controls(web_client: object, two_pipelines: str) -> None:
    body = web_client.get("/pipelines").text  # type: ignore[attr-defined]
    assert "data-pipeline-filters" in body
    assert 'data-filter="name"' in body
    assert 'data-filter="kind"' in body
    assert 'data-filter="trigger"' in body
    assert 'data-filter="enabled"' in body
    assert 'data-filter="cdm"' in body
    assert "/static/pipelines.js" in body


@pytest.mark.unit
def test_pipelines_page_uses_native_details(web_client: object, two_pipelines: str) -> None:
    body = web_client.get("/pipelines").text  # type: ignore[attr-defined]
    # Native <details>/<summary> collapse — no third-party JS needed.
    assert "<details" in body
    assert re.search(r"<summary[\s>]", body)  # may carry data-assistant-control


@pytest.mark.unit
def test_pipelines_js_served(web_client: object, isolated_xdg: Path) -> None:
    r = web_client.get("/static/pipelines.js")  # type: ignore[attr-defined]
    assert r.status_code == 200
    assert "data-pipeline-filters" in r.text or "pipeline-row" in r.text


@pytest.mark.unit
def test_pipelines_page_empty_state(web_client: object, isolated_xdg: Path) -> None:
    body = web_client.get("/pipelines").text  # type: ignore[attr-defined]
    assert "No pipelines yet" in body


# --------------------------------------------------------------------------- #
# one pipeline
# --------------------------------------------------------------------------- #


def _run(web_client: object, name: str, status: str, items: list[str]) -> str:
    """Start ``name``, log one table per outcome in ``items``, and end the run."""
    from ovid2.web.services import jobs_svc, run_items_svc

    r = web_client.post(  # type: ignore[attr-defined]
        f"/pipelines/{name}/run", data={}, follow_redirects=False
    )
    assert r.status_code == 303, r.text
    run_id = r.headers["location"].rsplit("/", 1)[1]
    job = jobs_svc.get_job_by_instance(run_id)
    assert job is not None
    work = Path(os.environ["OVID2_WORK_DIR"])
    work.mkdir(parents=True, exist_ok=True)
    events = [
        {"kind": f"table.{kind}", "table": f"T{i}", "ts": f"2026-12-01T12:00:0{i}+00:00"}
        for i, outcome in enumerate(items)
        for kind in ("started", outcome)
    ]
    (work / f"events-{run_id}.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8"
    )
    jobs_svc.mark_terminal(job.job_id, status=status)
    run_items_svc.finalize_run(run_id, job_status=status, ended_at="2026-12-01T12:01:00+00:00")
    return run_id


@pytest.mark.unit
def test_pipeline_page_is_flow_then_facts_then_runs(web_client: object, two_pipelines: str) -> None:
    """An item page: title row, flow, facts, then its sections (rule U4)."""
    body = web_client.get("/pipelines/etl_one").text  # type: ignore[attr-defined]
    page = body[body.index("<main") : body.index("</main>")]
    order = ("<h1>", 'class="pg-flow"', 'class="pg-facts"', ">Recent runs<", ">Details<")
    assert [page.index(part) for part in order] == sorted(page.index(part) for part in order)
    # The name keeps its letters, and the way back is the list's menu name.
    assert '<a class="page-crumb" href="/pipelines">Pipelines</a>' in page
    assert '<span class="page-name is-item">etl_one</span>' in page
    # Each box leads to its own page; an engine type has none.
    assert 'href="/addresses/in_g"' in page and 'href="/addresses/out_g"' in page
    assert 'href="/engines/' not in page
    assert "On demand" in page and "No runs yet." in page
    # One primary button, and rare actions are in the menu.
    assert page.count("button primary") == 1
    assert "/pipelines/etl_one/delete" in page and "/pipelines/etl_one/disable" in page


@pytest.mark.unit
def test_pipeline_page_drops_the_link_of_a_deleted_location(
    web_client: object, two_pipelines: str
) -> None:
    (Path(os.environ["OVID2_CONFIGS_DIR"]) / "in_g.json").unlink()
    page = web_client.get("/pipelines/etl_one").text  # type: ignore[attr-defined]
    assert "in_g" in page and 'href="/addresses/in_g"' not in page


@pytest.mark.unit
def test_pipeline_page_lists_its_newest_runs(web_client: object, two_pipelines: str) -> None:
    """A finished run says how many tables it had, a failed one how many failed."""
    good = _run(web_client, "etl_one", "done", ["completed", "skipped"])
    bad = _run(web_client, "etl_one", "failed", ["completed", "failed"])
    cut = _run(web_client, "etl_one", "cancelled", ["completed", "started"])
    page = web_client.get("/pipelines/etl_one").text  # type: ignore[attr-defined]
    lines = re.findall(r'<li class="pg-line">.*?</li>', page, re.S)
    text = [" ".join(re.sub(r"<[^>]+>", " ", line).split()) for line in lines]
    assert [re.search(r'href="/runs/([^"]+)"', ln).group(1) for ln in lines] == [cut, bad, good]  # type: ignore[union-attr]
    assert "2 tables" in text[2] and "of" not in text[2] and text[2].endswith("Succeeded")
    assert "1 of 2 tables failed" in text[1] and text[1].endswith("Failed")
    assert "1 of 2 tables" in text[0] and text[0].endswith("Cancelled")
    assert "No runs yet." not in page


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
