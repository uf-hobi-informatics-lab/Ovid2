/*
 * Pipeline navigator (/navigator) — the lane board.
 *
 *   lanes      one line per workflow and per pipeline (layout.js) in groups
 *              (Workflows · Pipelines · Storage accounts · Not used) with a
 *              wide gap between groups. A row has one fixed height and a line
 *              keeps its place, running or not; a long board scrolls inside
 *              the canvas only — the page never grows. A run
 *              config is one pipeline line (trigger → input → body →
 *              output, the body holding name · algorithm · engine and, on
 *              the right, clock · transport over the table count); a
 *              workflow lane starts with the workflow's trigger and lays
 *              its steps out as a chain or a DAG. Every group and lane
 *              collapses on its own (remembered per browser). Selecting a
 *              card opens it in the bottom panel.
 *   past runs  the Runs button of a line lists its past runs under it
 *              (history.js); hidden again per line, or for the whole board
 *   live       one poll of /api/v1/atlas/live; a wire flows to the right
 *              only while both of its ends are active; clocks tick for a
 *              live job and show the latest run otherwise (server time);
 *              ▶ ‖ ■ act through /api/v1/jobs
 *   dock       everything about the selection (dock.js)
 *   overlays   heat · data health · changed-since-last-success · presence
 *   magic      blast radius (shift-click), drag an engine / location onto a
 *              run config to re-bind it (checked first), replay a past run,
 *              find, ask the Steward about a selection
 *
 * Keyboard: / find · r running · c clear ·
 * p pin · 1/2/3 toggle layers · Esc clear.
 */

import { LAYERS } from "/static/atlas/kinds.js";
import { state, on, emit, persist, persistUi, toggleCollapsed, viewState, applyView, setGraph, configsUsing } from "/static/atlas/state.js";
import { buildLanes, laneConfigs, groupLanes, ROW_H, LANE_GAP, GROUP_GAP, GROUP_HEAD, DAG_ROW_GAP, WF_PAD } from "/static/atlas/layout.js";
import { cardHtml, pipelineHtml, bodyHtml, pipeStatus, stepRunView, cardStatus, jobFor, jobStatus, beamModel, locButton, locEnd, locTextHtml, statusPill, tbtn, triggerHtml, wireHtml } from "/static/atlas/cards.js";
import { activeSets, chainSegments, locationModel, beamVisibility, runStatus, stepStatus, workflowSummary, wireFlows } from "/static/atlas/beam.js";
import { initDock, show, onLive, currentNode, currentTab, openTab, chooseRun } from "/static/atlas/dock.js";
import { PAST_STEP, pastHtml, pastSignature, loadPast } from "/static/atlas/history.js";
import { $, $$, api, debounce, enc, esc, fmtClock, itemElapsed, parseTs, serverNow, setServerNow, statusWord } from "/static/atlas/util.js";

const root = document.getElementById("atlas");
const stage = $("[data-atlas-stage]", root);
const lanesEl = $("[data-atlas-lanes]", root);
const hud = $("[data-atlas-hud]", root);
const dockEl = $("[data-atlas-dock]", root);
const shell = $("[data-atlas-shell]", root);
const POLL_MS = Math.max(1500, Number(root.dataset.pollMs) || 2000);
const CLIENT_ID = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now()).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40);
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)");

state.caps = { write: root.dataset.canWrite === "true", run: root.dataset.canRun === "true", data: root.dataset.canViewData === "true" };
setServerNow(root.dataset.serverNowMs);

let presenceMode = "view";
let dragId = null;
let lanes = [];

/* ------------------------------------------------------------- render */

function workflowLive(name) {
  return (state.live.workflow_runs || []).some((r) => r.workflow === name);
}

const LIVE = new Set(["running", "queued", "paused"]);

function laneLive(lane) {
  if (lane.kind === "workflow" && workflowLive(lane.label)) return true;
  return laneConfigs(lane).some((c) => LIVE.has(cardStatus(state.byId.get(c) || {})));
}

function card(id, density) {
  const n = state.byId.get(id);
  if (!n) return "";
  const st = cardStatus(n);
  const cls = "atl-card is-" + n.kind + " layer-" + n.layer +
    (state.pinned.has(id) ? " is-pinned" : "") + (state.selected === id ? " is-selected" : "") +
    (st ? " st-" + st : "") + (n.meta && (n.meta.missing || n.meta.unused) ? " is-dim" : "");
  const drag = state.caps.write && (n.kind === "engine" || n.kind === "address") ? ' draggable="true"' : "";
  return '<article class="' + cls + '" data-id="' + esc(id) + '" tabindex="0" role="button" aria-label="' + esc(n.kind + " " + n.name) + '"' + drag + ">" + cardHtml(n, density) + "</article>";
}

/*
 * One pipeline line (a run config): trigger → input → body → output.
 * ``beam`` is the config's (or the workflow step's) beam; ``opts`` =
 * {step, label, badges, wide, noTrigger, collapsed}.
 */
function pipeCard(id, beam, density, opts = {}) {
  const n = state.byId.get(id);
  if (!n) return "";
  const st = (opts.wfStatus ? stepRunView(n, opts.wfStatus).st : pipeStatus(n)) || "idle";
  const cls = "atl-card atl-pipe is-config d-" + density + " st-" + st + (opts.wide ? " is-wide" : "") +
    (state.pinned.has(id) ? " is-pinned" : "") + (state.selected === id ? " is-selected" : "");
  return '<article class="' + cls + '" data-id="' + esc(id) + '"' + (opts.step ? ' data-step="' + esc(opts.step) + '"' : "") +
    (opts.style ? ' style="' + opts.style + '"' : "") +
    ' tabindex="0" role="button" aria-label="' + esc("pipeline " + n.name) + '">' + pipelineHtml(n, beam, density, opts) + "</article>";
}

const ON_MARK = { failure: "✗", always: "∀", otherwise: "else" };

/* A step's display label (the step id when it differs from the config). */
function stepLabel(s) {
  const n = state.byId.get(s.config);
  const label = s.label || (n && s.id !== n.name && s.id !== s.config ? s.id : "");
  return label && n ? label : "";
}

/* The live workflow run of ``name`` (if any). */
function workflowRun(name) {
  return (state.live.workflow_runs || []).find((r) => r.workflow === name) || null;
}

/*
 * Each step's status in a workflow lane's live run (``{stepId: status}``),
 * or null when the workflow is not running: steps not started yet then
 * draw as waiting instead of their config's previous run.
 */
function laneStepStatus(lane) {
  const wf = state.byId.get(lane.head);
  const run = wf ? workflowRun(wf.name) : null;
  if (!run) return null;
  return Object.fromEntries(lane.steps.map((s) => [s.id, stepStatus(s.id, run, null)]));
}

/*
 * A linear workflow's chain: the workflow's trigger, then each step as a
 * two-line pipeline rectangle. A shared output → input is one joint
 * location printed once between the two steps; no shared data is the
 * step's own output, a dotted "after" gap, then the next step's input.
 * Every wire flows only while both of its ends are active.
 */
