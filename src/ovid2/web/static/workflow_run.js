/*
 * One run of a workflow — /workflows/<name>/runs/<run_id>.
 *
 * Draws the run's frozen definition read-only, every step coloured by its
 * state, and one row per step below it (a copy of the row in the page's
 * <template>). While the run is active both follow
 * GET /api/v1/workflow-runs/<id>, read every 2.5 s. Cancel, undo and Rerun
 * call the JSON API. Words, dates and lengths of time: Ovid2Words.
 */
import {
  PanZoom, bounds, drawGraph, layout, measure, mountCanvas, whenFontsReady,
} from "/static/workflow_graph.js";
import { summarise } from "/static/workflow_conditions.js";

const root = document.getElementById("wf-run");
const words = window.Ovid2Words;
const NAME = root.dataset.name;
const RUN_ID = root.dataset.runId;
const CAN_RUN = root.dataset.canRun === "true";
// The clock counts from the server's times, so it uses the server's clock.
const SKEW_MS = Number(root.dataset.serverNow) - Date.now() || 0;
const catalog = JSON.parse(document.getElementById("wf-catalog").textContent || "{}");
const PIPES = Object.fromEntries((catalog.pipelines || []).map((p) => [p.name, p]));
const CONDS = catalog.conditions || {};
const ACTIVE = new Set(["running", "stopping", "rolling_back", "finishing"]);
const OVER = new Set(["done", "failed", "cancelled", "skipped", "rolled_back", "rollback_failed"]);
const UNDO = {
  drop: "Removing the new tables.",
  restore: "Putting the overwritten tables back.",
  "drop-backup": "Removing the backup.",
  "nothing to undo": "Nothing to undo.",
};

let run = JSON.parse(document.getElementById("wf-run-initial").textContent || "{}");
const $ = (sel) => root.querySelector(sel);

const svg = $("[data-wf-canvas]");
const { layer, graph } = mountCanvas(svg);
const pz = new PanZoom(svg, layer);

function edgeLabel(e) {
  const on = e.on || "success";
  if (on === "failure") return { text: e.label || "on fail", cls: "is-failure", title: "Runs when the step fails" };
  if (on === "always") return { text: e.label || "always", cls: "is-always", title: "" };
  if (on === "otherwise") return { text: e.label || "else", cls: "is-otherwise", title: "Runs when no other branch matched" };
  if (e.when) return { text: e.label || "if", cls: "is-cond", title: summarise(e.when, CONDS) };
  return null;
}

function model() {
  const d = run.definition || { steps: [], edges: [], trigger: { type: run.trigger } };
  return { steps: d.steps || [], edges: d.edges || [], trigger: d.trigger || { type: run.trigger } };
}

function stepRun(id) {
  return (run.steps || []).find((s) => s.step_id === id) || {};
}

function stepName(id) {
  const def = model().steps.find((s) => s.id === id);
  return def ? def.label || def.pipeline : id;
}

/* What the graph shows for each step / link (also what sizes them). */
function graphCtx() {
  return {
    pipelines: PIPES,
    edgeLabel,
    resolveIO: (s) => {
      const r = stepRun(s.id);
      const p = PIPES[s.pipeline] || {};
      return {
        input: r.input_address || (s.overrides || {}).input_address || p.input_address || "",
        output: r.output_address || (s.overrides || {}).output_address || p.output_address || "",
        inputFrom: null,
      };
    },
  };
}

/* The run's graph, its sizes (every step as wide as its text) and its box. */
function plan() {
  const m = model();
  const ctx = graphCtx();
  const sizes = measure(m, ctx);
  const pos = layout(m.steps, m.edges, sizes);
  return { m, ctx, sizes, pos, box: bounds(m.steps, m.edges, pos, sizes) };
}

function draw() {
  const { m, ctx, sizes, pos, box } = plan();
  const status = Object.fromEntries((run.steps || []).map((s) => [s.step_id, s.status]));
  const decisions = Object.fromEntries((run.edges || []).map((d) => [`${d.from}\u2192${d.to}`, d]));
  drawGraph(graph, m, pos, Object.assign(ctx, { status, decisions, sizes }));
  // The canvas is as large as the graph; the stage scrolls when it is larger.
  const first = !pz.box;
  pz.setContent(box);
  // One that is only a little too wide opens smaller, so every step shows.
  const room = (pz.scroller.clientWidth - 2 * pz.pad) / box.w;
  if (first && room < 1 && room >= 0.7) pz.fit(box);
}

/* The step's flow as in every list: input → engine → output. */
function fillFlow(row, step) {
  const def = model().steps.find((s) => s.id === step.step_id) || {};
  const io = graphCtx().resolveIO({ ...def, id: step.step_id });
  const pipe = PIPES[step.pipeline] || {};
  const sides = row.querySelectorAll(".pg-flowline-side");
  sides[0].textContent = io.input || "chosen when it starts";
  sides[1].textContent = (def.overrides || {}).engine || pipe.engine || "default engine";
  sides[2].textContent = io.output || "chosen when it starts";
}

