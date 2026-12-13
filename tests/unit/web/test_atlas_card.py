"""Navigator pipeline line (2026-11-28): the pure models and the dark palette.

``static/atlas/beam.js`` and ``static/atlas/picker.js`` are pure, so they
run under node / bun: run kind → shape, engine type → fill variable,
per-run / missing locations, the layer toggles, the linear-chain fusing
of workflow lanes, the trigger chip, which wires flow (both ends active)
and what the location picker lets you choose (a warehouse: only
DATABASE/SCHEMA). The token test parses the palette from ``ovid2.css`` and
checks WCAG AA (4.5:1); the navigator is always dark (no light palette).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static"
_CSS = _STATIC / "ovid2.css"

_PROBE = r"""
import * as B from "__BEAM__";
import * as P from "__PICKER__";
const byId = new Map([
  ["address:raw", { id: "address:raw", name: "raw", label: "raw/demo", meta: { connection: "lake", type: "s3" } }],
  ["address:cdm", { id: "address:cdm", name: "cdm", label: "cdm/demo", meta: { connection: "lake", type: "s3" } }],
  ["address:omop", { id: "address:omop", name: "omop", label: "omop/demo", meta: { connection: "lake", type: "disc" } }],
  ["address:gone", { id: "address:gone", name: "gone", label: "gone", meta: { missing: true } }],
]);
const beam = (i, o) => ({ input: i ? ["address:" + i] : [], output: o ? ["address:" + o] : [], engine: [], package: [] });
const lane = (steps, edges, beams) => ({ steps: steps.map((id) => ({ id })), edges, beams });
const L = (s) => new Set(s);
console.log(JSON.stringify({
  shapes: Object.fromEntries(["etl", "analysis", "dq_checks", "health", "copy", "move", "export", "ETL", "nope", ""].map((k) => [k, B.shapeFor(k)])),
  fills: Object.fromEntries(["duckdb", "pyspark", "snowpark", "databricks_spark", "spark_connect", ""].map((k) => [k, B.engineFillVar(k)])),
  perrun: B.locationModel([], byId, "output"),
  ok: B.locationModel(["address:raw"], byId, "input"),
  missing: B.locationModel(["address:gone"], byId, "input"),
  unknownId: B.locationModel(["address:nowhere"], byId, "input"),
  icons: ["s3", "disc", "snowflake", "postgres", "weird"].map(B.storageIcon),
  visAll: B.beamVisibility(L(["algorithm", "compute", "storage"])),
  visNoCmp: B.beamVisibility(L(["algorithm", "storage"])),
  visNoAlg: B.beamVisibility(L(["compute", "storage"])),
  visStorage: B.beamVisibility(L(["storage"])),
  label: B.beamLabel({ kindLabel: "ETL", pkg: "example_pcornet", engine: "duckdb",
    input: B.locationModel(["address:raw"], byId), output: B.locationModel(["address:cdm"], byId) }),
  fused: B.chainSegments(lane(["a", "b"], [{ from: "a", to: "b", type: "data", on: "success" }],
    { a: beam("cdm", "omop"), b: beam("omop", "cdm") })),
  after: B.chainSegments(lane(["a", "b"], [{ from: "a", to: "b", type: "after", on: "success" }],
    { a: beam("cdm", "omop"), b: beam("omop", "cdm") })),
  differ: B.chainSegments(lane(["a", "b"], [{ from: "a", to: "b", type: "data", on: "success" }],
    { a: beam("raw", "cdm"), b: beam("omop", "cdm") })),
  noEdges: B.chainSegments(lane(["a", "b", "c"], [], { a: beam("raw", "cdm"), b: beam("cdm", "omop"), c: beam() })),
  reordered: B.chainSegments(lane(["b", "a"], [{ from: "a", to: "b", type: "data", on: "success" }],
    { a: beam("raw", "cdm"), b: beam("cdm", "omop") })),
  branch: B.chainSegments(lane(["a", "b", "c"], [{ from: "a", to: "b" }, { from: "a", to: "c" }], {})),
  failure: B.chainSegments(lane(["a", "b"], [{ from: "a", to: "b", type: "data", on: "failure" }], {})),
  dupStep: B.chainSegments(lane(["a", "a"], [], {})),
  stage: ["running", "completed", "failed", "pending", undefined].map((s) => B.stageState(s, false)).concat([B.stageState("running", true)]),
  summary: [
    B.workflowSummary({ steps: [1, 2, 3], trigger: "cron", last_run_status: "done" }),
    B.workflowSummary({ steps: [1], trigger: "manual" }),
    B.workflowSummary({ steps: [1, 2], trigger: "cron", enabled: false, last_run_status: "failed" }),
  ],
  boxLabel: B.stepBoxLabel({ kindLabel: "ETL", stepId: "load", engine: "duckdb" }),
  stepSt: [
    B.stepStatus("load", { steps: [{ id: "load", status: "running" }] }, "idle"),
    B.stepStatus("load", { steps: [{ id: "load", status: "waiting" }] }, "idle"),
    B.stepStatus("load", { steps: [{ id: "load", status: "succeeded" }] }, "idle"),
    B.stepStatus("load", { steps: [{ id: "load", status: "rollback_failed" }] }, "idle"),
    B.stepStatus("load", null, "paused"),
    B.stepStatus("load", null, undefined),
    B.stepStatus("load", { steps: [{ id: "load", status: "zzz" }] }, "idle"),
    B.stepStatus("load", { steps: [{ id: "load", status: "skipped" }] }, "done"),
  ],
  runSt: [B.runStatus({ status: "rolling_back" }), B.runStatus({ status: "succeeded" }), B.runStatus(null)],
  trig: [
    B.triggerModel({ trigger: "manual" }),
    B.triggerModel({ trigger: "cron", trigger_detail: { cron: "0 3 * * *" }, next_fire_at: "T", enabled: true }, (x) => "at " + x),
    B.triggerModel({ trigger: "interval", trigger_detail: { interval_minutes: 15 }, enabled: false, next_fire_at: "T" }),
    B.triggerModel({ trigger: "watch" }),
    B.triggerModel({ trigger: "bogus" }),
  ],
  act: (() => {
    const a = B.activeSets([
      { status: "running", config: "p1", input_address: "in1", output_address: "out1" },
      { status: "running", config: "p2", input_address: "in2", output_address: "out2", pause_requested: true },
      { status: "queued", config: "p3", input_address: "in3", output_address: "out3" },
      { status: "done", config: "p4", input_address: "in4", output_address: "out4" },
    ]);
    const cfg = (n) => ({ kind: "config", name: n });
    const adr = (n) => ({ kind: "address", name: n });
    return {
      configs: [...a.configs], addresses: [...a.addresses].sort(),
      flowIn: B.wireFlows(adr("in1"), cfg("p1"), a),
      flowOut: B.wireFlows(cfg("p1"), adr("out1"), a),
      trigger: B.wireFlows({ kind: "trigger", config: "p1" }, adr("in1"), a),
      perrun: B.wireFlows(cfg("p1"), { kind: "perrun", config: "p1" }, a),
      paused: B.wireFlows(adr("in2"), cfg("p2"), a),
      queued: B.wireFlows(adr("in3"), cfg("p3"), a),
      oneEndIdle: B.wireFlows(cfg("p1"), adr("other"), a),
      sharedOut: B.wireFlows(adr("out1"), cfg("p9"), a),
    };
  })(),
  pick: {
    schemaDb: P.entryRole("schema", { kind: "dir" }, 0),
    schemaSchema: P.entryRole("schema", { kind: "dir" }, 1),
    schemaDeep: P.entryRole("schema", { kind: "dir" }, 2),
    schemaTable: P.entryRole("schema", { kind: "table" }, 2),
    folderDir: P.entryRole("folder", { kind: "dir" }, 3),
    folderFile: P.entryRole("folder", { kind: "file" }, 0),
    fileFile: P.entryRole("file", { kind: "file" }, 1),
    fileDir: P.entryRole("file", { kind: "dir" }, 0),
    roots: ["schema", "folder", "file"].map(P.rootPickable),
  },
}));
"""


def _bun_or_node() -> str | None:
    for name in ("node", "bun"):
        exe = shutil.which(name)
        if exe:
            return exe
    bun = Path.home() / ".bun" / "bin" / "bun"
    return str(bun) if bun.exists() else None


@pytest.fixture(scope="module")
def probe(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    exe = _bun_or_node()
    if exe is None:
        pytest.skip("no node / bun to run static/atlas/beam.js")
    path = tmp_path_factory.mktemp("beam") / "probe.mjs"
    stub = tmp_path_factory.mktemp("stub")
    # picker.js imports the browser helpers by absolute URL; give it stubs.
    (stub / "util.js").write_text(
        "export const api = () => null; export const esc = (s) => s;"
        " export const enc = encodeURIComponent;\n"
    )
    (stub / "logos.js").write_text(
        "export const logoSvg = () => ''; export const logoForType = (t) => t;\n"
    )
    picker = (_STATIC / "atlas" / "picker.js").read_text(encoding="utf-8")
    picker = picker.replace('"/static/atlas/util.js"', '"' + (stub / "util.js").as_uri() + '"')
    picker = picker.replace('"/static/logos.js"', '"' + (stub / "logos.js").as_uri() + '"')
    (stub / "picker.mjs").write_text(picker)
    path.write_text(
        _PROBE.replace("__BEAM__", (_STATIC / "atlas" / "beam.js").as_uri()).replace(
            "__PICKER__", (stub / "picker.mjs").as_uri()
        )
    )
    out = subprocess.run([exe, str(path)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


def test_run_kind_picks_the_box_shape(probe: dict[str, Any]) -> None:
    """Every run kind has its own shape; an unknown kind is a plain box."""
    assert probe["shapes"] == {
        "etl": "hex",
        "analysis": "stadium",
        "dq_checks": "report",
        "health": "octagon",
        "copy": "double",
        "move": "arrow",
        "export": "chevron",
        "ETL": "hex",
        "nope": "box",
        "": "box",
    }


def test_engine_type_picks_the_fill(probe: dict[str, Any]) -> None:
    """The box fill is the engine type's variable; unknown / missing → grey."""
    assert probe["fills"] == {
        "duckdb": "var(--atl-e-duckdb)",
        "pyspark": "var(--atl-e-pyspark)",
        "snowpark": "var(--atl-e-snowpark)",
        "databricks_spark": "var(--atl-e-databricks)",
        "spark_connect": "var(--atl-e-none)",
        "": "var(--atl-e-none)",
    }