function chainBody(lane, seg) {
  const byStep = new Map(lane.steps.map((s) => [s.id, s]));
  const vis = beamVisibility(state.layers);
  const wf = state.byId.get(lane.head);
  const loc = (role, ids, s) => locButton(role, locationModel(ids, state.byId, role), { short: true, step: s.id, config: s.config });
  const cfgEnd = (s) => ({ kind: "config", name: (state.byId.get(s.config) || { name: "" }).name });
  const wfSt = laneStepStatus(lane);
  let html = wf ? triggerHtml(wf.meta, wf.id) : "";
  let prev = null;
  seg.order.forEach((sid, i) => {
    const s = byStep.get(sid);
    const n = state.byId.get(s.config);
    const beam = lane.beams[s.id];
    const b = beamModel(n, beam);
    const me = cfgEnd(s);
    const fusedIn = i > 0 && seg.joints[i - 1].kind === "fused";
    if (i === 0) prev = { kind: "trigger", config: me.name };
    if (vis.storage && !fusedIn) {
      const inEnd = locEnd(b.input, me.name);
      html += wireHtml(prev, inEnd, i === 0 ? "is-trig" : "") + loc("input", beam.input, s);
      prev = inEnd;
    }
    html += wireHtml(prev, me) + bodyHtml(n, beam, "normal", { step: s.id, label: s.label || (s.id !== n.name ? s.id : ""), wfStatus: wfSt ? wfSt[s.id] : null });
    prev = me;
    if (i < seg.joints.length) {
      const j = seg.joints[i];
      const next = byStep.get(seg.order[i + 1]);
      if (j.kind === "fused" && vis.storage) {
        const lm = locationModel([j.address], state.byId, "location");
        const end = locEnd(lm, me.name);
        const lt = locTextHtml(lm);
        const text = lt.html, two = lt.twoLine ? " is-2l" : "";
        const title = "output of " + sid + " → input of " + seg.order[i + 1] + " · " + lm.text;
        html += wireHtml(me, end, "to") + (lm.id ? '<button type="button" class="atl-loc atl-jn-l is-ok' + two + '" data-assistant-control="select-part" data-assistant-item="' + esc(lm.id) + '" data-part-id="' + esc(lm.id) + '" data-role="input" data-step="' + esc(next.id) + '" data-config="' + esc(next.config) + '"' +
            (state.caps.write ? ' draggable="true" data-drag-id="' + esc(lm.id) + '"' : "") + ' title="' + esc(title) + '">' + text + "</button>"
            : '<span class="atl-loc atl-jn-l' + two + '" title="' + esc(title) + '">' + text + "</span>");
        prev = end;
      } else if (j.kind === "fused") {
        prev = me;
      } else {
        if (vis.storage) html += wireHtml(me, locEnd(b.output, me.name), "to") + loc("output", beam.output, s);
        html += '<span class="atl-after" title="' + esc(sid + " then " + seg.order[i + 1] + " (" + j.label + ": no data passed)") + '">' + esc(j.label) + "</span>";
        prev = { kind: "trigger", config: cfgEnd(next).name };
      }
    } else if (vis.storage) {
      html += wireHtml(me, locEnd(b.output, me.name), "to") + loc("output", beam.output, s);
    }
  });
  return '<div class="atl-wf-chain' + (vis.fill ? "" : " no-cmp") + '" data-chain="' + esc(lane.id) + '" role="group" aria-label="' + esc("workflow " + lane.label + " steps") + '">' + html + "</div>";
}

/* A workflow lane's head panel: ⛓ name · status · ▶, then its summary. */
function workflowHead(lane, density) {
  const n = state.byId.get(lane.head);
  if (!n) return "";
  const run = workflowRun(n.name);
  const st = runStatus(run);
  const btn = state.caps.run ? tbtn("run-workflow", "play", "Run workflow " + n.name, "is-go") : "";
  return '<div class="atl-wf-head' + (state.selected === n.id ? " is-selected" : "") + (state.pinned.has(n.id) ? " is-pinned" : "") +
    '" data-id="' + esc(n.id) + '" tabindex="0" role="button" aria-label="' + esc("workflow " + n.name) + '">' +
    '<div class="atl-c-row">' + collapseBtn("lanes", lane.id, "workflow " + n.name) + '<span class="atl-c-name" title="' + esc(n.name) + '">⛓ ' + esc(n.name) + "</span>" + statusPill(st) +
    '<span class="atl-c-grow"></span>' + pastBtn(lane) + btn + "</div>" +
    (density === "compact" ? "" : '<span class="atl-wf-meta">' + esc(workflowSummary(n.meta, statusWord)) + "</span>") + "</div>";
}

/* A workflow lane body: its steps as pipeline components on the DAG grid. */
function workflowBody(lane, density) {
  if (!lane.steps.length) return '<span class="atl-empty-cell mono small">no steps</span>';
  const seg = lane.steps.length > 1 ? chainSegments(lane) : null;
  if (seg) return chainBody(lane, seg);
  const { pos, cols, halves } = lane.dag;
  const incoming = new Map();
  for (const e of lane.edges) incoming.set(e.to, (incoming.get(e.to) || 0) + 1);
  const wfSt = laneStepStatus(lane);
  const cells = lane.steps.map((s) => {
    const p = pos[s.id] || { col: 0, half: 0 };
    const label = stepLabel(s);
    const badges = s.join === "any" && (incoming.get(s.id) || 0) > 1 ? '<span class="atl-badge is-join" title="runs when any incoming link is taken">any</span>' : "";
    return pipeCard(s.config, lane.beams[s.id], density, { step: s.id, label, badges, noTrigger: true, wfStatus: wfSt ? wfSt[s.id] : null, style: "grid-column:" + (p.col + 1) + ";grid-row:" + (p.half + 1) + " / span 2" });
  }).join("");
  const wf = state.byId.get(lane.head);
  // No wire here: drawLinks fans one start arrow out to every first step.
  return '<div class="atl-wf-dagwrap">' + (wf ? triggerHtml(wf.meta, wf.id) : "") +
    '<div class="atl-dag" data-dag="' + esc(lane.id) + '" style="--cols:' + cols + ";--rows:" + (halves || 2) + '">' +
    '<svg class="atl-links" aria-hidden="true"></svg>' + cells + "</div></div>";
}

/* A collapse toggle (``kind`` = groups | lanes; state persisted per browser). */
function collapseBtn(kind, key, label) {
  const on = state.collapsed[kind].has(key);
  return '<button type="button" class="atl-fold" data-assistant-control="fold-' + esc(kind) + '" data-assistant-label="' + (kind === "groups" ? "Fold a group" : "Fold a line") + '" data-assistant-item="' + esc(key) + '" data-fold="' + esc(kind) + '" data-fold-key="' + esc(key) + '" aria-expanded="' + String(!on) + '" title="' + esc((on ? "Expand " : "Collapse ") + label) + '" aria-label="' + esc((on ? "Expand " : "Collapse ") + label) + '">' +
    '<svg viewBox="0 0 12 12" aria-hidden="true" focusable="false"><path d="M3 4.5l3 3 3-3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></button>';
}

/* What the board knows about the past runs of the open lines: lane id → {runs, more, limit, sig, busy, error}. */
const past = new Map();
const hasPast = (lane) => state.past.show && (lane.kind === "workflow" || lane.kind === "pipeline") && !state.collapsed.lanes.has(lane.id);
const pastOpen = (lane) => hasPast(lane) && state.past.open.has(lane.id);

/* The Runs button of a line: lists its past runs under it, or hides them. */
function pastBtn(lane) {
  if (!hasPast(lane)) return "";
  const on = pastOpen(lane);
  const what = (on ? "Hide" : "Show") + " the past runs of " + lane.label;
  return '<button type="button" class="atl-past-btn" data-assistant-control="line-runs" data-assistant-label="Show or hide the past runs of a line" data-assistant-item="' + esc(lane.label) + '" data-past="' + esc(lane.id) + '" aria-expanded="' + String(on) + '" title="' + esc(what) + '" aria-label="' + esc(what) + '">Runs</button>';
}

function pastBlock(lane) {
  if (!pastOpen(lane)) return "";
  const n = state.byId.get(lane.head);
  const live = lane.kind === "pipeline" && !state.replay ? state.liveByConfig.get(lane.head) : null;
  return n ? '<div class="atl-past is-' + lane.kind + '" data-past-of="' + esc(lane.id) + '" role="region" aria-label="' + esc("Past runs of " + lane.label) + '">' + pastHtml(lane.kind, n.name, past.get(lane.id), live) + "</div>" : "";
}

/* Read the runs of every open line that is new or whose runs changed. */
async function syncPast() {
  await Promise.all(lanes.filter(pastOpen).map(async (lane) => {
    const n = state.byId.get(lane.head);
    if (!n) return;
    const sig = pastSignature(lane.kind, n, laneConfigs(lane).map((c) => c.slice("config:".length)), state.live);
    const had = past.get(lane.id);
    const limit = had ? had.limit : PAST_STEP;
    if (had && (had.busy === sig + limit || (had.sig === sig && had.read === limit))) return;
    const entry = Object.assign({ runs: null, more: false, limit }, had, { busy: sig + limit });
    past.set(lane.id, entry);
    let got;
    try { got = Object.assign(await loadPast(lane.kind, n.name, limit), { error: "" }); } catch (err) { got = { error: err.message }; }
    if (past.get(lane.id) !== entry) return; // a newer read took over
    past.set(lane.id, Object.assign({}, entry, got, { sig: got.error ? "" : sig, read: limit, busy: "" }));
    if (!dragId) render();
  }));
}

