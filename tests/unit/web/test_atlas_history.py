"""The past runs of a Navigator line (``static/atlas/history.js``), run under node / bun."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_ATLAS = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static" / "atlas"

_PROBE = """
globalThis.window = { Ovid2Words: {
  when: (ts) => "W" + ts, runStatus: (s) => ({ label: "S-" + s }),
} };
const asked = [];
let reply = { runs: [] };
globalThis.fetch = async (url) => { asked.push(url); return { ok: true, status: 200, json: async () => reply }; };
const H = await import("__HISTORY__");
const step = (id, status, more = {}) => ({ step_id: id, pipeline: "cfg_" + id, status, ...more });
const T = (m) => "2026-12-24T02:" + String(m).padStart(2, "0") + ":00Z";
const old = { run_id: "r1", status: "rolled_back", created_at: T(0), started_at: T(0), ended_at: T(5), error: "<b>boom</b>", steps: [
  step("load", "succeeded", { job_id: "j1", instance_id: "i1", started_at: T(0), ended_at: T(4) }),
  step("removed_since", "failed", { job_id: "j2", instance_id: "i2", started_at: T(4), ended_at: T(5), error: 'bad "x"' }),
  step("check", "waiting"),
] };
const live = { run_id: "r2", status: "running", created_at: T(9), started_at: T(9), steps: [
  step("load", "running", { job_id: "j3", started_at: T(9) }), step("check", "waiting"),
] };
const job = (id, status, more = {}) => ({ job_id: id, status, submitted_at: T(1), ...more });
const wf = (runs, more = false) => H.pastHtml("workflow", "night ly", { runs, more }, null);
reply = { runs: [1, 2, 3, 4, 5, 6].map((i) => job("j" + i, "done")) };
const six = await H.loadPast("workflow", "a/b", 5);
reply = { runs: [1, 2].map((i) => job("j" + i, "done")) };
const two = await H.loadPast("pipeline", "p", 5);
const node = { name: "n", meta: { last_run_id: "r1" } };
const liveState = (st) => ({ latest: { c: { job_id: "j", status: "done" } }, workflow_runs: [{ workflow: "n", run_id: "r2", status: "running", steps: [{ status: st }] }, { workflow: "other", run_id: "x", status: "running", steps: [] }] });
console.log(JSON.stringify({
  old: H.workflowRow("night ly", old), live: H.workflowRow("night ly", live),
  empty: wf([]), more: wf([old], true), last: wf([old]),
  loading: H.pastHtml("workflow", "n", null, null), error: H.pastHtml("workflow", "n", { error: "<i>no</i>" }, null),
  merged: H.mergeRuns([job("a", "queued"), job("b", "done", { submitted_at: T(0) })], [job("a", "running", { instance_id: "ia" }), job("c", "queued", { submitted_at: T(8) })]).map((r) => [r.job_id, r.status]),
  pipe: H.pipelineRow(job("j", "failed", { instance_id: "i9", started_at: T(1), ended_at: T(3), counts: { done: 3, failed: 1, total: 12 } })),
  queued: H.pipelineRow(job("j", "queued")),
  six: [six.runs.length, six.more], two: [two.runs.length, two.more], asked,
  sig: [H.pastSignature("workflow", node, ["c"], liveState("running")) === H.pastSignature("workflow", node, ["c"], liveState("running")),
    H.pastSignature("workflow", node, ["c"], liveState("running")) === H.pastSignature("workflow", node, ["c"], liveState("succeeded"))],
}));
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    bun = Path.home() / ".bun" / "bin" / "bun"
    exe = shutil.which("node") or shutil.which("bun") or (str(bun) if bun.exists() else None)
    if exe is None:
        pytest.skip("no node / bun to run static/atlas/history.js")
    tmp = tmp_path_factory.mktemp("history")
    for name in ("history", "util", "beam"):
        code = (_ATLAS / f"{name}.js").read_text(encoding="utf-8")
        for dep in ("util", "beam"):
            code = code.replace(f'"/static/atlas/{dep}.js"', f'"./{dep}.mjs"')
        (tmp / f"{name}.mjs").write_text(code)
    path = tmp / "probe.mjs"
    path.write_text(_PROBE.replace("__HISTORY__", (tmp / "history.mjs").as_uri()))
    out = subprocess.run([exe, str(path)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


def test_a_workflow_row_shows_the_steps_that_run_had(probe: dict[str, Any]) -> None:
    """The cells come from the run, so a step removed since is still there."""
    row = probe["old"]
    assert 'href="/workflows/night%20ly/runs/r1"' in row and "5m00s" in row
    assert row.count("atl-past-step ") == 3 and "removed_since" in row
    # A step that ran is a button to its own run; one that never ran is not.
    assert 'data-past-step="cfg_removed_since" data-run="i2" data-instance="i2"' in row
    assert row.count("<button") == 2 and "Not run" in row and "st-failed" in row


def test_text_from_a_run_is_escaped(probe: dict[str, Any]) -> None:
    assert "<b>" not in probe["old"] and "&lt;b&gt;boom" in probe["old"]
    assert "bad &quot;x&quot;" in probe["old"]
    assert "<i>" not in probe["error"] and "could not be read" in probe["error"]


def test_a_live_run_ticks_and_waits(probe: dict[str, Any]) -> None:
    row = probe["live"]
    assert row.count("data-clock-start") == 2 and "st-running" in row
    assert "Not run" not in row and "st-waiting" in row
    # No instance yet: the job id names the run.
    assert 'data-run="j3" data-instance=""' in row


def test_empty_loading_and_older_runs(probe: dict[str, Any]) -> None:
    assert "Not run yet." in probe["empty"] and "Reading" in probe["loading"]
    assert "data-past-more" in probe["more"] and "data-past-more" not in probe["last"]
    assert probe["six"] == [5, True] and probe["two"] == [2, False]
    assert probe["asked"] == [
        "/api/v1/workflow-runs?workflow=a%2Fb&limit=6",
        "/api/v1/atlas/runs/p?limit=6",
    ]


def test_live_jobs_replace_their_saved_row(probe: dict[str, Any]) -> None:
    """A job queued when it was read and running now is one row, newest first."""
    assert probe["merged"] == [["c", "queued"], ["a", "running"], ["b", "done"]]


def test_a_pipeline_row_counts_its_tables(probe: dict[str, Any]) -> None:
    assert 'href="/runs/i9"' in probe["pipe"] and "2m00s" in probe["pipe"]
    assert "3 of 12 tables, 1 failed" in probe["pipe"]
    assert "<a " not in probe["queued"]


def test_an_open_line_is_read_again_only_on_a_change(probe: dict[str, Any]) -> None:
    assert probe["sig"] == [True, False]
