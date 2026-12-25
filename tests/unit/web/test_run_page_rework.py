"""HTTP tests for the run page (``/runs/{id}``) and the list of runs.

* A run opens beside the list of runs: its name, the flow (input, engine,
  output), then the live console, whose head holds the run's one button, its
  state and its details.
* The button is Run for a draft, Cancel run while the run is queued or
  running, and Rerun once it is over.
* The redundant "Submitted job <id>" flash bar is gone.
* The elapsed-clock anchor (``data-started-at-ms``) is server-rendered.
* ``/runs`` is a plain list: a row per run, no console beside it.
* The list beside an open run marks it and filters and pages by itself.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def pipeline_env_run(isolated_xdg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Register a stub pipeline + two disc address configs."""
    root = tmp_path / "pipelines_root"
    pkg = root / "ovid2_pipelines" / "tp_run"
    (pkg / "__init__.py").parent.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "pipeline_settings.py").write_text("mappers_type='pcornet_mappers'\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(root))
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]
    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    (configs / "in_run.json").write_text(
        json.dumps({"src_name": "disc", "src_args": {"path": "/tmp/i"}}),
        encoding="utf-8",
    )
    (configs / "out_run.json").write_text(
        json.dumps({"src_name": "disc", "src_args": {"path": "/tmp/o"}}),
        encoding="utf-8",
    )
    yield "tp_run"
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]


def _submit(web_client: object, pipeline: str, *, engine: str = "snowpark") -> dict:
    payload = {
        "pipeline": pipeline,
        "batch_id": "B1",
        "input_address": "in_run",
        "output_address": "out_run",
        "engine": engine,
    }
    resp = web_client.post("/api/v1/runs", json=payload)  # type: ignore[attr-defined]
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.unit
def test_run_page_shows_engine_input_output(web_client: object, pipeline_env_run: str) -> None:
    """The flow stands on top: input, engine, output, each a link to its page."""
    job = _submit(web_client, pipeline_env_run, engine="snowpark")
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    html = resp.text
    top, console = html.split('class="terminal-pane', 1)
    assert top.index("<h1") < top.index(">Input<") < top.index(">Engine<") < top.index(">Output<")
    # The console's head names them again, in the old order.
    fields = re.findall(r"<dt>([^<]+)</dt>", console)
    assert fields == [
        "Pipeline",
        "Kind",
        "Folder",
        "Tables",
        "Engine",
        "Input",
        "Output",
        "Submitted",
    ]
    assert 'href="/addresses/in_run"' in top
    assert 'href="/addresses/out_run"' in top
    assert "Snowpark" in top or "snowpark" in top


@pytest.mark.unit
def test_run_page_has_no_submitted_line(web_client: object, pipeline_env_run: str) -> None:
    """The page says what the run is doing, so nothing says "Submitted job <id>"."""
    job = _submit(web_client, pipeline_env_run)
    html = web_client.get(f"/runs/{job['instance_id']}").text  # type: ignore[attr-defined]
    assert "data-action-said" not in html
    assert "Submitted job" not in html