function togglePast(laneId) {
  if (state.past.open.has(laneId)) state.past.open.delete(laneId); else state.past.open.add(laneId);
  persistUi();
  render();
  const b = lanesEl.querySelector('[data-past="' + CSS.escape(laneId) + '"]');
  if (b) b.focus({ preventScroll: true });
  syncPast();
}

function olderPast(laneId) {
  const p = past.get(laneId);
  if (!p) return;
  past.set(laneId, Object.assign({}, p, { limit: p.limit + PAST_STEP, busy: "" }));
  syncPast();
}

/* A step of a past run: that very run in the bottom panel, or its own page. */
async function openPastStep(el) {
  const { pastStep: config, run: key, instance } = el.dataset;
  const n = state.byId.get("config:" + config);
  if (n && await chooseRun(n, key)) select(n.id, { tab: "run" });
  else if (instance) location.assign("/runs/" + enc(instance));
  else hud.textContent = "That run is no longer listed.";
}

function laneHtml(lane, density) {
  const live = laneLive(lane);
  const folded = state.collapsed.lanes.has(lane.id);
  const style = ' style="--w:' + (folded ? 1 : lane.weight || 1) + '"';
  const open = '<section class="atl-lane is-' + lane.kind + (live ? " is-live" : "") + (folded ? " is-folded" : "") + '" data-lane="' + esc(lane.id) + '"' + style + ">";
  if (lane.kind === "pipeline") {
    return open + collapseBtn("lanes", lane.id, "pipeline " + lane.label) + pastBtn(lane) + '<div class="atl-lane-body">' + pipeCard(lane.head, lane.beam, folded ? "compact" : density, { wide: true, collapsed: folded }) + "</div></section>";
  }
  if (lane.kind === "workflow") {
    const n = state.byId.get(lane.head);
    const d = folded ? "compact" : density;
    const summary = folded && n ? '<span class="atl-wf-folded">' + esc(workflowSummary(n.meta, statusWord)) + "</span>" : "";
    // Each workflow is drawn as a bevelled key (ovid2.css .atl-slab).
    return open.replace('class="atl-lane is-workflow', 'class="atl-lane is-workflow atl-wf atl-slab d-' + d) +
      workflowHead(lane, d) + '<div class="atl-lane-body">' + (folded ? summary : workflowBody(lane, density)) + "</div></section>";
  }
  const glyph = lane.kind === "accounts" ? "◫" : "∅";
  const count = (lane.nodes || []).length + "";
  const head = '<header class="atl-lane-head">' + collapseBtn("lanes", lane.id, lane.label) +
    '<span class="atl-lane-glyph">' + glyph + "</span>" +
    '<span class="atl-lane-name mono" title="' + esc(lane.label) + '">' + esc(lane.label) + "</span>" +
    '<span class="atl-lane-count small mono">' + esc(count) + "</span></header>";
  const body = folded ? "" : '<div class="atl-pool">' + (lane.nodes || []).map((id) => card(id, "compact")).join("") + "</div>";
  return open + head + '<div class="atl-lane-body">' + body + "</div></section>";
}

function groupHead(g, first) {
  const on = state.collapsed.groups.has(g.key);
  return '<h3 class="atl-group-head mono' + (first ? " is-first" : "") + (on ? " is-folded" : "") + '" data-group="' + g.key + '">' +
    collapseBtn("groups", g.key, g.label) + esc(g.label) +
    '<span class="atl-group-count">' + g.lanes.length + "</span></h3>";
}

/* Draw each workflow's links between its pipeline components. */
function drawLinks() {
  for (const dag of $$(".atl-dag", lanesEl)) {
    const lane = laneById.get(dag.dataset.dag);
    const svg = $(".atl-links", dag);
    if (!lane || !svg) continue;
    const box = dag.getBoundingClientRect();
    svg.setAttribute("viewBox", "0 0 " + Math.max(1, box.width) + " " + Math.max(1, box.height));
    const rect = new Map();
    for (const el of $$(".atl-pipe[data-step]", dag)) {
      const r = el.getBoundingClientRect();
      rect.set(el.dataset.step, { l: r.left - box.left, r: r.right - box.left, t: r.top - box.top, b: r.bottom - box.top });
    }
    const cfgOf = new Map(lane.steps.map((s) => [s.id, s.config]));
    const wfSt = laneStepStatus(lane);
    let html = "";
    const links = lane.edges.length ? lane.edges
      : lane.steps.slice(1).map((s, i) => ({ from: lane.steps[i].id, to: s.id, type: "order", on: "success" }));
    for (const e of links) {
      const a = rect.get(e.from), b = rect.get(e.to);
      if (!a || !b) continue;
      const x1 = a.r, y1 = (a.t + a.b) / 2, x2 = b.l, y2 = (b.t + b.b) / 2;
      const back = x2 < x1 + 4;
      const dx = back ? 40 : Math.max(12, (x2 - x1) / 2);
      const d = "M" + x1 + " " + y1 + " C" + (x1 + dx) + " " + y1 + " " + (x2 - dx) + " " + y2 + " " + (x2 - 3) + " " + y2;
      const st = wfSt ? stepRunView(state.byId.get(cfgOf.get(e.from)) || { id: "", meta: {} }, wfSt[e.from]).st : cardStatus(state.byId.get(cfgOf.get(e.from)) || {});
      const cls = "atl-link is-" + e.type + " on-" + e.on + (st ? " st-" + st : "");
      html += '<path class="' + cls + '" d="' + d + '"><title>' + esc(e.from + " → " + e.to + " · " + e.type + (e.on !== "success" ? " · on " + e.on : "")) + "</title></path>";
      html += '<path class="' + cls + ' is-head" d="M' + (x2 - 7) + " " + (y2 - 4) + " L" + x2 + " " + y2 + " L" + (x2 - 7) + " " + (y2 + 4) + 'z"/>';
      if (ON_MARK[e.on]) {
        const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
        html += '<text class="atl-link-label on-' + e.on + '" x="' + mx + '" y="' + (my - 4) + '" text-anchor="middle">' + esc(ON_MARK[e.on]) + "</text>";
      }
    }
    html += startArrows(dag, box, rect, lane, links);
    svg.innerHTML = html;
  }
}

/*
 * One start arrow per first step: from the trigger (left of the DAG, at
 * its vertical centre) to each step nothing links into, so two parallel
 * inputs get two arrows instead of one wire aimed between them.
 */
function startArrows(dag, box, rect, lane, links) {
  const trig = dag.parentElement && $(".atl-trig", dag.parentElement);
  if (!trig) return "";
  const t = trig.getBoundingClientRect();
  const y0 = Math.min(box.height, Math.max(0, (t.top + t.bottom) / 2 - box.top));
  const fed = new Set(links.map((e) => e.to));
  const act = state.active || { configs: new Set(), addresses: new Set() };
  let html = "";
  for (const s of lane.steps) {
    const r = rect.get(s.id);
    if (!r || fed.has(s.id)) continue;
    const n = state.byId.get(s.config);
    const input = locationModel((lane.beams[s.id] || {}).input, state.byId, "input");
    const flows = wireFlows({ kind: "trigger", config: n ? n.name : "" }, locEnd(input, n ? n.name : ""), act);
    const x2 = r.l, y2 = (r.t + r.b) / 2, dx = Math.max(10, x2 / 2);
    const cls = "atl-link is-start" + (flows ? " is-flow" : "");
    html += '<path class="' + cls + '" d="M0 ' + y0 + " C" + dx + " " + y0 + " " + (x2 - dx) + " " + y2 + " " + (x2 - 3) + " " + y2 + '"><title>' + esc("start → " + s.id) + "</title></path>";
    html += '<path class="' + cls + ' is-head" d="M' + (x2 - 7) + " " + (y2 - 4) + " L" + x2 + " " + y2 + " L" + (x2 - 7) + " " + (y2 + 4) + 'z"/>';
  }
  return html;
}