def test_locations_per_run_and_missing(probe: dict[str, Any]) -> None:
    """Empty = "per run" (no node to open); missing = dimmed, unknown icon."""
    assert probe["perrun"]["state"] == "perrun" and probe["perrun"]["id"] is None
    assert probe["perrun"]["text"] == "at run time"
    ok = probe["ok"]
    assert (ok["state"], ok["account"], ok["path"], ok["icon"], ok["text"]) == (
        "ok",
        "lake",
        "raw/demo",
        "bucket",
        "lake:raw/demo",
    )
    assert probe["missing"]["state"] == "missing" and probe["missing"]["icon"] == "unknown"
    assert probe["missing"]["id"] == "address:gone"
    assert probe["unknownId"]["state"] == "missing" and probe["unknownId"]["id"] is None
    assert probe["icons"] == ["bucket", "folder", "snowflake", "table", "unknown"]


@pytest.mark.unit
def test_layer_toggles_hide_beam_parts(probe: dict[str, Any]) -> None:
    """Storage off hides the ends; compute off drops the fill; algorithms
    off drops the shape (the box stays as an engine pill while compute is
    on); with algorithms and compute both off the box is gone."""
    assert probe["visAll"] == {"storage": True, "box": True, "shape": True, "fill": True}
    assert probe["visNoCmp"] == {"storage": True, "box": True, "shape": True, "fill": False}
    assert probe["visNoAlg"] == {"storage": True, "box": True, "shape": False, "fill": True}
    assert probe["visStorage"] == {"storage": True, "box": False, "shape": False, "fill": False}
    assert probe["label"] == "ETL example_pcornet on duckdb, from lake:raw/demo to lake:cdm/demo"