/* What happened after a step, when not every link simply held. */
function branches(stepId) {
  const out = (run.edges || []).filter((d) => d.from === stepId);
  if (out.every((d) => d.taken && /^on (success|always)$/.test(d.reason))) return "";
  const list = (taken) => out.filter((d) => d.taken === taken).map((d) => `${stepName(d.to)} (${d.reason})`).join(", ");
  const next = list(true), not = list(false);
  return [next && `Next: ${next}.`, not && `Not taken: ${not}.`].filter(Boolean).join(" ");
}

function sentence(text) {
  const t = String(text || "").trim();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? "" : ".") : "";
}

function fillNote(row, step) {
  const note = row.querySelector(".pg-row-note");
  const saved = (step.pre_existing_tables || []).length;
  const parts = [
    sentence(step.error),
    sentence(step.reason),
    saved ? `Backed up ${words.plural(saved, "table")} it overwrites.` : "",
    UNDO[step.rollback_action] || sentence(step.rollback_action),
    branches(step.step_id),
  ].filter(Boolean);
  note.hidden = !parts.length;
  note.classList.toggle("is-error", Boolean(step.error));
  note.textContent = parts.join(" ");
}

function stepRow(step) {
  const row = root.querySelector("template[data-step-row]").content.firstElementChild.cloneNode(true);
  const name = row.querySelector(".pg-row-name");
  row.dataset.step = step.step_id;
  name.textContent = stepName(step.step_id);
  if (step.instance_id) name.href = `/runs/${encodeURIComponent(step.instance_id)}`;
  else name.removeAttribute("href");
  fillFlow(row, step);
  fillNote(row, step);
  const began = step.started_at ? words.when(step.started_at) : "";
  const took = step.started_at && step.ended_at
    ? words.duration((Date.parse(step.ended_at) - Date.parse(step.started_at)) / 1000) : "";
  row.querySelector(".pg-row-meta").textContent = [began, took].filter(Boolean).join(", ");
  words.paintStatus(row.querySelector("[data-status]"), step.status);
  return row;
}

function clock() {
  const began = Date.parse(run.started_at || run.created_at);
  const end = run.ended_at ? Date.parse(run.ended_at) : Date.now() + SKEW_MS;
  $("[data-run-elapsed]").textContent = words.duration(Math.max(0, end - began) / 1000);
}

function render() {
  words.paintStatus($("[data-run-status]"), run.status);
  const err = $("[data-run-error]");
  err.hidden = !run.error;
  err.textContent = sentence(run.error);
  const order = model().steps.map((s) => s.id);
  const steps = [...(run.steps || [])].sort((a, b) => order.indexOf(a.step_id) - order.indexOf(b.step_id));
  $("[data-run-steps]").replaceChildren(...steps.map(stepRow));
  $("[data-run-progress]").textContent = ACTIVE.has(run.status)
    ? `${steps.filter((s) => OVER.has(s.status)).length} of ${steps.length}` : steps.length;
  clock();
  if (CAN_RUN) {
    $("[data-run-act=cancel]").hidden = !ACTIVE.has(run.status) || run.status === "rolling_back";
    $("[data-run-act=rollback]").hidden = run.status !== "rollback_failed";
    $("[data-run-act=rerun]").hidden = ACTIVE.has(run.status);
  }
}

async function call(method, path) {
  const r = await fetch(`/api/v1${path}`, {
    method, credentials: "same-origin", headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: method === "GET" ? undefined : "{}",
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || r.statusText);
  return data;
}

async function poll() {
  try {
    const before = JSON.stringify(run);
    run = await call("GET", `/workflow-runs/${encodeURIComponent(RUN_ID)}`);
    if (JSON.stringify(run) !== before) { draw(); render(); }
  } catch (_e) { /* keep last state */ }
  if (ACTIVE.has(run.status)) window.setTimeout(poll, 2500);
}

root.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-run-act],[data-wf-act]");
  if (!b) return;
  try {
    if (b.dataset.wfAct === "fit") {
      pz.fit(plan().box);
      return;
    }
    const act = b.dataset.runAct;
    if (act === "cancel") {
      if (!window.confirm("Cancel this run? The finished steps are undone.")) return;
      run = await call("POST", `/workflow-runs/${encodeURIComponent(RUN_ID)}/cancel`);
    } else if (act === "rollback") {
      run = await call("POST", `/workflow-runs/${encodeURIComponent(RUN_ID)}/rollback`);
    } else if (act === "rerun") {
      const r = await call("POST", `/workflows/${encodeURIComponent(NAME)}/run`);
      window.location.assign(`/workflows/${encodeURIComponent(NAME)}/runs/${encodeURIComponent(r.run_id)}`);
      return;
    }
    draw();
    render();
    window.setTimeout(poll, 1000);
  } catch (err) {
    const e = $("[data-run-error]");
    e.hidden = false;
    e.textContent = err.message;
  }
});

draw();
// Web fonts that arrive late change every text width: measure and draw again.
whenFontsReady(() => { draw(); pz.centre(); });
render();
if (ACTIVE.has(run.status)) {
  window.setTimeout(poll, 1500);
  const tick = window.setInterval(() => {
    if (ACTIVE.has(run.status)) clock();
    else window.clearInterval(tick);
  }, 1000);
}