/*
 * Every workflow head is as wide as its whole name; give them all the widest
 * one's width (``--wf-head-w``) so the chains start on one line, and every
 * workflow lane the widest lane's width (``--wf-board-w``) so each head stays
 * in view while the board scrolls sideways.
 */
function alignWorkflowHeads() {
  const widest = (sel) => Math.ceil(Math.max(0, ...$$(sel, lanesEl).map((el) => el.getBoundingClientRect().width)));
  const head = widest(".atl-wf-head");
  if (!head) return;
  root.style.setProperty("--wf-head-w", head + "px");
  root.style.setProperty("--wf-board-w", widest(".atl-lane.atl-wf") + "px");
}

let laneById = new Map();

/* The divider between two consecutive workflows. */
const WF_SEP_HTML = '<div class="atl-wf-sep" role="separator"></div>';

function render() {
  const first = captureTops();
  lanes = buildLanes(state.graph, { layers: state.layers });
  laneById = new Map(lanes.map((l) => [l.id, l]));
  const groups = groupLanes(lanes);
  root.style.setProperty("--row-h", ROW_H + "px");
  root.style.setProperty("--lane-gap", LANE_GAP + "px");
  root.style.setProperty("--dag-gap", DAG_ROW_GAP + "px");
  root.style.setProperty("--wf-pad", WF_PAD + "px");
  root.style.setProperty("--group-gap", GROUP_GAP + "px");
  root.style.setProperty("--group-head", GROUP_HEAD + "px");
  const scrollTop = lanesEl.scrollTop;
  root.style.removeProperty("--wf-head-w");
  root.style.removeProperty("--wf-board-w");
  lanesEl.innerHTML = lanes.length
    ? groups.map((g, i) => groupHead(g, i === 0) + (state.collapsed.groups.has(g.key) ? "" : g.lanes.map((l, j) => (j && l.kind === "workflow" && g.lanes[j - 1].kind === "workflow" ? WF_SEP_HTML : "") + laneHtml(l, "normal") + pastBlock(l)).join(""))).join("")
    : '<p class="empty">Nothing here yet. New pipelines and workflows appear here.</p>';
  lanesEl.scrollTop = scrollTop;
  alignWorkflowHeads();
  drawLinks();
  flip(first);
  applyMatches();
  applyImpact();
  applyProposals();
  tickClocks();
  syncFoldAll();
  root.dataset.mode = "lanes";
}

/* Collapse / expand every line at once (each one still folds on its own). */
function allFolded() {
  return lanes.length > 0 && lanes.every((l) => state.collapsed.lanes.has(l.id));
}

function syncFoldAll() {
  const b = $("[data-atlas-fold-all]", root);
  if (!b) return;
  const all = allFolded();
  b.setAttribute("aria-pressed", String(all));
  const label = $("[data-fold-all-label]", b);
  if (label) label.textContent = all ? "Expand all" : "Collapse all";
}

function foldAll() {
  const fold = !allFolded();
  for (const l of lanes) state.collapsed.lanes[fold ? "add" : "delete"](l.id);
  if (!fold) state.collapsed.groups.clear();
  persistUi();
  emit("fold-all", fold);
  render();
  syncPast();
}

/* FLIP: lanes that changed position glide to their new slot. */
function captureTops() {
  const m = new Map();
  for (const el of $$(".atl-lane", lanesEl)) m.set(el.dataset.lane, el.getBoundingClientRect().top);
  return m;
}

function flip(first) {
  if (REDUCED.matches || !first.size) return;
  for (const el of $$(".atl-lane", lanesEl)) {
    const was = first.get(el.dataset.lane);
    if (was == null) continue;
    const dy = was - el.getBoundingClientRect().top;
    if (Math.abs(dy) < 2) continue;
    el.animate([{ transform: "translateY(" + dy + "px)" }, { transform: "none" }], { duration: 320, easing: "cubic-bezier(.2,.8,.2,1)" });
  }
}

/* Every element standing for a node: cards and pipeline-component parts. */
function nodeEls() {
  return $$(".atl-card, .atl-wf-head, [data-part-id]", lanesEl);
}
const elId = (el) => el.dataset.partId || el.dataset.id;

function applyProposals() {
  for (const el of nodeEls()) {
    el.classList.toggle("is-proposed", state.proposals.has(elId(el)));
    el.classList.toggle("is-steward-focus", stewardFocus.has(elId(el)));
  }
}

/* Scroll the lane holding ``id`` into view (only the lane list scrolls). */
function scrollToNode(id) {
  const el = lanesEl.querySelector('.atl-card[data-id="' + CSS.escape(id) + '"], .atl-wf-head[data-id="' + CSS.escape(id) + '"], [data-part-id="' + CSS.escape(id) + '"]');
  if (!el) {
    const n = state.byId.get(id);
    if (n && !state.layers.has(n.layer)) { state.layers.add(n.layer); persist(); syncBar(); render(); return scrollToNode(id); }
    return;
  }
  const lane = el.closest(".atl-lane") || el;
  lane.scrollIntoView({ block: "nearest", behavior: REDUCED.matches ? "auto" : "smooth" });
  el.classList.add("is-flash");
  window.setTimeout(() => el.classList.remove("is-flash"), 900);
}

/* --------------------------------------------------------- selection */

function select(id, { tab, extra, fly = false, push = true } = {}) {
  state.selected = id;
  for (const el of $$(".is-selected", lanesEl)) el.classList.remove("is-selected");
  if (id) for (const el of $$('.atl-card[data-id="' + CSS.escape(id) + '"], .atl-wf-head[data-id="' + CSS.escape(id) + '"], [data-part-id="' + CSS.escape(id) + '"]', lanesEl)) el.classList.add("is-selected");
  if (id) show(id, tab, extra);
  if (fly && id) scrollToNode(id);
  setUrl(push);
  beatPresence();
}

function setUrl(push) {
  const qs = new URLSearchParams();
  if (state.selected) qs.set("node", state.selected);
  const t = currentTab();
  if (state.selected && t && t !== "overview") qs.set("tab", t);
  const url = "/navigator" + (qs.toString() ? "?" + qs : "");
  if (url !== location.pathname + location.search) (push ? history.pushState : history.replaceState).call(history, null, "", url);
}

function clearAll() {
  state.impact = null;
  state.search = "";
  const s = $("[data-atlas-search]", root);
  if (s) s.value = "";
  hud.textContent = "";
  render();
  lanesEl.scrollTop = 0;
}

/* --------------------------------------------------------------- live */

let liveTimer = 0;
async function pollLive() {
  window.clearTimeout(liveTimer);
  try {
    const live = await api("GET", "/atlas/live");
    setServerNow(live.server_now_ms);
    state.live = live;
    state.live.latest = live.latest || {};
    state.active = activeSets(live.jobs);
    state.liveByConfig = new Map();
    for (const j of live.jobs) {
      if (!j.config) continue;
      const id = "config:" + j.config;
      if (!state.liveByConfig.has(id)) state.liveByConfig.set(id, []);
      state.liveByConfig.get(id).push(j);
    }
    if (!state.replay && !dragId) { render(); onLive(); }
    syncPast();
    renderTransport();
  } catch (_e) { /* keep the last state; retry */ }
  const anyLive = state.live.jobs.some((j) => j.status === "running" || j.status === "queued");
  liveTimer = window.setTimeout(pollLive, document.hidden ? POLL_MS * 4 : anyLive ? POLL_MS : POLL_MS * 2);
}