def test_workflow_chain_fuses_shared_locations(probe: dict[str, Any]) -> None:
    """One cap per location: N's output == N+1's input fuses; else a gap."""
    assert probe["fused"] == {
        "order": ["a", "b"],
        "joints": [{"kind": "fused", "address": "address:omop"}],
    }
    assert probe["after"]["joints"] == [{"kind": "gap", "label": "after"}]
    assert probe["differ"]["joints"] == [{"kind": "gap", "label": "data"}]
    # No links: step order, every joint a gap (nothing passes data).
    assert probe["noEdges"]["order"] == ["a", "b", "c"]
    assert [j["kind"] for j in probe["noEdges"]["joints"]] == ["gap", "gap"]
    # The run order comes from the links, not the listing.
    assert probe["reordered"]["order"] == ["a", "b"]
    assert probe["reordered"]["joints"][0]["kind"] == "fused"
    # Branching, failure branches and duplicate ids keep the DAG layout.
    assert probe["branch"] is None and probe["failure"] is None and probe["dupStep"] is None


def test_workflow_head_summary(probe: dict[str, Any]) -> None:
    """The head panel's second line: steps · trigger · last <glyph> status."""
    assert probe["summary"] == [
        "3 steps · cron · last ✓ done",
        "1 step · manual",
        "2 steps · cron · disabled · last ✗ failed",
    ]