@pytest.mark.unit
def test_submit_redirect_drops_flash(web_client: object, pipeline_env_run: str) -> None:
    resp = web_client.post(  # type: ignore[attr-defined]
        "/submit",
        data={
            "pipeline": pipeline_env_run,
            "batch_id": "B2",
            "input_address": "in_run",
            "output_address": "out_run",
            "engine": "pyspark",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "?flash=" not in resp.headers["location"]


def _header(html: str) -> str:
    """Return the head of the console (button, state, details)."""
    return html.split('<section class="term-summary"', 1)[1].split("</section>", 1)[0]


def _state(html: str) -> str:
    """Return the state the "ovid2" label tells."""
    label = re.search(r'aria-label="State: ([^"]+)">ovid2</span>', _header(html))
    assert label, "no state in the console's head"
    return label.group(1)


def _run_button(html: str) -> tuple[str, str, str]:
    """Return ``(form action, button label, icon)`` of the run's one button."""
    form = re.search(r"<form [^>]*data-run-form.*?</form>", _header(html), re.S)
    assert form, "no run button in the console's head"
    action = re.search(r'action="([^"]+)"', form.group(0))
    text = re.search(r'<button [^>]*aria-label="([^"]+)"', form.group(0), re.S)
    icon = re.search(r"icon-(play|stop)", form.group(0))
    assert action and text and icon
    return action.group(1), text.group(1), icon.group(1)


@pytest.mark.unit
def test_run_page_offers_cancel_while_queued(web_client: object, pipeline_env_run: str) -> None:
    """The run's one button stands in the console's head and says what it does."""
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert _run_button(html) == (f"/jobs/{job['job_id']}/cancel", "Cancel run", "stop")
    assert _state(html) == "Queued"
    # Works without scripts: a plain form with its token.
    assert 'name="csrf_token"' in _header(html)
    assert f'<span class="term-summary-run">{job["instance_id"]}</span>' in _header(html)


@pytest.mark.unit
@pytest.mark.parametrize(("status", "word"), [("failed", "Failed"), ("done", "Succeeded")])
def test_run_page_offers_rerun_once_over(
    web_client: object, pipeline_env_run: str, status: str, word: str
) -> None:
    from ovid2.web.services import jobs_svc

    job = _submit(web_client, pipeline_env_run)
    jobs_svc.mark_terminal(job["job_id"], status=status, error="x" if status == "failed" else None)
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert _run_button(html) == (f"/jobs/{job['job_id']}/rerun", "Rerun", "play")
    assert _state(html) == word


@pytest.mark.unit
def test_run_page_offers_rerun_when_cancelled(web_client: object, pipeline_env_run: str) -> None:
    """A cancelled job offers Rerun, not Cancel.

    Regression: a cancelled run whose worker was killed before it could
    emit ``instance.finished`` leaves an event log ending on a stale
    ``instance.started``. The pane must carry ``data-status="cancelled"``
    (terminal) and the button must say Rerun, so the client starts from
    the right state.
    """
    from ovid2.web.services import jobs_svc

    job = _submit(web_client, pipeline_env_run)
    jobs_svc.mark_terminal(job["job_id"], status="cancelled")
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert 'data-status="cancelled"' in html
    assert _run_button(html) == (f"/jobs/{job['job_id']}/rerun", "Rerun", "play")
    assert "icon-stop" not in _header(html)


@pytest.mark.unit
def test_mount_js_seeds_glyph_from_terminal_status() -> None:
    """mount.js must not let replayed history flip a terminal run's glyph.

    Regression: a cancelled run's event log still contains the launch-time
    ``instance.started``. Without the terminal-on-load guard the reader
    replays it, drives the ovid2 label to "running", and flips the
    transport glyph back to a ■ Stop square — and because the events
    endpoint never reports ``finished`` (no ``instance.finished`` event),
    nothing corrects it. The fix seeds the glyph from the server status
    and short-circuits ``applyStatusFromEvent`` when terminal-on-load.
    """
    p = (
        Path(__file__).resolve().parents[3]
        / "src"
        / "ovid2"
        / "web"
        / "static"
        / "display"
        / "terminal"
        / "mount.js"
    )
    text = p.read_text(encoding="utf-8")
    # The glyph is seeded from the server-provided terminal status.
    assert "if (startedTerminal) {\n    flipPrompt(initialStatus);" in text
    # Replayed history never re-drives a terminal-on-load run.
    guard = text.split("function applyStatusFromEvent", 1)[1]
    guard_body = guard.split("function ", 1)[0]
    assert "if (startedTerminal) return;" in guard_body


@pytest.mark.unit
def test_run_page_has_started_at_anchor(web_client: object, pipeline_env_run: str) -> None:
    """The elapsed clock anchor is server-rendered once the job starts."""
    from ovid2.web.services import jobs_svc

    job = _submit(web_client, pipeline_env_run)
    # Move to running so started_at is populated.
    jobs_svc.claim_next_queued()
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert "data-started-at-ms=" in html
    assert "data-server-now-ms=" in html


@pytest.mark.unit
def test_run_page_has_split_region(web_client: object, pipeline_env_run: str) -> None:
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert "term-split" in html
    assert 'id="table-summary"' in html
    assert 'id="table-detail"' in html
    # The summary list carries a bottom-of-list toggle for auto-follow.
    assert 'id="table-follow-toggle"' in html


@pytest.mark.unit
@pytest.mark.parametrize(
    ("run_kind", "expect_check", "expect_table"),
    [
        ("health", True, False),
        ("dq_checks", True, False),
        ("etl", False, True),
        ("analysis", False, True),
    ],
)
def test_terminal_pane_panel_matches_run_kind(
    run_kind: str, expect_check: bool, expect_table: bool
) -> None:
    """``health`` and ``dq_checks`` mount the check panel; ETL-shaped
    kinds mount the per-table panel. Every kind shows the same shared
    "waiting for data" placeholder so no console feels different.

    ``dq_checks`` runs the identical ``HealthCheckRunner`` and emits
    ``check.*`` events, so it must render ``#check-summary`` /
    ``#check-detail`` (mounted by ``mountCheckPanel``) — not the ETL
    per-table DOM, whose panel filters out check events.
    """
    from ovid2.web.templating import templates

    tpl = templates.env.get_template("_terminal_pane.html")
    html = tpl.render(
        job=None,
        instance_id="20260911-000000-abcdef",
        report_available=False,
        run_kind=run_kind,
    )
    assert ('id="check-summary"' in html) is expect_check
    assert ('id="check-detail"' in html) is expect_check
    assert ('id="table-summary"' in html) is expect_table
    assert ('id="table-detail"' in html) is expect_table
    # Every panel type — current and future — shows the *same* shared
    # "waiting for data" component (summary + detail = 6 pulsing dots),
    # so no pipeline type's console feels different. The old per-kind
    # "waiting for checks…" text is gone.
    assert "waiting for checks" not in html
    assert "data-waiting-logo" in html
    assert "waiting for data" in html
    assert html.count("data-waiting-dot") == 6


@pytest.mark.unit
def test_live_js_imports_table_panel() -> None:
    p = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static" / "live.js"
    text = p.read_text(encoding="utf-8")
    assert "display/tables/panel.js" in text


@pytest.mark.unit
def test_table_panel_module_served(web_client: object) -> None:
    resp = web_client.get("/static/display/tables/panel.js")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    assert "mountTablePanel" in resp.text


@pytest.mark.unit
def test_run_page_seeds_planned_tables_attr(web_client: object, pipeline_env_run: str) -> None:
    """The pane carries ``data-planned-tables`` so the roster pre-seeds.

    A default submit uses the ``["all"]`` sentinel; the attribute is
    still emitted (the panel treats ``["all"]`` as "fetch the plan").
    """
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert "data-planned-tables=" in html


@pytest.mark.unit
def test_run_page_pipeline_attr_falls_back_to_job(
    web_client: object, pipeline_env_run: str
) -> None:
    """``data-pipeline`` must be populated from the job when no runs row.

    A freshly-queued job has no runs-table row yet, so the pane's
    ``data-pipeline`` used to render empty — starving the table-roster
    plan fetch (which reads ``data-pipeline``) so nothing pre-seeded.
    It must fall back to ``job.pipeline``.
    """
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    html = resp.text
    assert f'data-pipeline="{pipeline_env_run}"' in html


@pytest.mark.unit
def test_table_panel_renders_status_dot_not_word() -> None:
    """The summary row uses a colour-coded dot, seeded via the plan API."""
    p = (
        Path(__file__).resolve().parents[3]
        / "src"
        / "ovid2"
        / "web"
        / "static"
        / "display"
        / "tables"
        / "panel.js"
    )
    text = p.read_text(encoding="utf-8")
    # Dot replaces the old ``table-row-status badge`` word.
    assert "table-row-dot" in text
    assert "table-row-status badge" not in text
    # Roster pre-seeding wires the plan endpoint + planned-tables attr.
    assert "/pipeline-packages/" in text
    assert "plannedTables" in text


def _static(*parts: str) -> Path:
    return Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static" / Path(*parts)


@pytest.mark.unit
def test_shared_run_panel_module_served(web_client: object) -> None:
    """The unified panel behind every pipeline type's console is served."""
    resp = web_client.get("/static/display/run/panel.js")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    assert "mountRunPanel" in resp.text


@pytest.mark.unit
def test_panels_are_thin_wrappers_over_shared_panel() -> None:
    """Both consoles delegate to the shared panel (no copy-pasted behaviour).

    The universal features — status dots, follow toggle, timer, roster —
    live in ``display/run/panel.js`` and both wrappers import
    ``mountRunPanel`` from it rather than re-implementing the loop.
    """
    tables = _static("display", "tables", "panel.js").read_text(encoding="utf-8")
    checks = _static("display", "checks", "panel.js").read_text(encoding="utf-8")
    for text in (tables, checks):
        assert "display/run/panel.js" in text
        assert "mountRunPanel(" in text


@pytest.mark.unit
def test_check_panel_uses_dots_and_follow_toggle() -> None:
    """The checks console matches the ETL console: status dots (not the
    old pill badge), the universal follow-run toggle button, a flat
    roster (no CDC-part group header), a pre-seed roster, and the live
    timer."""
    text = _static("display", "checks", "panel.js").read_text(encoding="utf-8")
    # Colour-coded dot, same vocabulary as the table console.
    assert "check-row-dot" in text
    # The follow toggle is wired for checks too (universal).
    assert "check-follow-toggle" in text
    # Flat roster now — the old CDC-part grouping / header is gone.
    assert "Part 1 · Structural" not in text
    assert "groupLabel" not in text
    # The roster pre-seeds from the run's check selection.
    assert "roster:" in text
    assert "resolveCheckRoster" in text
    # The live MM:SS.s timer is enabled (checks now carry elapsed_ms).
    assert "timed: true" in text


@pytest.mark.unit
def test_check_panel_dot_and_exception_color_in_css() -> None:
    """The shared dot colour set covers both consoles incl. the amber
    ``exception`` state unique to health checks."""
    css = _static("ovid2.css").read_text(encoding="utf-8")
    assert ".check-row-dot" in css
    assert ".table-row-dot.status-exception" in css
    assert ".check-row-dot.status-exception" in css


@pytest.mark.unit
@pytest.mark.parametrize("run_kind", ["health", "dq_checks"])
def test_health_branch_has_follow_toggle(run_kind: str) -> None:
    """The follow-run button is now universal — the health/dq_checks
    branch renders ``#check-follow-toggle`` (previously ETL-only), and the
    divergent ``term-split-health`` class is gone so both branches share
    the identical ``.term-split`` geometry."""
    from ovid2.web.templating import templates

    tpl = templates.env.get_template("_terminal_pane.html")
    html = tpl.render(
        job=None,
        instance_id="20260911-000000-abcdef",
        report_available=False,
        run_kind=run_kind,
    )
    assert 'id="check-follow-toggle"' in html
    assert "term-split-health" not in html


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ctx_key", "attr"),
    [
        ("check_parts", "data-check-parts"),
        ("check_packages", "data-check-packages"),
        ("check_checks", "data-check-checks"),
    ],
)
def test_health_pane_seeds_check_selection_attrs(ctx_key: str, attr: str) -> None:
    """The checks console pane carries the run's check selection so the
    roster pre-seeds (the checks-console analogue of
    ``data-planned-tables``). Absent selections emit no attribute."""
    from ovid2.web.templating import templates

    tpl = templates.env.get_template("_terminal_pane.html")
    # Absent selection ⇒ no attribute.
    html_absent = tpl.render(
        job=None,
        instance_id="20260911-000000-abcdef",
        report_available=False,
        run_kind="health",
    )
    assert attr not in html_absent
    # Present selection ⇒ JSON-encoded attribute.
    html = tpl.render(
        job=None,
        instance_id="20260911-000000-abcdef",
        report_available=False,
        run_kind="health",
        **{ctx_key: ["part1", "integrity"]},
    )
    assert f"{attr}=" in html
    assert "part1" in html


# ---------------------------------------------------------------------------
# The list of runs, and one run on its own page
# ---------------------------------------------------------------------------


def _run_row(html: str, run_id: str) -> str:
    """Return the ``<li>`` of one run in the list."""
    row = re.search(rf'<li [^>]*data-run-row="{re.escape(run_id)}".*?</li>', html, re.S)
    assert row, f"no row for {run_id}"
    return row.group(0)


@pytest.mark.unit
def test_runs_page_is_a_list(web_client: object, pipeline_env_run: str) -> None:
    """GET /runs lists the runs; a row opens the run's own page."""
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get("/runs")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    html = resp.text
    row = _run_row(html, job["instance_id"])
    assert f'href="/runs/{job["instance_id"]}"' in row
    assert pipeline_env_run in row
    # The flow is written under the name, and the state stands beside it.
    assert row.index("in_run") < row.index("out_run")
    assert ">Queued</span>" in row
    # The page is only the list: no run is opened beside it.
    assert 'id="run-console"' not in html
    assert "term-split" not in html


@pytest.mark.unit
@pytest.mark.parametrize("url", ["/partials/runs/list", "/partials/dashboard"])
def test_a_batch_without_a_run_page_is_not_a_link(web_client: object, url: str) -> None:
    """A batch the scheduler ran outside the panel is known by its path only.

    A path cannot be part of an address, so a link to it leads nowhere.
    """
    from ovid2.scheduler.batch_tracker import SqliteBatchTracker

    tracker = SqliteBatchTracker()
    tracker.initialize_tables()
    tracker.register_batch("demo/clinic-raw", "/data/clinic-raw")
    tracker.register_batch("clinic_nightly_batch", "/data/clinic")
    tracker.close()

    html = web_client.get(url).text  # type: ignore[attr-defined]
    assert "demo/clinic-raw" in html
    assert 'href="/runs/demo/clinic-raw' not in html
    assert 'href="/runs/clinic_nightly_batch"' in html


@pytest.mark.unit
def test_a_run_the_panel_does_not_know_says_so(web_client: object) -> None:
    """An unknown number still opens (a command-line run can write its log
    later), but the page does not claim that the run is waiting to start."""
    resp = web_client.get("/runs/20260911-000000-abcdef")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    html = resp.text
    assert "The panel has no record of this run." in html
    assert _state(html) == "Unknown"
    assert "data-run-button" not in _header(html)


@pytest.mark.unit
def test_runs_page_with_a_selected_run_opens_that_run(web_client: object) -> None:
    """Old links to the list with one run selected lead to the run's page."""
    resp = web_client.get(  # type: ignore[attr-defined]
        "/runs?selected=20260911-000000-abcdef", follow_redirects=False
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == "/runs/20260911-000000-abcdef"


@pytest.mark.unit
def test_run_detail_fetch_mode_returns_console_fragment_only(
    web_client: object, pipeline_env_run: str
) -> None:
    """A ``X-Requested-With: fetch`` GET of /runs/{id} returns ONLY the
    console fragment (no page shell / no list) so live.js can swap the
    detail region in place."""
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get(  # type: ignore[attr-defined]
        f"/runs/{job['instance_id']}",
        headers={"X-Requested-With": "fetch"},
    )
    assert resp.status_code == 200
    html = resp.text
    # Console fragment present.
    assert 'id="run-console"' in html
    assert "term-split" in html
    # But NOT the page around it.
    assert "<!DOCTYPE html>" not in html
    assert 'id="run-detail-region"' not in html


@pytest.mark.unit
def test_run_detail_full_page_has_the_list_and_the_run(
    web_client: object, pipeline_env_run: str
) -> None:
    """A plain (non-fetch) GET of /runs/{id} renders the list and the open run."""
    job = _submit(web_client, pipeline_env_run)
    resp = web_client.get(f"/runs/{job['instance_id']}")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    html = resp.text
    assert "<!DOCTYPE html>" in html
    assert 'id="run-detail-region"' in html
    assert 'id="run-console"' in html
    # The list stands before the run; the name leads back to the whole list.
    listed, opened = html.split('id="run-detail-region"', 1)
    assert "data-run-row" in listed and "data-run-row" not in opened
    assert 'class="page-crumb" href="/runs"' in opened


@pytest.mark.unit
def test_runs_list_partial_returns_rows_only(web_client: object, pipeline_env_run: str) -> None:
    """The infinite-scroll partial emits only <li> rows, no page shell."""
    _submit(web_client, pipeline_env_run)
    resp = web_client.get("/partials/runs/list?offset=0")  # type: ignore[attr-defined]
    assert resp.status_code == 200
    html = resp.text
    assert "<!DOCTYPE html>" not in html
    assert html.lstrip().startswith("<li ")
    assert 'id="runs-list"' not in html
    # Each row carries its run's id, so a fresh copy can take its place.
    assert "data-run-row=" in html


@pytest.mark.unit
def test_jobs_url_redirects_to_runs(web_client: object, pipeline_env_run: str) -> None:
    """Legacy /jobs 302-redirects to the list of runs."""
    resp = web_client.get(  # type: ignore[attr-defined]
        "/jobs", follow_redirects=False
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == "/runs"


@pytest.mark.unit
def test_table_failure_does_not_end_the_run_in_the_console() -> None:
    """A ``table.failed`` must not turn Cancel into Rerun while the run goes on.

    Regression: the console treated any ``table.failed`` as run-terminal
    and swapped the button to Rerun (state red) although the pipeline had
    moved on to the next table — the operator could no longer stop the
    still-running job. Only ``instance.finished``, the end of the event
    stream or the server job status may end the run.
    """
    root = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static"
    mount = (root / "display" / "terminal" / "mount.js").read_text(encoding="utf-8")
    body = mount.split("function applyStatusFromEvent", 1)[1].split("\n  function ", 1)[0]
    assert '"table.failed"' not in body and '"batch.failed"' not in body
    assert "function syncServerStatus" in mount
    assert "return { close, syncServerStatus };" in mount
    live = (root / "live.js").read_text(encoding="utf-8")
    sync = live.split("function syncVisibleStatus", 1)[1].split("\nfunction ", 1)[0]
    assert "terminalHandle.syncServerStatus(status, endedAtMs, startedAtMs)" in sync


@pytest.mark.unit
def test_terminal_server_status_stops_every_clock() -> None:
    """A terminal job status freezes all clocks even without ``instance.finished``.

    A SIGKILLed / crashed / cancelled worker never writes the final event,
    so the total, current-table and per-table clocks must stop from the
    server's job status (the HTMX poll), not only from the event log.
    """
    root = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static"
    mount = (root / "display" / "terminal" / "mount.js").read_text(encoding="utf-8")
    sync = mount.split("function syncServerStatus", 1)[1].split("\n  function ", 1)[0]
    assert "stopClocks(endedAtMs)" in sync
    stop = mount.split("function stopClocks", 1)[1].split("\n  function ", 1)[0]
    assert "finished = true" in stop and "cancelAnimationFrame(elapsedRaf)" in stop
    assert "reader.close()" in stop
    panel = (root / "display" / "run" / "panel.js").read_text(encoding="utf-8")
    assert "return { handleEvents, close, setRunEnded };" in panel
    tick = panel.split("function tickTimers", 1)[1].split("\n  function ", 1)[0]
    assert "runEndedTsMs != null) return" in tick
    live = (root / "live.js").read_text(encoding="utf-8")
    assert "panelHandle.setRunEnded(endedAtMs, status)" in live
    assert "panelHandle.close()" in live
    status = (root.parent / "templates" / "_run_job_status.html").read_text(encoding="utf-8")
    assert "data-ended-at-ms" in status


# ---------------------------------------------------------------------------
# The list beside an open run
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_open_run_is_marked_in_the_list_beside_it(
    web_client: object, pipeline_env_run: str
) -> None:
    first = _submit(web_client, pipeline_env_run)
    second = _submit(web_client, pipeline_env_run)
    html = web_client.get(f"/runs/{first['instance_id']}").text  # type: ignore[attr-defined]
    row = _run_row(html, first["instance_id"])
    assert "data-run-nav" in row and f'href="/runs/{first["instance_id"]}"' in row
    assert 'aria-current="true"' in row
    assert "aria-current" not in _run_row(html, second["instance_id"])
    assert f'data-open-run="{first["instance_id"]}"' in html


@pytest.mark.unit
def test_background_request_gets_the_run_without_the_list(
    web_client: object, pipeline_env_run: str
) -> None:
    job = _submit(web_client, pipeline_env_run)
    html = web_client.get(  # type: ignore[attr-defined]
        f"/runs/{job['instance_id']}", headers={"X-Requested-With": "fetch"}
    ).text
    assert 'id="run-console"' in html
    assert "data-run-row" not in html and "run-list" not in html


@pytest.mark.unit
def test_side_list_pages_and_filters(web_client: object, pipeline_env_run: str) -> None:
    from ovid2.web.services import jobs_svc

    old = _submit(web_client, pipeline_env_run)
    new = _submit(web_client, pipeline_env_run)
    jobs_svc.mark_terminal(old["job_id"], status="failed", error="x")
    get = web_client.get  # type: ignore[attr-defined]
    page = get("/partials/runs/list?view=side&limit=1").text
    assert _run_row(page, new["instance_id"]) and old["instance_id"] not in page
    # Older runs come in the same compact rows.
    more = re.search(r'hx-get="([^"]+)"', page)
    assert more and "view=side" in more.group(1)
    older = get(more.group(1).replace("&amp;", "&")).text
    assert "run-list-link" in _run_row(older, old["instance_id"])
    failed = get("/partials/runs/list?view=side&status=ERROR").text
    assert old["instance_id"] in failed and new["instance_id"] not in failed
    assert "No runs match." in get("/partials/runs/list?view=side&pipeline=nothing").text
    assert get("/partials/runs/list?view=other").status_code == 422