function renderTransport() {
  const box = $("[data-atlas-transport]", root);
  const live = state.live.jobs.filter((j) => j.status === "running" || j.status === "queued");
  box.hidden = !live.length;
  box.innerHTML = live.map((j) => {
    const st = jobStatus(j);
    const it = (j.items || []).find((i) => i.status === "running");
    return '<button type="button" class="atl-tchip st-' + st + '" data-assistant-control="open-running" data-assistant-label="Open a running job" data-assistant-item="' + esc(j.config || "") + '" data-goto-config="' + esc(j.config ? "config:" + j.config : "") + '" title="' + esc(j.pipeline + " · " + st) + '">' +
      '<span class="table-row-dot status-' + (st === "paused" ? "waiting" : st) + '"></span><span class="mono">' + esc(j.config || j.pipeline) + "</span>" +
      (it ? '<span class="mono small">' + esc(it.item) + "</span>" : "") +
      '<span class="atl-clock mono is-live" data-clock-start="' + esc(j.started_at || "") + '" data-clock-paused="' + (st === "paused" ? "1" : "") + '"></span></button>';
  }).join("");
  $("[data-atlas-focus-running]", root).classList.toggle("is-live", live.length > 0);
}

/* Clocks tick on requestAnimationFrame from server-synced times. */
const pausedAt = new Map();
function tickClocks() {
  const now = state.replay ? state.replay.t : serverNow();
  for (const el of $$("[data-clock-start]", root)) {
    const s = parseTs(el.dataset.clockStart);
    if (s == null) { el.textContent = ""; continue; }
    const end = parseTs(el.dataset.clockEnd);
    let t = end != null ? end : now;
    if (el.dataset.clockPaused) { if (!pausedAt.has(el.dataset.clockStart)) pausedAt.set(el.dataset.clockStart, now); t = pausedAt.get(el.dataset.clockStart); }
    else pausedAt.delete(el.dataset.clockStart);
    el.textContent = el.dataset.clockShort ? fmtClock(t - s).replace(/\.\d$/, "") : fmtClock(t - s);
  }
  for (const el of $$("[data-item-clock]", root)) {
    let row;
    try { row = JSON.parse(el.dataset.itemClock); } catch (_e) { continue; }
    const txt = fmtClock(itemElapsed(row, state.replay ? state.replay.t : null));
    el.textContent = el.classList.contains("atl-c-st-t") ? txt.replace(/\.\d$/, "") : txt;
  }
}
function loop() { tickClocks(); requestAnimationFrame(loop); }

/* ------------------------------------------------------------ actions */

async function act(id, what) {
  const n = state.byId.get(id);
  if (!n) return;
  const job = n.kind === "config" ? jobFor(id) : null;
  const say = (msg, cls) => { hud.textContent = msg; hud.className = "atlas-hud small mono" + (cls ? " " + cls : ""); window.setTimeout(() => { if (hud.textContent === msg) hud.textContent = ""; }, 6000); };
  try {
    if (what === "run") {
      let body = {};
      try {
        await api("POST", "/pipelines/" + enc(n.name) + "/run", body);
      } catch (err) {
        if (err.message !== "overwrite_required") throw err;
        const tables = (err.detail && err.detail.existing_tables) || [];
        if (!window.confirm("The output already holds " + tables.length + (tables.length === 1 ? " table" : " tables") + (tables.length ? " (" + tables.slice(0, 6).join(", ") + (tables.length > 6 ? ", …" : "") + ")" : "") + ".\nOverwrite them?")) return;
        body = { confirm_overwrite: true };
        await api("POST", "/pipelines/" + enc(n.name) + "/run", body);
      }
      say(n.name + " is queued.");
      emit("run-started", id);
    } else if (what === "pause" && job) { await api("POST", "/jobs/" + enc(job.job_id) + "/pause"); say(n.name + " pauses after the current table."); }
    else if (what === "resume" && job) { await api("POST", "/jobs/" + enc(job.job_id) + "/resume"); say(n.name + " goes on."); }
    else if (what === "cancel" && job) {
      if (!window.confirm("Stop the run of " + n.name + "?")) return;
      await api("POST", "/jobs/" + enc(job.job_id) + "/cancel"); say("Stopping " + n.name + ".");
    } else if (what === "run-workflow") { await api("POST", "/workflows/" + enc(n.name) + "/run", {}); say("Workflow " + n.name + " started."); }
    else if (what === "impact") { await showImpact(id); return; }
    pollLive();
  } catch (err) { say(err.message, "is-err"); }
}

/* -------------------------------------------------------------- impact */

async function showImpact(id) {
  try {
    const r = await api("GET", "/atlas/impact?node=" + enc(id));
    state.impact = { root: id, nodes: new Set(r.nodes), edges: new Set(r.edges) };
  } catch (_e) { state.impact = null; }
  applyImpact();
  hud.textContent = state.impact ? window.Ovid2Words.plural(state.impact.nodes.size - 1, "part") + (state.impact.nodes.size === 2 ? " depends on " : " depend on ") + id.slice(id.indexOf(":") + 1) + ". Esc clears it." : "";
}

function applyImpact() {
  root.classList.toggle("has-impact", !!state.impact);
  for (const el of nodeEls()) {
    el.classList.toggle("is-impact", !!state.impact && state.impact.nodes.has(elId(el)));
    el.classList.toggle("is-impact-root", !!state.impact && elId(el) === state.impact.root);
  }
}

/* -------------------------------------------------------------- search */

function applyMatches() {
  const q = state.search.trim().toLowerCase();
  root.classList.toggle("has-search", !!q);
  for (const el of nodeEls()) {
    const n = state.byId.get(elId(el));
    const hit = q && n && (n.name.toLowerCase().includes(q) || (n.label || "").toLowerCase().includes(q) || JSON.stringify(n.meta).toLowerCase().includes(q));
    el.classList.toggle("is-match", !!hit);
  }
  for (const el of $$(".atl-lane", lanesEl)) el.classList.toggle("is-match", !!q && !!el.querySelector(".is-match"));
}

function searchFirst() {
  const q = state.search.trim().toLowerCase();
  if (!q) return;
  const hit = state.graph.nodes.find((n) => n.name.toLowerCase() === q) || state.graph.nodes.find((n) => n.name.toLowerCase().includes(q));
  if (hit) select(hit.id, { fly: true });
}

/* ------------------------------------------------------------ overlays */

async function loadOverlays() {
  const jobs = [];
  if (state.overlays.has("heat") && !state.heat) jobs.push(api("GET", "/atlas/overlays/heat").then((r) => { state.heat = r; }));
  if (state.overlays.has("health") && !state.health) jobs.push(api("GET", "/atlas/overlays/health").then((r) => { state.health = r; }));
  if (state.overlays.has("drift") && !state.drift) jobs.push(api("GET", "/atlas/overlays/drift").then((r) => { state.drift = r; }));
  await Promise.allSettled(jobs);
  render();
}

/* ------------------------------------------------------------ presence */

async function beatPresence() {
  try {
    state.presence = await api("POST", "/atlas/presence", { client_id: CLIENT_ID, node: state.selected, mode: presenceMode });
  } catch (_e) { return; }
  const box = $("[data-atlas-presence]", root);
  const people = new Map();
  for (const p of state.presence) if (!people.has(p.user_id)) people.set(p.user_id, p);
  box.innerHTML = state.overlays.has("presence") ? [...people.values()].map((p) =>
    '<button type="button" class="atl-avatar' + (p.mode === "edit" ? " is-edit" : "") + '" data-assistant-control="off" data-goto-node="' + esc(p.node || "") + '" title="' + esc(p.display_name + (p.node ? (p.mode === "edit" ? " is editing " : " is looking at ") + p.node : "")) + '">' +
    esc((p.display_name || "?").slice(0, 1).toUpperCase()) + "</button>").join("") : "";
  render();
}

/* ------------------------------------------------------------- replay */