def test_step_box_carries_the_engine_in_its_name(probe: dict[str, Any]) -> None:
    """A chain step's box reads "KIND step_id"; the engine is in aria/title."""
    b = probe["boxLabel"]
    assert (b["kind"], b["name"]) == ("ETL", "load")
    assert b["aria"] == "step load · ETL · engine duckdb"
    assert b["title"].startswith(b["aria"]) and "Alt-click" in b["title"]


def test_step_and_run_status_mapping(probe: dict[str, Any]) -> None:
    """Runner step / run statuses map onto the card statuses (closed set)."""
    # A step that has not started is "waiting" (drawn inactive), never "queued".
    assert probe["stepSt"] == [
        "running",
        "waiting",
        "done",
        "failed",
        "paused",
        "idle",
        "idle",
        "skipped",
    ]
    assert probe["runSt"] == ["running", "idle", "idle"]


def test_stage_dot_states(probe: dict[str, Any]) -> None:
    assert probe["stage"] == ["run", "done", "failed", "pending", "pending", "paused"]


def test_trigger_chip_model(probe: dict[str, Any]) -> None:
    """The trigger at the left of a line: type, schedule text, next fire, off."""
    manual, cron, interval, watch, bogus = probe["trig"]
    assert (manual["type"], manual["icon"], manual["text"], manual["next"]) == (
        "manual",
        "hand",
        "manual",
        "",
    )
    assert (cron["text"], cron["next"], cron["off"]) == ("cron 0 3 * * *", "at T", False)
    assert "next at T" in cron["title"]
    # A disabled trigger never advertises a next fire time.
    assert (interval["text"], interval["off"], interval["next"]) == ("every 15m", True, "")
    assert watch["icon"] == "eye" and bogus["type"] == "manual"


def test_wires_flow_only_between_active_ends(probe: dict[str, Any]) -> None:
    """A running (not pausing) job activates its config and both addresses;
    a wire flows only when both of its ends are active."""
    a = probe["act"]
    assert a["configs"] == ["p1"] and a["addresses"] == ["in1", "out1"]
    assert a["flowIn"] and a["flowOut"] and a["trigger"] and a["perrun"]
    assert not a["paused"] and not a["queued"] and not a["oneEndIdle"]
    # An active location does not make an idle pipeline's wire flow.
    assert not a["sharedOut"]


def test_picker_offers_only_valid_locations(probe: dict[str, Any]) -> None:
    """Warehouses: a database only opens, a schema is the only pick, tables and
    deeper levels are hidden. Folder stores: any folder (root included), no
    files. File stores (Access): a file, folders only open."""
    p = probe["pick"]
    assert (p["schemaDb"], p["schemaSchema"], p["schemaDeep"], p["schemaTable"]) == (
        "open",
        "pick",
        "hide",
        "hide",
    )
    assert (p["folderDir"], p["folderFile"]) == ("open+pick", "hide")
    assert (p["fileFile"], p["fileDir"]) == ("pick", "open")
    assert p["roots"] == [False, True, False]


# ---------------------------------------------------------------------------
# Tokens: the (only, dark) palette meets WCAG AA
# ---------------------------------------------------------------------------


def _block(css: str, marker: str) -> dict[str, str]:
    start = css.index(marker)
    body = css[css.index("{", start) + 1 : css.index("}", start)]
    return dict(re.findall(r"--atl-([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", body))


def _lum(h: str) -> float:
    c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


_TEXT = [
    "text",
    "text-dim",
    "text-mute",
    "l-alg",
    "l-cmp",
    "l-sto",
    "clock",
    "trig",
    "st-idle",
    "st-queued",
    "st-running",
    "st-paused",
    "st-done",
    "st-failed",
    "st-cancelled",
]
_SURFACES = ("surface-0", "surface-1", "surface-2", "surface-3")
_FILLS = ("e-duckdb", "e-pyspark", "e-snowpark", "e-databricks", "e-none")


def test_token_pairs_meet_wcag_aa() -> None:
    """Every text colour on every surface, and on-eng on every engine fill."""
    tok = _block(_CSS.read_text(encoding="utf-8"), "/* Navigator design tokens")
    for key in (*_TEXT, *_SURFACES, *_FILLS, "on-eng"):
        assert key in tok, f"--atl-{key} missing"
    bad = [
        (fg, bg, round(_ratio(tok[fg], tok[bg]), 2))
        for fg in _TEXT
        for bg in _SURFACES
        if _ratio(tok[fg], tok[bg]) < 4.5
    ]
    bad += [
        ("on-eng", f, round(_ratio(tok["on-eng"], tok[f]), 2))
        for f in _FILLS
        if _ratio(tok["on-eng"], tok[f]) < 4.5
    ]
    assert not bad, f"palette below 4.5:1: {bad}"