async function startReplay({ configId, job }) {
  if (!job || !job.instance_id) return;
  let r;
  try { r = await api("GET", "/atlas/replay/" + enc(job.instance_id)); } catch (err) { hud.textContent = err.message; return; }
  const t0 = parseTs(r.job.started_at) || Math.min(...r.items.map((i) => parseTs(i.started_at) || Infinity));
  const t1 = parseTs(r.job.ended_at) || Math.max(...r.items.map((i) => parseTs(i.ended_at) || 0));
  if (!Number.isFinite(t0) || !Number.isFinite(t1) || t1 <= t0) { hud.textContent = "This run has no saved times to replay."; return; }
  state.replay = { configId, job: r.job, items: r.items, t0, t1, t: t0, playing: true };
  const sc = $("[data-atlas-scrubber]", root);
  sc.hidden = false;
  scrollToNode(configId);
  replayFrame();
  let last = performance.now();
  const speed = (t1 - t0) / 20000; // a whole run in ~20 s
  const step = (now) => {
    if (!state.replay) return;
    if (state.replay.playing) {
      state.replay.t = Math.min(t1, state.replay.t + (now - last) * speed);
      $("[data-scrub-range]", root).value = String(Math.round(((state.replay.t - t0) / (t1 - t0)) * 1000));
      replayFrame();
      if (state.replay.t >= t1) state.replay.playing = false;
    }
    last = now;
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

/* Rebuild the config's job + items as they were at replay time ``t``. */
function replayFrame() {
  const R = state.replay;
  if (!R) return;
  const t = R.t;
  const at = (row) => {
    const s = parseTs(row.started_at), e = parseTs(row.ended_at);
    if (s == null || s > t) return null;
    if (e != null && e <= t) return { ...row, active_since: null };
    return { ...row, status: "running", ended_at: null, active_since: row.started_at, elapsed_ms: 0 };
  };
  const items = R.items.map(at).filter(Boolean);
  const job = { ...R.job, status: t >= R.t1 ? R.job.status : "running", ended_at: t >= R.t1 ? R.job.ended_at : null,
    items: items.filter((i) => i.kind === "table" || i.kind === "check"), stages: items.filter((i) => i.kind === "stage"), tables: [], pausable: false, paused: false };
  state.liveByConfig.set(R.configId, [job]);
  $("[data-scrub-clock]", root).textContent = "replay " + fmtClock(t - R.t0) + " / " + fmtClock(R.t1 - R.t0);
  render();
  if (currentNode() === R.configId && currentTab() === "run") onLive();
}

function stopReplay() {
  state.replay = null;
  $("[data-atlas-scrubber]", root).hidden = true;
  pollLive();
}

/* -------------------------------------------------------- drag rebind */

function wireDrag() {
  lanesEl.addEventListener("dragstart", (e) => {
    const card = e.target.closest("[data-drag-id][draggable], [data-part-id][draggable], .atl-card[draggable]");
    if (!card) return;
    dragId = card.dataset.dragId || card.dataset.partId || card.dataset.id;
    e.stopPropagation();
    e.dataTransfer.setData("text/plain", dragId);
    e.dataTransfer.effectAllowed = "link";
    root.classList.add("is-dragging");
  });
  lanesEl.addEventListener("dragend", () => { dragId = null; root.classList.remove("is-dragging"); $$(".is-droptarget", root).forEach((x) => x.classList.remove("is-droptarget", "is-refused")); });
  // A drop target: a pipeline card, or a workflow step (its box or a
  // location label next to it) — that step's config is re-bound.
  const dropTarget = (e) => {
    const card = e.target.closest(".atl-card.is-config");
    if (card) return { el: card, config: card.dataset.id, end: e.target.closest(".atl-loc[data-role]") };
    const stepEl = e.target.closest(".atl-wf-chain [data-step]");
    if (!stepEl) return null;
    const config = stepEl.dataset.config || stepEl.dataset.partId;
    return { el: stepEl.closest(".atl-sw") || stepEl, config, end: stepEl.dataset.role ? stepEl : null };
  };
  lanesEl.addEventListener("dragover", (e) => {
    const t = dropTarget(e);
    const card = t && t.el;
    if (!card || !dragId) return;
    e.preventDefault();
    $$(".atl-loc.is-droptarget", root).forEach((x) => x.classList.remove("is-droptarget"));
    const end = state.byId.get(dragId) && state.byId.get(dragId).kind === "address" && t.end;
    if (end) end.classList.add("is-droptarget");
    $$(".atl-card.is-droptarget, .atl-sw.is-droptarget", root).forEach((x) => { if (x !== card) x.classList.remove("is-droptarget"); });
    card.classList.add("is-droptarget");
  });
  lanesEl.addEventListener("drop", async (e) => {
    const t = dropTarget(e);
    const card = t && t.el;
    if (!card || !dragId) return;
    e.preventDefault();
    const src = state.byId.get(dragId), cfg = state.byId.get(t.config);
    if (!src || !cfg || src.id === cfg.id) return;
    let role = "engine";
    if (src.kind === "address") {
      // Dropped on the target's input / output location: that role. Elsewhere: ask.
      const end = t.end;
      role = end ? end.dataset.role
        : window.confirm("Use " + src.name + " as the input of " + cfg.name + "?\nCancel uses it as the output.") ? "input" : "output";
    }
    const check = await api("POST", "/atlas/rebind:check", { config: cfg.name, role, target: src.name }).catch((err) => ({ ok: false, reason: err.message }));
    if (!check.ok) {
      card.classList.add("is-refused");
      hud.textContent = check.reason;
      hud.className = "atlas-hud small mono is-err";
      window.setTimeout(() => card.classList.remove("is-refused", "is-droptarget"), 1600);
      return;
    }
    if (!window.confirm("Change the " + role + " of " + cfg.name + " to " + src.name + "?")) return;
    try {
      // Partial update: only the re-bound field changes (the server re-checks it).
      await api("PATCH", "/pipelines/" + enc(cfg.name), check.patch);
      hud.textContent = "The " + role + " of " + cfg.name + " is now " + src.name + ".";
      await refreshGraph();
    } catch (err) { hud.textContent = err.message; }
  });
}

/* -------------------------------------------------------- dock resize */

function applyDock() {
  // The panel always sits at the bottom of the board.
  state.dock.side = "bottom";
  shell.dataset.side = "bottom";
  shell.classList.toggle("dock-min", !!state.dock.min);
  shell.classList.toggle("dock-max", !!state.dock.max);
  shell.style.setProperty("--dock-size", Math.max(160, state.dock.size) + "px");
}

function wireDock() {
  const rz = $("[data-atlas-resizer]", root);
  let drag = null;
  rz.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY, s: state.dock.size }; rz.setPointerCapture(e.pointerId); });
  rz.addEventListener("pointermove", (e) => {
    if (!drag) return;
    state.dock.min = false; state.dock.max = false;
    state.dock.size = state.dock.side === "bottom" ? drag.s - (e.clientY - drag.y) : drag.s - (e.clientX - drag.x);
    state.dock.size = Math.max(160, Math.min(state.dock.side === "bottom" ? window.innerHeight - 200 : window.innerWidth - 360, state.dock.size));
    applyDock();
  });
  rz.addEventListener("pointerup", () => { if (drag) { drag = null; persist(); } });
  rz.addEventListener("keydown", (e) => {
    const d = (e.key === "ArrowUp" || e.key === "ArrowLeft") ? 40 : (e.key === "ArrowDown" || e.key === "ArrowRight") ? -40 : 0;
    if (!d) return;
    e.preventDefault();
    state.dock.size += d; applyDock(); persist();
  });
  $("[data-atlas-dock-max]", root).addEventListener("click", () => { state.dock.max = !state.dock.max; state.dock.min = false; applyDock(); persist(); });
  $("[data-atlas-dock-min]", root).addEventListener("click", () => { state.dock.min = !state.dock.min; state.dock.max = false; applyDock(); persist(); });
  applyDock();
}

/* -------------------------------------------------------------- views */

async function loadViews() {
  const sel = $("[data-atlas-view]", root);
  let views = [];
  try { views = await api("GET", "/atlas/layouts"); } catch (_e) { views = []; }
  sel.innerHTML = '<option value="">None</option>' + views.map((v) => '<option value="' + esc(v.name) + '"' + (v.name === state.view ? " selected" : "") + ">" + esc(v.name) + " · " + esc(v.updated_by) + "</option>").join("");
  sel._views = views;
  const del = $("[data-atlas-delete-view]", root);
  if (del) del.hidden = !state.view;
}

function wireViews() {
  const sel = $("[data-atlas-view]", root);
  sel.addEventListener("change", () => {
    const v = (sel._views || []).find((x) => x.name === sel.value);
    state.view = sel.value;
    if (v) { applyView(v.layout); syncBar(); applyDock(); persist(); render(); }
    const del = $("[data-atlas-delete-view]", root);
    if (del) del.hidden = !state.view;
  });
  const save = $("[data-atlas-save-view]", root);
  if (save) save.addEventListener("click", async () => {
    const name = window.prompt("Name of this view (everyone in the workspace sees it):", state.view || "");
    if (!name) return;
    try { await api("PUT", "/atlas/layouts/" + enc(name), { layout: viewState() }); state.view = name; await loadViews(); hud.textContent = "View " + name + " saved for the workspace."; }
    catch (err) { hud.textContent = err.message; }
  });
  const del = $("[data-atlas-delete-view]", root);
  if (del) del.addEventListener("click", async () => {
    if (!state.view || !window.confirm("Delete the view " + state.view + "? It goes away for everyone in the workspace.")) return;
    try { await api("DELETE", "/atlas/layouts/" + enc(state.view)); state.view = ""; await loadViews(); } catch (err) { hud.textContent = err.message; }
  });
}

/* ---------------------------------------------------------------- bar */

function syncBar() {
  for (const b of $$("[data-layer-toggle]", root)) {
    const on = state.layers.has(b.dataset.layerToggle);
    b.checked = on;
  }
  const pr = $("[data-atlas-past-runs]", root);
  if (pr) pr.checked = state.past.show;
  for (const cb of $$("[data-overlay]", root)) cb.checked = state.overlays.has(cb.dataset.overlay);
}

function toggleLayer(layer, isolate) {
  if (isolate) state.layers = new Set([layer]);
  else if (state.layers.has(layer) && state.layers.size > 1) state.layers.delete(layer);
  else state.layers.add(layer);
  persist(); syncBar(); render();
}

/* ------------------------------------------------------------- events */

function wireCanvas() {
  lanesEl.addEventListener("click", (e) => {
    const fold = e.target.closest("[data-fold]");
    if (fold) {
      e.stopPropagation();
      toggleCollapsed(fold.dataset.fold, fold.dataset.foldKey);
      render();
      syncPast();
      return;
    }
    const runsBtn = e.target.closest("[data-past]");
    if (runsBtn) { e.stopPropagation(); togglePast(runsBtn.dataset.past); return; }
    const pastEl = e.target.closest(".atl-past");
    if (pastEl) {
      const step = e.target.closest("[data-past-step]");
      if (step) openPastStep(step);
      else if (e.target.closest("[data-past-more]")) olderPast(pastEl.dataset.pastOf);
      return;
    }
    const trig = e.target.closest("[data-trigger-of]");
    if (trig) {
      e.stopPropagation();
      const tn = state.byId.get(trig.dataset.triggerOf);
      select(trig.dataset.triggerOf, { tab: tn && tn.kind === "config" ? "io" : undefined });
      return;
    }
    // A workflow lane: head panel (workflow) and chain panel (step boxes,
    // location labels) are not cards; each element names its own node.
    const wfEl = e.target.closest(".atl-wf-head, .atl-wf-chain");
    if (wfEl) {
      const a = e.target.closest("[data-act]");
      if (a) {
        e.stopPropagation();
        const owner = a.closest("[data-act-id]");
        act(owner ? owner.dataset.actId : wfEl.dataset.id, a.dataset.act);
        return;
      }
      const bodyEl = e.target.closest(".atl-body[data-act-id]");
      if (bodyEl && !e.target.closest("[data-part-id]")) {
        const n = state.byId.get(bodyEl.dataset.actId);
        select(bodyEl.dataset.actId, { tab: n && LIVE.has(cardStatus(n)) ? "run" : undefined });
        return;
      }
      const partEl = e.target.closest("[data-part-id]");
      const id = partEl ? (e.altKey && partEl.dataset.engineId ? partEl.dataset.engineId : partEl.dataset.partId) : wfEl.dataset.id;
      if (!id) return;
      if (e.shiftKey) { showImpact(id); return; }
      const n = state.byId.get(id);
      select(id, { tab: n && n.kind === "config" && LIVE.has(cardStatus(n)) ? "run" : undefined });
      return;
    }
    const cardEl = e.target.closest(".atl-card");
    if (!cardEl) return;
    const partEl = e.target.closest("[data-part-id]");
    // The beam's box is the package; Alt-click it for the engine it runs on.
    const engineAlt = e.altKey && partEl && partEl.dataset.engineId;
    const id = partEl && !e.target.closest("[data-act]") ? (engineAlt ? partEl.dataset.engineId : partEl.dataset.partId) : cardEl.dataset.id;
    const a = e.target.closest("[data-act]");
    if (a) {
      e.stopPropagation();
      const what = a.dataset.act;
      if (["run", "pause", "resume", "cancel"].includes(what)) { act(cardEl.dataset.id, what); return; }
    }
    if (e.shiftKey) { showImpact(id); return; }
    const n = state.byId.get(id);
    select(id, { tab: n && n.kind === "config" && LIVE.has(cardStatus(n)) ? "run" : undefined });
  });
  lanesEl.addEventListener("keydown", (e) => {
    const cardEl = e.target.closest(".atl-card, .atl-wf-head");
    if (cardEl && (e.key === "Enter" || e.key === " ") && !e.target.closest("button")) { e.preventDefault(); select(cardEl.dataset.id); }
  });
  let hoverT = 0;
  lanesEl.addEventListener("mouseover", (e) => {
    const cardEl = e.target.closest("[data-part-id], .atl-card");
    window.clearTimeout(hoverT);
    if (!cardEl || !e.altKey) return;
    hoverT = window.setTimeout(() => showImpact(elId(cardEl)), 120);
  });
  lanesEl.addEventListener("click", (e) => {
    if (!e.target.closest(".atl-card, .atl-wf-head, .atl-wf-chain") && state.impact) { state.impact = null; applyImpact(); hud.textContent = ""; }
  });
  root.addEventListener("click", (e) => {
    const g = e.target.closest("[data-goto-config], [data-goto-node]");
    if (g) { const id = g.dataset.gotoConfig || g.dataset.gotoNode; if (id) select(id, { fly: true, tab: g.dataset.gotoConfig ? "run" : undefined }); }
  });
  for (const b of $$("[data-layer-toggle]", root)) {
    b.addEventListener("click", (e) => toggleLayer(b.dataset.layerToggle, e.altKey));
    b.addEventListener("dblclick", () => toggleLayer(b.dataset.layerToggle, true));
  }
  const pr = $("[data-atlas-past-runs]", root);
  if (pr) pr.addEventListener("change", () => { state.past.show = pr.checked; persistUi(); render(); syncPast(); });
  $("[data-atlas-collapse]", root).addEventListener("click", clearAll);
  const fa = $("[data-atlas-fold-all]", root);
  if (fa) fa.addEventListener("click", foldAll);
  $("[data-atlas-focus-running]", root).addEventListener("click", focusRunning);
  for (const cb of $$("[data-overlay]", root)) cb.addEventListener("change", () => {
    if (cb.checked) state.overlays.add(cb.dataset.overlay); else state.overlays.delete(cb.dataset.overlay);
    persist(); loadOverlays(); beatPresence();
  });
  const search = $("[data-atlas-search]", root);
  search.addEventListener("input", debounce(() => { state.search = search.value; applyMatches(); }, 100));
  search.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); searchFirst(); } if (e.key === "Escape") { search.value = ""; state.search = ""; applyMatches(); search.blur(); } });
  $("[data-scrub-close]", root).addEventListener("click", stopReplay);
  $("[data-scrub-play]", root).addEventListener("click", () => { if (state.replay) { if (state.replay.t >= state.replay.t1) state.replay.t = state.replay.t0; state.replay.playing = !state.replay.playing; } });
  $("[data-scrub-range]", root).addEventListener("input", (e) => {
    if (!state.replay) return;
    state.replay.playing = false;
    state.replay.t = state.replay.t0 + (Number(e.target.value) / 1000) * (state.replay.t1 - state.replay.t0);
    replayFrame();
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select, [contenteditable], .cm-editor")) return;
    if (e.metaKey || e.ctrlKey) return;
    const k = e.key;
    if (k === "/") { e.preventDefault(); search.focus(); }
    else if (k === "c") clearAll();
    else if (k === "r") focusRunning();
    else if (k === "p" && state.selected) { if (state.pinned.has(state.selected)) state.pinned.delete(state.selected); else state.pinned.add(state.selected); persist(); render(); }
    else if (k === "1" || k === "2" || k === "3") toggleLayer(LAYERS[Number(k) - 1], e.altKey);
    else if (k === "Escape") { state.impact = null; applyImpact(); hud.textContent = ""; if (state.replay) stopReplay(); }
  });
  window.addEventListener("popstate", () => {
    const qs = new URLSearchParams(location.search);
    select(qs.get("node") || null, { tab: qs.get("tab") || undefined, push: false, fly: true });
  });
  // The links are drawn to measured positions: draw again when the width changes.
  let lastW = 0;
  const refit = debounce(() => {
    const W = lanesEl.clientWidth;
    if (W === lastW) return;
    lastW = W;
    render();
  }, 60);
  if (window.ResizeObserver) new ResizeObserver(refit).observe(lanesEl);
  else window.addEventListener("resize", refit);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { pollLive(); refreshGraph(); } });
  window.addEventListener("beforeunload", () => {
    try { navigator.sendBeacon && navigator.sendBeacon("/api/v1/atlas/presence", new Blob([JSON.stringify({ client_id: CLIENT_ID, node: null, mode: "view" })], { type: "application/json" })); } catch (_e) { /* ignore */ }
  });
}