def test_pipeline_slab_text_meets_wcag_aa() -> None:
    """Every text colour stays >= 4.5:1 on both stops of the blue pipeline slab.

    Inside ``.atl-body`` the dimmest tokens are re-pointed to the
    ``--atl-pipe-*`` lifts, so check the colours as the box renders them.
    """
    css = _CSS.read_text(encoding="utf-8")
    tok = _block(css, "/* Navigator design tokens")
    body = css[css.index("\n.atl-body {") :]
    body = body[: body.index("}")]
    for key in ("text-mute", "st-idle", "trig"):
        assert f"--atl-{key}: var(--atl-pipe-" in body, f".atl-body must lift --atl-{key}"
    seen = {
        **tok,
        "text-mute": tok["pipe-mute"],
        "st-idle": tok["pipe-mute"],
        "trig": tok["pipe-trig"],
    }
    bad = [
        (fg, bg, round(_ratio(seen[fg], tok[bg]), 2))
        for fg in _TEXT
        for bg in ("pipe-top", "pipe-bot")
        if _ratio(seen[fg], tok[bg]) < 4.5
    ]
    assert not bad, f"pipeline slab below 4.5:1: {bad}"


def test_navigator_is_always_dark() -> None:
    """No light palette: no theme selector re-declares the --atl-* surfaces,
    and the app tokens are re-pointed at the dark palette inside the page."""
    css = _CSS.read_text(encoding="utf-8")
    start = css.index("Pipeline navigator (/navigator)")
    block = css[start : css.index("Full screen (static/fullscreen.js)", start)]
    assert "Light / clinical palette" not in block and "t-light" not in block
    assert not re.search(r"data-theme[^{]*\{[^}]*--atl-surface-0", block)
    page = block[block.index("\n.atlas-page {\n  --bg:") :]
    page = page[: page.index("}")]
    assert "--bg: var(--atl-surface-0)" in page and "--fg: var(--atl-text)" in page
    surf = _block(css, "/* Navigator design tokens")["surface-0"]
    assert _lum(surf) < 0.02, "the board surface must be dark"


def test_reduced_motion_stops_line_animations() -> None:
    """Flowing wires, the running dots and the stage ping all stop."""
    css = _CSS.read_text(encoding="utf-8")
    start = css.index("Pipeline line (2026-11-28)")
    start = css.index("@media (prefers-reduced-motion: reduce)", start)
    rm = css[start : css.index("}\n}", start)]
    for sel in (".atl-wire", ".atl-pdot", ".atl-dot", ".atl-c-step.s-run .atl-c-sdot"):
        assert sel in rm, sel


def test_input_output_chips_meet_wcag_aa() -> None:
    """Input (teal) and output (amber) chips: their text and the board text stay >= 4.5:1."""
    tok = _block(_CSS.read_text(encoding="utf-8"), "/* Navigator design tokens")
    bad = [
        (fg, bg, round(_ratio(tok[fg], tok[bg]), 2))
        for side in ("in", "out")
        for fg in (f"{side}-text", "text")
        for bg in (f"{side}-top", f"{side}-bot")
        if _ratio(tok[fg], tok[bg]) < 4.5
    ]
    assert not bad, f"input / output chips below 4.5:1: {bad}"


def test_io_chips_two_lines_spacing_and_start_arrows() -> None:
    """Chips stack account over path, parallel steps sit apart, and every first step gets a start arrow."""
    css = _CSS.read_text(encoding="utf-8")
    assert ".atl-loc.is-input {" in css and ".atl-loc.is-output {" in css
    assert ".atl-loc.is-2l {" in css
    dag = css[css.index("\n.atl-dag {") :]
    dag = dag[: dag.index("}")]
    assert "row-gap: var(--dag-gap" in dag and "padding-left" in dag
    layout = (_STATIC / "atlas" / "layout.js").read_text(encoding="utf-8")
    assert "export const DAG_ROW_GAP = 18;" in layout
    lane = css[css.index("\n.atl-lane {") :]
    assert "var(--dag-gap, 18px) * (var(--w, 1) - 1)" in lane[: lane.index("}")]
    cards = (_STATIC / "atlas" / "cards.js").read_text(encoding="utf-8")
    assert "export function locTextHtml(" in cards and '<span class="l1">' in cards
    atlas = (_STATIC / "atlas" / "atlas.js").read_text(encoding="utf-8")
    assert "function startArrows(" in atlas
    assert '<span class="atl-wire is-trig" aria-hidden="true"></span>\' : ""' not in atlas