function focusRunning() {
  const live = lanes.filter(laneLive);
  if (!live.length) { hud.textContent = "Nothing is running."; return; }
  const lane = live[0];
  const step = lane.kind === "workflow" ? lane.steps.find((s) => LIVE.has(cardStatus(state.byId.get(s.config) || {}))) : null;
  const id = step ? step.config : lane.head;
  select(id, { tab: state.byId.get(id) && state.byId.get(id).kind === "config" ? "run" : undefined, fly: true });
}

/* --------------------------------------------------- graph lifecycle */

async function refreshGraph() {
  try {
    const g = await api("GET", "/atlas");
    if (g.digest !== state.graph.digest) { setGraph(g); render(); }
  } catch (_e) { /* keep the last graph */ }
}

/* Proposals from the assistant panel → highlight the nodes they touch. */
function wireSteward() {
  const canvas = document.getElementById("llm-canvas");
  if (!canvas) return;
  const scan = () => {
    state.proposals.clear();
    for (const card of $$(".llm-proposal:not(.done):not(.failed):not(.dismissed)", canvas)) {
      const txt = card.textContent || "";
      for (const n of state.graph.nodes) {
        const hit = (n.kind === "config" && (txt.includes("/pipelines/" + n.name) || txt.includes('"' + n.name + '"'))) ||
          (n.kind === "workflow" && txt.includes("/workflows/" + n.name)) ||
          (n.kind === "package" && txt.includes("/pipeline-packages/" + n.name));
        if (hit) { if (!state.proposals.has(n.id)) state.proposals.set(n.id, []); state.proposals.get(n.id).push(txt.slice(0, 200)); }
      }
    }
    applyProposals();
  };
  new MutationObserver(debounce(scan, 250)).observe(canvas, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
}

on("goto", (id) => select(id, { fly: true }));
// Selecting something opens a collapsed panel (its size is kept).
on("dock-open", () => { if (state.dock.min) { state.dock.min = false; applyDock(); persist(); } });
on("action", ({ id, act: what }) => act(id, what));
on("replay", startReplay);
on("refresh-graph", () => { state.graph.digest = ""; refreshGraph(); });
on("refresh-node", () => render());
on("presence-mode", (m) => { if (m !== presenceMode) { presenceMode = m; beatPresence(); } });

function boot() {
  let bootData = null;
  try { bootData = JSON.parse($("#atlas-boot").textContent); } catch (_e) { bootData = null; }
  if (bootData && bootData.graph) setGraph(bootData.graph);
  syncBar();
  initDock(dockEl);
  wireCanvas();
  wireDock();
  wireDrag();
  wireViews();
  wireSteward();
  render();
  // Deep links: ?node= / ?p=&t=&f= (the historical navigator links).
  const qs = new URLSearchParams(location.search);
  const node = root.dataset.initialNode || qs.get("node");
  const p = root.dataset.initialP, t = root.dataset.initialT, f = root.dataset.initialF;
  if (node && state.byId.has(node)) select(node, { tab: qs.get("tab") || undefined, fly: true, push: false });
  else if (p && state.byId.has("package:" + p)) {
    state.layers.add("algorithm");
    select("package:" + p, { tab: t ? "lanes" : "overview", extra: t ? { table: t, field: f } : {}, fly: true, push: false });
  }
  pollLive();
  loadOverlays();
  loadViews();
  beatPresence();
  window.setInterval(beatPresence, 15000);
  window.setInterval(refreshGraph, 30000);
  requestAnimationFrame(loop);
  exposeSteward();
}

/* ---------------------------------------- assistant hooks (Steward) */

/* Dock tabs the assistant may open (focus_navigator); "impact" = blast radius. */
const STEWARD_TABS = ["overview", "run", "io", "algorithm", "lanes", "data", "impact"];
const NODE_ID = /^(config|address|engine|package|account|workflow):[A-Za-z0-9_.:/-]{1,128}$/;
/* Nodes the assistant asked to show (kept apart from proposal highlights). */
const stewardFocus = new Set();

/*
 * window.Ovid2Atlas — read by llm_panel.js:
 *   context()            metadata the assistant sees about this page (ids,
 *                        open tab, live job ids); no row values, no secrets
 *   focus(ids, tab)      the focus_navigator UI action: select / highlight
 *                        known ids only, returns {applied, unknown, before}
 *   restoreFocus(before) its Undo
 */
function exposeSteward() {
  window.Ovid2Atlas = {
    context() {
      const live = (state.live.jobs || []).filter((j) => LIVE.has(j.status) || j.paused);
      return {
        page: "navigator",
        workspace: String(state.graph.workspace || "default"),
        selected: state.selected || null,
        tab: state.selected ? currentTab() : null,
        pinned: [...state.pinned].slice(0, 20),
        layers: [...state.layers],
        search: (state.search || "").slice(0, 80),
        impact_root: state.impact ? state.impact.root : null,
        live_jobs: live.slice(0, 20).map((j) => ({ job_id: j.job_id, config: j.config || null, status: j.paused ? "paused" : j.status })),
        node_counts: state.graph.nodes.reduce((acc, n) => { acc[n.kind] = (acc[n.kind] || 0) + 1; return acc; }, {}),
      };
    },
    focus(ids, tab) {
      const before = { selected: state.selected, tab: state.selected ? currentTab() : null, focus: [...stewardFocus] };
      const known = [], unknown = [];
      for (const id of ids || []) {
        if (typeof id === "string" && NODE_ID.test(id) && state.byId.has(id)) known.push(id); else unknown.push(String(id).slice(0, 140));
      }
      if (!known.length) return { applied: [], unknown, before };
      const t = STEWARD_TABS.includes(tab) ? tab : undefined;
      stewardFocus.clear();
      for (const id of known) {
        const n = state.byId.get(id);
        if (n && !state.layers.has(n.layer)) state.layers.add(n.layer);
        stewardFocus.add(id);
      }
      syncBar();
      render();
      select(known[0], { tab: t === "impact" ? undefined : t, fly: true });
      if (t === "impact") showImpact(known[0]);
      return { applied: known, unknown, before };
    },
    restoreFocus(before) {
      stewardFocus.clear();
      for (const id of (before && before.focus) || []) if (state.byId.has(id)) stewardFocus.add(id);
      state.impact = null;
      render();
      if (before && before.selected && state.byId.has(before.selected)) select(before.selected, { tab: before.tab || undefined, fly: true });
    },
  };
}

if (root) {
  try { boot(); } catch (err) {
    stage.insertAdjacentHTML("beforeend", '<p class="flash error">The navigator failed to start: ' + esc(err.message) + "</p>");
  }
}

export { configsUsing, openTab };
