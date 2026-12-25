/*
 * Pipeline navigator — the bottom panel: everything about the selection.
 *
 * Tabs depend on the node kind (kinds.js ``tabs``). A pipeline (run
 * config) has three:
 *
 *   run        the run history on the left (always on the latest run; pick
 *              one or step with ‹ ›; live runs animate), and the chosen
 *              run on the right: status, clock, ▶ start / ‖ pause / ■ stop,
 *              per-table rows with server-synced clocks, the stage chain
 *              of a table, and the event log
 *   algorithm  the algorithm this pipeline runs: its type (run kind, read
 *              only — a kind change is a new pipeline), the package, the
 *              transform chains assigned per table (add / remove), and the
 *              field lanes of a table with its UDF buttons
 *   io         input · output · engine: graphical Data Space pickers (a
 *              warehouse only offers DATABASE/SCHEMA), the engine, the
 *              trigger; checked by the rebind dry run, saved with
 *              PUT /pipelines/{name}
 *
 * Other kinds keep overview / data / edit / lanes. Every section of the
 * panel (``data-fold-section``) collapses on its own; the choice is kept
 * per browser (state.collapsed.panel).
 */

import { KINDS, STAGES, LAZY_STAGES } from "/static/atlas/kinds.js";
import { state, emit, on, configsUsing, toggleCollapsed } from "/static/atlas/state.js";
import { jobFor, jobStatus, normStatus } from "/static/atlas/cards.js";
import { drawLanes, openStepDoc, parkEditor, editorDirty, pkgSummary, invalidatePackage } from "/static/atlas/lineage.js";
import { startsText } from "/static/atlas/beam.js";
import { mergeRuns, runKey as keyOfRun } from "/static/atlas/history.js";
import { DsPicker } from "/static/atlas/picker.js";
import { $, $$, api, enc, esc, fieldHtml, fmtClock, fmtDur, fmtWhen, itemElapsed, parseTs, statusClass, statusWord, tip } from "/static/atlas/util.js";
import { createEventReader } from "/static/display/terminal/reader.js";
import { formatEvent } from "/static/display/terminal/formatter.js";

const TAB_LABEL = { overview: "Overview", run: "Run", algorithm: "Steps", io: "Input and output", lanes: "Fields", data: "Data", edit: "Edit", steward: "Ask Agent Ovid" };

let root, bodyEl, tabsEl;
let current = { id: null, tab: "overview", extra: {} };
let reader = null;
let logLines = [];

export function initDock(el) {
  root = el;
  bodyEl = $("[data-atlas-dock-body]", el);
  tabsEl = $("[data-atlas-tabs]", el);
  tabsEl.addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]");
    if (b) openTab(b.dataset.tab);
  });
  bodyEl.addEventListener("click", onBodyClick);
  document.addEventListener("ovid2:spec-saved", () => {
    const n = state.byId.get(current.id);
    const pkg = n && (n.kind === "package" ? n.name : n.kind === "config" ? n.meta.pipeline : "");
    if (pkg) { invalidatePackage(pkg); emit("refresh-node", n.id); }
  });
}

function closeReader() {
  if (reader) { try { reader.close(); } catch (_e) { /* ignore */ } }
  reader = null;
}

function tabsFor(n) {
  const base = [...((KINDS[n.kind] || {}).tabs || ["overview"])];
  if (n.kind === "config" && !state.caps.write) { const i = base.indexOf("io"); if (i >= 0) base.splice(i, 1); }
  if (n.kind === "address" && !state.caps.data) base.splice(base.indexOf("data"), 1);
  if (!state.caps.write) { const i = base.indexOf("edit"); if (i >= 0 && n.kind !== "package") base.splice(i, 1); }
  if (document.getElementById("llm-panel")) base.push("steward");
  return base;
}

function renderTabs(n) {
  const tabs = tabsFor(n);
  tabsEl.innerHTML = tabs.map((t) => '<button type="button" role="tab" class="page-tab" data-assistant-control="dock-tab" data-assistant-label="Panel tab" data-assistant-item="' + t + '" data-tab="' + t + '" aria-selected="' + (t === current.tab) + '">' + TAB_LABEL[t] + "</button>").join("");
  $("[data-atlas-title]", root).innerHTML = '<span class="atl-glyph is-' + n.kind + '" aria-hidden="true">' + KINDS[n.kind].glyph + "</span> " + esc(n.label || n.name);
}

/* Select a node; ``tab`` optional; ``extra`` carries e.g. {table, path, step}. */
export function show(id, tab, extra) {
  emit("dock-open");
  const n = state.byId.get(id);
  if (!n) { bodyEl.innerHTML = '<p class="pg-none">Select a part of the board.</p>'; tabsEl.innerHTML = ""; $("[data-atlas-title]", root).textContent = ""; return; }
  if (editorDirty() && current.id !== id && !window.confirm("Leave without saving your changes?")) return;
  const tabs = tabsFor(n);
  const want = tab && tabs.includes(tab) ? tab : current.id === id && tabs.includes(current.tab) ? current.tab : defaultTab(n, tabs);
  current = { id, tab: want, extra: extra || (current.id === id ? current.extra : {}) };
  renderTabs(n);
  render();
}

function defaultTab(n, tabs) {
  return tabs[0];
}

export function openTab(tab, extra) {
  if (!current.id) return;
  if (extra) current.extra = Object.assign({}, current.extra, extra);
  show(current.id, tab, current.extra);
}

export function currentNode() { return current.id; }
export function currentTab() { return current.tab; }

/* What a tab reads arrives later: draw it only if that tab is still the open one. */
function onScreen() {
  const at = current;
  return () => at === current;
}

function render() {
  closeReader();
  parkEditor(root);
  const n = state.byId.get(current.id);
  if (!n) return;
  emit("presence-mode", current.tab === "edit" || current.tab === "lanes" ? "edit" : "view");
  const fn = TABS[current.tab] || TABS.overview;
  const still = onScreen();
  Promise.resolve(fn(n, current.extra)).catch((err) => { if (still()) bodyEl.innerHTML = '<p class="flash error">' + esc(err.message) + "</p>"; });
}

/* Live updates refresh only the tabs that show live data. */
export function onLive() {
  const n = state.byId.get(current.id);
  if (!n) return;
  if (current.tab === "run" && n.kind === "config") refreshRun(n);
  else if (current.tab === "overview" && n.kind !== "config") return;
}

/* ------------------------------------------------------------ overview */

function lockNote(n) {
  const locks = state.presence.filter((p) => p.node === n.id && p.mode === "edit");
  return locks.length ? '<p class="flash warn">' + esc(locks.map((p) => p.display_name).join(", ")) + " is editing this right now.</p>" : "";
}

function factsDl(pairs) {
  return '<dl class="atl-dl">' + pairs.filter(([, v]) => v != null && v !== "").map(([k, v]) => "<dt>" + esc(k) + "</dt><dd>" + v + "</dd>").join("") + "</dl>";
}

const link = (href, label) => '<a href="' + esc(href) + '">' + esc(label) + "</a>";
const nodeLink = (id, label) => '<button type="button" class="atl-link mono" data-assistant-control="goto-node" data-assistant-label="Open a linked node" data-assistant-item="' + esc(id) + '" data-goto="' + esc(id) + '">' + esc(label || id.split(":").slice(1).join(":")) + "</button>";

async function overview(n) {
  const still = onScreen();
  const m = n.meta;
  let html = lockNote(n);
  if (n.kind === "config") {
    const job = jobFor(n.id);
    const heat = state.heat && state.heat.configs[n.name];
    const drift = state.drift && state.drift.configs[n.name];
    html += factsDl([
      ["Type", esc(m.kind_label)],
      ["Package", m.pipeline ? nodeLink("package:" + m.pipeline, m.pipeline) : ""],
      ["Input", m.input_address ? nodeLink("address:" + m.input_address, m.input_address) : '<span class="pg-quiet">Choose at run time</span>'],
      ["Engine", nodeLink("engine:" + m.engine, m.engine)],
      ["Output", m.output_address ? nodeLink("address:" + m.output_address, m.output_address) : '<span class="pg-quiet">Choose at run time</span>'],
      ["Tables", esc((m.tables || []).join(", "))],
      ["Starts", esc(startsText(m)) + (m.enabled ? "" : " (disabled)")],
      ["Last run", job ? '<span class="atl-status ' + statusClass(jobStatus(job)) + '">' + esc(statusWord(jobStatus(job))) + "</span> " + esc(fmtWhen(job.submitted_at)) : "—"],
      ["Usual time", heat ? fmtDur(heat.median_ms) + " (" + window.Ovid2Words.plural(heat.runs, "run") + (heat.failed ? ", " + heat.failed + " failed" : "") + ")" : ""],
      ["Changed since", drift && drift.changed && drift.changed.length ? drift.changed.map((c) => nodeLink(c.node) + " " + esc(fmtWhen(c.at))).join("<br>") : ""],
    ]);
    html += '<p class="atl-actions">' + (state.caps.run ? '<button type="button" class="button primary" data-assistant-control="off" data-do="run">Run now</button> ' : "") +
      '<button type="button" class="button" data-assistant-control="blast-radius" data-do="impact">What depends on it</button> ' +
      link("/pipelines/" + enc(n.name), "Pipeline") + link("/runs", "Runs") + "</p>";
    try {
      const d = await api("GET", "/atlas/nodes/" + enc(n.id));
      const jobs = d.recent_jobs || [];
      if (jobs.length) {
        html += '<h3 class="atl-h">Recent runs ' + tip("Replay plays a finished run again on the board, with the times it saved.") + '</h3><ul class="atl-rows">' + jobs.map((j) =>
          '<li class="atl-row table-row ' + statusClass(j.status) + '"><span class="table-row-dot ' + statusClass(j.status) + '"></span>' +
          '<span class="atl-row-name">' + esc(fmtWhen(j.submitted_at)) + "</span>" +
          '<span class="atl-sub">' + esc(statusWord(j.status)) + (j.started_at && j.ended_at ? " · " + fmtDur(parseTs(j.ended_at) - parseTs(j.started_at)) : "") + "</span>" +
          (j.instance_id ? '<a class="atl-link" href="/runs/' + esc(j.instance_id) + '">Open run</a>' : "") +
          (j.instance_id && !["running", "queued"].includes(j.status) ? '<button type="button" class="atl-link" data-assistant-control="replay" data-assistant-label="Replay a past run" data-assistant-item="' + esc(j.instance_id) + '" data-replay="' + esc(j.instance_id) + '" data-replay-job=\'' + esc(JSON.stringify(j)) + "'>Replay</button>" : "") +
          "</li>").join("") + "</ul>";
      }
    } catch (_e) { /* the facts are enough */ }
  } else if (n.kind === "package") {
    html += factsDl([["CDM", esc(m.cdm)], ["Profile", esc(m.profile)], ["Template", esc(m.template)], ["Tables", String(m.formatted_tables)],
      ["Fixes", esc(m.fixer_source || "None")], ["Editing", m.editable && state.caps.write ? "Allowed" : m.editable ? "Your role may not edit packages" : "Generated, read only"],
      ["Used by", configsUsing(n.id).map((c) => nodeLink(c)).join(", ")]]);
    html += '<p class="atl-actions">' + link("/pipeline-packages/" + enc(n.name) + "/builder", "Package builder") + link("/pipeline-packages/" + enc(n.name), "Package") + "</p>";
    try {
      const L = await pkgSummary(n.name);
      html += '<h3 class="atl-h">Tables</h3><ul class="atl-rows">' + L.tables.filter((t) => t.configured).map((t) =>
        '<li class="atl-row" data-lanes="' + esc(t.table) + '"><span class="atl-row-name mono">' + esc(t.table) + '</span><span class="atl-sub">' + window.Ovid2Words.plural(t.fields, "field") + "</span></li>").join("") + "</ul>";
    } catch (err) { html += '<p class="flash error">' + esc(err.message) + "</p>"; }
  } else if (n.kind === "engine") {
    html += factsDl([["Type", esc(window.Ovid2Words.typeName(m.type))], ["Settings", m.configured ? "Saved engine" : "Built in"],
      ["Can do", esc((m.capabilities || []).map(window.Ovid2Words.label).join(", "))],
      ["Used by", configsUsing(n.id).map((c) => nodeLink(c)).join(", ")]]);
    if (m.configured) html += '<p class="atl-actions">' + link("/engines/" + enc(n.name) + "/edit", "Engine") + "</p>";
  } else if (n.kind === "account") {
    html += factsDl([["Type", esc(window.Ovid2Words.typeName(m.type))], ["Read only", m.read_only ? "Yes, never an output" : "No"], ["Data Space", esc(m.dataspace_path)]]);
    html += '<p class="atl-actions">' + (state.caps.data ? '<button type="button" class="button" data-assistant-control="browse-data" data-tab-go="data">Look at the data</button> ' : "") +
      link("/connections/" + enc(n.name) + "/edit", "Storage account") + "</p>";
  } else if (n.kind === "address") {
    html += factsDl([["Storage account", m.connection ? nodeLink("account:" + m.connection, m.connection) : "None (older format)"], ["Location", esc(Object.values(m.location || {}).filter(Boolean).join(", ") || "The whole account")],
      ["Data Space", esc(m.dataspace_path || "")], ["Used by", configsUsing(n.id).map((c) => nodeLink(c)).join(", ")]]);
    const h = state.health && state.health.addresses[n.name];
    if (h) {
      html += '<h3 class="atl-h">Data checks ' + tip("The failed checks of the latest health run on this location, with the fixes the check recommends.") + "</h3>" +
        '<p class="pg-note">' + esc(fmtWhen(h.generated_at)) + ": " + esc(Object.entries(h.summary || {}).map(([k, v]) => window.Ovid2Words.label(k) + " " + v).join(", ")) + "</p>" +
        '<ul class="atl-rows">' + Object.entries(h.tables).map(([t, list]) => list.map((c) =>
          '<li class="atl-row"><span class="atl-badge is-health sev-' + esc(c.severity) + '">' + esc(window.Ovid2Words.label(c.severity)) + '</span><span class="atl-row-name mono">' + esc(t) + " · " + esc(c.check_id) + " " + esc(c.name || "") + "</span>" +
          '<span class="atl-sub">' + window.Ovid2Words.plural(c.exceptions, "exception") + "</span>" + ((c.remediation.fixers || []).length ? '<span class="atl-sub">Fix: ' + esc(c.remediation.fixers.join(", ")) + "</span>" : "") + "</li>").join("")).join("") + "</ul>";
    }
    html += '<p class="atl-actions">' + (state.caps.data ? '<button type="button" class="button" data-assistant-control="browse-data" data-tab-go="data">Look at the data</button> ' : "") +
      '<button type="button" class="button" data-assistant-control="blast-radius" data-do="impact">What depends on it</button></p>';
  } else if (n.kind === "workflow") {
    html += factsDl([["Starts", esc(startsText(m))], ["Enabled", m.enabled ? "Yes" : "No"], ["Last run", m.last_run_status ? esc(statusWord(m.last_run_status)) : "Not run yet"],
      ["Steps", (m.steps || []).map((s) => nodeLink("config:" + s.pipeline, s.label || s.id)).join(" → ")]]);
    html += '<p class="atl-actions">' + (state.caps.run ? '<button type="button" class="button primary" data-assistant-control="off" data-do="run-workflow">Run now</button> ' : "") +
      link("/workflows/" + enc(n.name), "Workflow") + "</p>";
  }
  if (still()) bodyEl.innerHTML = '<div class="atl-pane">' + html + "</div>";
}

/* ----------------------------------------------------------------- run */

/* A collapsible panel section; ``key`` is remembered per browser. */
function section(key, title, body, { cls = "", extra = "" } = {}) {
  const folded = state.collapsed.panel.has(key);
  return '<section class="atl-psec' + (cls ? " " + cls : "") + (folded ? " is-folded" : "") + '" data-fold-section="' + esc(key) + '">' +
    '<header class="atl-psec-head"><button type="button" class="atl-fold" data-assistant-control="fold-section" data-assistant-label="Fold a panel section" data-assistant-item="' + esc(key) + '" data-panel-fold="' + esc(key) + '" aria-expanded="' + String(!folded) + '" aria-label="' + esc((folded ? "Expand " : "Collapse ") + title) + '">' +
    '<svg viewBox="0 0 12 12" aria-hidden="true" focusable="false"><path d="M3 4.5l3 3 3-3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></button>' +
    '<span class="atl-psec-title">' + esc(title) + "</span>" + extra + "</header>" +
    '<div class="atl-psec-body">' + body + "</div></section>";
}

const LIVE_ST = new Set(["running", "queued"]);

/* The run list of a config: history + the live job (fresher), newest first. */
function runsOf(n) {
  return mergeRuns(state.runs.get(n.id), state.liveByConfig.get(n.id));
}

/* The run the panel shows: the user's pick, else the latest. */
function chosenRun(n) {
  const runs = runsOf(n);
  const want = state.runSel.get(n.id);
  return runs.find((r) => (r.instance_id || r.job_id) === want) || runs[0] || null;
}

function runStatusOf(r) {
  if (!r) return "idle";
  if (r.status === "running" && (r.paused || r.pause_requested)) return "paused";
  return normStatus(r.status) === "idle" ? r.status : normStatus(r.status);
}

async function loadRuns(n) {
  try {
    const d = await api("GET", "/atlas/runs/" + enc(n.name) + "?limit=60");
    state.runs.set(n.id, d.runs || []);
  } catch (_e) { /* keep what we have */ }
}

/*
 * Make ``key`` (instance or job id) the run the panel shows for config node
 * ``n``. False when the panel's list does not reach that far back, so the
 * caller never ends up showing a different run.
 */
export async function chooseRun(n, key) {
  await loadRuns(n);
  const runs = runsOf(n);
  if (!runs.some((r) => keyOfRun(r) === key)) return false;
  if (keyOfRun(runs[0]) === key) state.runSel.delete(n.id);
  else state.runSel.set(n.id, key);
  return true;
}

function historyHtml(n) {
  const runs = runsOf(n);
  const sel = chosenRun(n);
  if (!runs.length) return '<p class="pg-none">Not run yet.</p>';
  return '<ol class="atl-hist" role="listbox" aria-label="Run history">' + runs.map((r, i) => {
    const st = runStatusOf(r);
    const id = r.instance_id || r.job_id;
    const on = sel && id === (sel.instance_id || sel.job_id);
    const dur = r.started_at ? fmtDur((parseTs(r.ended_at) || parseTs(r.started_at)) - parseTs(r.started_at)) : "";
    const c = r.counts || null;
    return '<li role="option" aria-selected="' + String(!!on) + '" class="atl-hrow st-' + esc(st) + (on ? " is-on" : "") + (LIVE_ST.has(r.status) ? " is-live" : "") + '" data-run-pick="' + esc(id) + '" tabindex="0">' +
      '<span class="atl-dot st-' + esc(st) + '" aria-hidden="true"></span>' +
      '<span class="atl-hwhen mono">' + esc(fmtWhen(r.submitted_at)) + (i === 0 ? ' <span class="atl-hlatest">Latest</span>' : "") + "</span>" +
      '<span class="atl-hmeta">' + esc(statusWord(st)) +
      (LIVE_ST.has(r.status) && r.started_at ? ' · <span data-clock-short="1" data-clock-start="' + esc(r.started_at) + '"></span>' : dur ? " · " + esc(dur) : "") +
      (c && c.total ? " · " + c.done + " of " + c.total : "") + "</span></li>";
  }).join("") + "</ol>";
}

function runHeadHtml(n, r) {
  const st = runStatusOf(r);
  const live = r && ["running", "queued", "paused"].includes(st);
  const btn = (act, label, icon, cls) => '<button type="button" class="atl-c-btn' + (cls ? " " + cls : "") + '" data-assistant-control="off" data-do="' + act + '" title="' + esc(label) + '" aria-label="' + esc(label) + '">' + icon + "</button>";
  const I = { play: '<svg viewBox="0 0 12 12"><path d="M3 1.5l7 4.5-7 4.5z" fill="currentColor"/></svg>', pause: '<svg viewBox="0 0 12 12"><rect x="2.5" y="2" width="2.5" height="8" fill="currentColor"/><rect x="7" y="2" width="2.5" height="8" fill="currentColor"/></svg>', stop: '<svg viewBox="0 0 12 12"><rect x="2.5" y="2.5" width="7" height="7" rx="1" fill="currentColor"/></svg>' };
  let tr = "";
  if (state.caps.run) {
    if (!live) tr = btn("run", "Start " + n.name + " now", I.play, "is-go");
    else if (st === "paused") tr = btn("resume", "Resume", I.play, "is-go") + btn("cancel", "Stop", I.stop, "is-stop");
    else if (st === "queued") tr = btn("cancel", "Cancel the queued run", I.stop, "is-stop");
    else tr = (r.pausable && !r.pause_requested ? btn("pause", "Pause after the current table", I.pause) : "") + btn("cancel", "Stop", I.stop, "is-stop");
  }
  const runs = runsOf(n);
  const idx = r ? runs.findIndex((x) => (x.instance_id || x.job_id) === (r.instance_id || r.job_id)) : -1;
  const nav = runs.length > 1 ? '<span class="atl-hnav"><button type="button" class="atl-c-btn" data-assistant-control="older-run" data-run-step="1" title="Older run" aria-label="Older run"' + (idx >= runs.length - 1 ? " disabled" : "") + '>‹</button>' +
    '<button type="button" class="atl-c-btn" data-assistant-control="newer-run" data-run-step="-1" title="Newer run" aria-label="Newer run"' + (idx <= 0 ? " disabled" : "") + '>›</button></span>' : "";
  const clock = r && r.started_at ? '<span class="atl-pc-clock' + (live ? " is-live" : " is-final") + (st === "paused" ? " is-held" : "") + '" data-clock-short="1" data-clock-start="' + esc(r.started_at) + '" data-clock-end="' + esc(live ? "" : r.ended_at || r.started_at) + '" data-clock-paused="' + (st === "paused" ? "1" : "") + '"></span>' : '<span class="atl-pc-clock is-none">--:--</span>';
  return '<div class="atl-run-head">' + nav +
    '<span class="atl-dot st-' + esc(st) + '" aria-hidden="true"></span>' +
    '<span class="mono atl-run-when">' + (r ? esc(fmtWhen(r.submitted_at)) : "Not run yet") + "</span>" +
    (r ? '<span class="atl-status ' + statusClass(st) + '">' + esc(statusWord(st)) + "</span>" : "") +
    (r && r.error ? '<span class="atl-run-err">' + esc(r.error) + "</span>" : "") +
    '<span class="pl-flex"></span>' + clock + '<span class="atl-c-transport">' + tr + "</span>" +
    (r && r.instance_id ? '<a class="atl-link" href="/runs/' + esc(r.instance_id) + '">Open run</a>' : "") + "</div>";
}

function tablesHtml(r) {
  const items = (r && r.items) || [];
  const live = r && LIVE_ST.has(r.status);
  const tables = ((r && r.tables) || []).filter((t) => t !== "all");
  const names = [...new Set([...items.map((i) => i.item), ...tables])];
  const byName = new Map(items.map((i) => [i.item, i]));
  return '<ul class="atl-rows" data-run-tables>' + (names.map((t) => {
    const it = byName.get(t);
    const s = it ? it.status : live ? "pending" : "idle";
    return '<li class="atl-row table-row ' + statusClass(s) + (current.extra.table === t ? " is-on" : "") + '" data-run-table="' + esc(t) + '"><span class="table-row-dot ' + statusClass(s) + '"></span>' +
      '<span class="atl-row-name mono">' + esc(it && it.display_name && it.kind === "check" ? it.display_name : t) + "</span>" +
      '<span class="atl-sub">' + esc(statusWord(s)) + "</span>" +
      (it ? '<span class="atl-row-clock mono' + (s === "running" ? " is-live" : "") + '" data-item-clock=\'' + esc(JSON.stringify(it)) + "'>" + fmtClock(itemElapsed(it)) + "</span>" : "") + "</li>";
  }).join("") || '<li class="atl-row">' + (live ? "Waiting for the first table…" : "This run saved no table times.") + "</li>") + "</ul>";
}

/* A finished run's tables / stages come from its saved timeline (replay API). */
async function loadRunItems(r) {
  if (!r || !r.instance_id || r.items || LIVE_ST.has(r.status)) return;
  try {
    const d = await api("GET", "/atlas/replay/" + enc(r.instance_id));
    r.items = d.items.filter((i) => i.kind === "table" || i.kind === "check");
    r.stages = d.items.filter((i) => i.kind === "stage");
  } catch (_e) { r.items = []; r.stages = []; }
}

let runKey = "";
async function runTab(n) {
  bodyEl.innerHTML = '<div class="atl-runpane" data-run>' +
    '<aside class="atl-runside">' + section("history", "Runs", '<div data-run-history>' + historyHtml(n) + "</div>") + "</aside>" +
    '<div class="atl-runmain" data-run-main></div></div>';
  runKey = "";
  await loadRuns(n);
  if (current.id !== n.id || current.tab !== "run") return;
  refreshRun(n);
}

/* Re-render the run tab in place (history + chosen run); the log reader stays while the run is the same. */
async function refreshRun(n) {
  const box = $("[data-run]", bodyEl);
  if (!box) return;
  const hist = $("[data-run-history]", box);
  if (hist) hist.innerHTML = historyHtml(n);
  const r = chosenRun(n);
  await loadRunItems(r);
  if (current.id !== n.id || current.tab !== "run") return;
  const key = r ? r.instance_id || r.job_id : "";
  const main = $("[data-run-main]", box);
  const items = (r && r.items) || [];
  const runningItem = items.find((i) => i.status === "running");
  const chainTable = current.extra.table || (runningItem && runningItem.item) || (items.length ? items[items.length - 1].item : "");
  const logOpen = !state.collapsed.panel.has("events");
  if (key !== runKey) {
    closeReader();
    logLines = [];
    main.innerHTML = runHeadHtml(n, r) +
      '<div class="atl-run-chain" data-run-chain>' + (chainTable && r ? chainBlock(r, chainTable) : "") + "</div>" +
      '<div class="atl-run-split">' +
      section("tables", "Tables", '<div data-run-tables-host>' + tablesHtml(r) + "</div>") +
      section("events", "Events", '<div class="run-detail-log atl-log mono" data-run-log></div>', { extra: tip("What the run reported. The steps before Write only prepare the work; the engine does it all during Write.") }) +
      "</div>";
    runKey = key;
    if (r && r.instance_id && logOpen) openReader(r.instance_id);
  } else {
    const head = $(".atl-run-head", main);
    if (head) head.outerHTML = runHeadHtml(n, r);
    const host = $("[data-run-tables-host]", main);
    if (host) host.innerHTML = tablesHtml(r);
    const ch = $("[data-run-chain]", main);
    if (ch) ch.innerHTML = chainTable && r ? chainBlock(r, chainTable) : "";
  }
}

function openReader(instanceId) {
  reader = createEventReader({
    instanceId,
    pollMs: 1500,
    onEvents(events) {
      for (const ev of events) {
        const l = formatEvent(ev);
        if (l) logLines.push(l);
      }
      if (logLines.length > 400) logLines = logLines.slice(-400);
      const host = $("[data-run-log]", bodyEl);
      if (!host) return;
      const stick = host.scrollTop + host.clientHeight >= host.scrollHeight - 8;
      host.innerHTML = logLines.map((l) => '<div class="run-detail-line ' + esc(l.className) + '"><span class="run-detail-ts">' + esc(l.ts) + "</span><span>" + esc(l.text) + "</span></div>").join("");
      if (stick) host.scrollTop = host.scrollHeight;
    },
  });
}

function chainBlock(job, table) {
  const stages = (job.stages || []).filter((s) => s.item.startsWith(table + "/"));
  const by = Object.fromEntries(stages.map((s) => [s.item.slice(table.length + 1), s]));
  const seen = STAGES.filter((s) => by[s]);
  const shown = seen.length ? STAGES.filter((s) => by[s] || (s !== "deduplicate" && s !== "transform")) : STAGES;
  return '<div class="atl-chain-wide"><span class="term-split-title">Steps of ' + esc(table) + " " +
    tip("Every table goes through these steps. The ones before Write only prepare the work, so they finish at once; the engine does it all during Write.") + "</span>" +
    '<ol class="atl-chain is-wide">' + shown.map((st) => {
      const r = by[st];
      const status = r ? r.status : "pending";
      return '<li class="atl-step ' + statusClass(status) + (LAZY_STAGES.has(st) ? " is-lazy" : " is-exec") + '"><span class="atl-step-dot"></span><span class="atl-step-name">' + esc(window.Ovid2Words.label(st)) + "</span>" +
        (r ? '<span class="atl-step-clock mono" data-item-clock=\'' + esc(JSON.stringify(r)) + "'>" + fmtClock(itemElapsed(r)) + "</span>" : "") + "</li>";
    }).join('<li class="atl-step-sep" aria-hidden="true">›</li>') + "</ol></div>";
}

/* A run that starts while its pipeline is open is picked automatically (the panel follows the latest). */
on("run-started", (configId) => { state.runSel.delete(configId); });

/* ----------------------------------------------------------- algorithm */

async function algorithmTab(n) {
  const still = onScreen();
  const m = n.meta;
  const pkgs = state.graph.nodes.filter((x) => x.kind === "package").map((x) => x.name).sort();
  const kindSpec = window.Ovid2Visibility ? window.Ovid2Visibility.kindSpec(m.kind) : null;
  const needsPkg = kindSpec ? !!kindSpec.package_required : m.package_required !== false;
  const usesTx = kindSpec ? !!kindSpec.uses_transformations : m.uses_transformations !== false;
  const lock = lockNote(n);
  let typeRows = fieldHtml("Type", '<input type="text" readonly value="' + esc(m.kind_label || m.kind) + '">', { help: "A pipeline keeps its type. For another type, create a new pipeline." });
  if (needsPkg) {
    typeRows += state.caps.write
      ? fieldHtml("Package", selectOf("pipeline", pkgs, m.pipeline), { help: "The package whose steps run. The engine is checked first: it has to support every step." }) +
        '<div class="atl-actions"><button type="button" class="button" data-assistant-control="off" data-algo-save>Use this package</button> <span class="pb-status" data-algo-status role="status"></span></div>'
      : fieldHtml("Package", '<input type="text" readonly value="' + esc(m.pipeline) + '">');
  }
  let html = '<div class="atl-pane atl-algo">' + lock + section("algo-type", "Type and package", '<div class="pg-fields">' + typeRows + "</div>");
  if (!needsPkg || !m.pipeline) {
    bodyEl.innerHTML = html + "</div>";
    return;
  }
  html += usesTx ? section("algo-assign", "Transforms", '<div data-algo-assign><p class="atl-loading">Loading…</p></div>') : "";
  html += section("algo-lanes", "Fields and their steps", '<div class="atl-lanes-shell"><div class="atl-lanes-bar" data-algo-tables></div><div class="atl-lanes-split"><div class="atl-lanes-host" data-lanes-host></div><div class="atl-editor-host" data-editor-host><p class="pg-none">Click a step to see it here.</p></div></div></div>');
  bodyEl.innerHTML = html + "</div>";
  if (usesTx) drawAssignments(n);
  let L;
  try { L = await pkgSummary(m.pipeline); } catch (err) { if (still()) $("[data-lanes-host]", bodyEl).innerHTML = '<p class="flash error">' + esc(err.message) + "</p>"; return; }
  if (!still()) return;
  const tables = L.tables.filter((t) => t.configured).map((t) => t.table);
  const table = current.extra.table && tables.includes(current.extra.table) ? current.extra.table : tables[0];
  if (!table) { $("[data-lanes-host]", bodyEl).innerHTML = '<p class="pg-none">This package has no tables yet.</p>'; return; }
  current.extra.table = table;
  $("[data-algo-tables]", bodyEl).innerHTML = '<label class="atl-tool"><span class="atl-tool-label">Table</span><select data-lanes-table aria-label="Table">' +
    tables.map((t) => "<option" + (t === table ? " selected" : "") + ">" + esc(t) + "</option>").join("") + "</select></label>";
  $("[data-lanes-table]", bodyEl).addEventListener("change", (e) => { current.extra.table = e.target.value; algorithmTab(n); });
  await drawLanes($("[data-lanes-host]", bodyEl), m.pipeline, table, {
    canWrite: state.caps.write,
    onOpenStep: (Lt, st) => openStepDoc($("[data-editor-host]", bodyEl), st, m.pipeline, { canWrite: state.caps.write, editable: Lt.editable }),
  });
}

/* The transform chains assigned per table (assignments.yaml), add / remove. */
async function drawAssignments(n) {
  const host = $("[data-algo-assign]", bodyEl);
  if (!host) return;
  const p = n.meta.pipeline;
  let doc, lib = [], priv = [], L;
  try {
    [doc, lib, priv, L] = await Promise.all([
      api("GET", "/pipeline-packages/" + enc(p) + "/transform-assignments"),
      api("GET", "/transform-library").catch(() => []),
      api("GET", "/pipeline-packages/" + enc(p) + "/transforms").catch(() => []),
      pkgSummary(p),
    ]);
  } catch (err) { host.innerHTML = '<p class="flash error">' + esc(err.message) + "</p>"; return; }
  const tables = (doc.parsed && doc.parsed.tables) || {};
  const editable = state.caps.write && L.editable !== false;
  const keys = Object.keys(tables).sort((a, b) => (a === "*" ? -1 : b === "*" ? 1 : a.localeCompare(b)));
  const rows = keys.flatMap((t) => (tables[t] || []).map((e, i) => ({ t, i, e })));
  const chains = [...new Set([...priv.map((c) => c.name), ...lib.map((c) => c.name)])].sort();
  const tableNames = ["*", ...L.tables.filter((t) => t.configured).map((t) => t.table)];
  host.innerHTML = '<table class="atl-table"><thead><tr><th>Table</th><th>Transform</th><th></th></tr></thead><tbody>' +
    (rows.map((r) => "<tr><td class=mono>" + esc(r.t === "*" ? "Every table" : r.t) + "</td><td class=mono>" +
      esc(r.e.spec || (r.e.steps || []).map((x) => window.Ovid2Words.label(x.op)).join(", then ")) + (r.e.enabled === false ? " (disabled)" : "") + "</td><td>" +
      (editable ? '<button type="button" class="atl-link" data-assistant-control="off" data-assign-del="' + esc(r.t) + '" data-assign-i="' + r.i + '">Remove</button>' : "") + "</td></tr>").join("") ||
      '<tr><td colspan="3">No transforms.</td></tr>') + "</tbody></table>" +
    (editable && chains.length ? '<form class="atl-actions atl-form" data-assign-form><label class="atl-tool"><span class="atl-tool-label">Transform</span><select name="chain" aria-label="Transform chain">' +
      chains.map((c) => "<option>" + esc(c) + "</option>").join("") + '</select></label><label class="atl-tool"><span class="atl-tool-label">Table</span><select name="table" aria-label="Table">' +
      tableNames.map((t) => '<option value="' + esc(t) + '">' + esc(t === "*" ? "Every table" : t) + "</option>").join("") + '</select></label><button type="submit" class="button" data-assistant-control="off">Add</button>' +
      '<span class="pb-status" data-assign-status></span></form>' : "") +
    (editable ? "" : L.editable === false ? '<p class="pg-note">Generated, read only.</p>' : "");
  const form = $("[data-assign-form]", host);
  const status = () => $("[data-assign-status]", host);
  if (form) form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    try {
      await api("POST", "/transform-library/" + enc(String(fd.get("chain"))) + "/assign", { pipeline: p, tables: [String(fd.get("table"))] });
      invalidatePackage(p);
      drawAssignments(n);
    } catch (err) { const st = status(); if (st) { st.textContent = err.message; st.className = "pb-status is-err"; } }
  });
  host.onclick = async (e) => {
    const del = e.target.closest("[data-assign-del]");
    if (!del) return;
    const t = del.dataset.assignDel, i = Number(del.dataset.assignI);
    const next = JSON.parse(JSON.stringify(doc.parsed || { v: 1, tables: {} }));
    next.tables[t].splice(i, 1);
    if (!next.tables[t].length) delete next.tables[t];
    try {
      const y = await import("/static/yaml_editor.js");
      await api("PUT", "/pipeline-packages/" + enc(p) + "/transform-assignments", { raw_text: y.yamlStringify(next) });
      invalidatePackage(p);
      drawAssignments(n);
    } catch (err) { del.textContent = err.message; }
  };
}

/* -------------------------------------------------- input · output · engine */

async function ioTab(n) {
  if (!state.caps.write) { bodyEl.innerHTML = '<p class="pg-none">Your role may not change pipelines.</p>'; return; }
  const still = onScreen();
  const d = await api("GET", "/pipelines/" + enc(n.name));
  if (!still()) return;
  const accounts = state.graph.nodes.filter((x) => x.kind === "account").sort((a, b) => a.name.localeCompare(b.name));
  const engines = state.graph.nodes.filter((x) => x.kind === "engine").map((x) => x.name).sort();
  const addrNode = (name) => state.byId.get("address:" + name);
  const cur = (name) => {
    const a = name && addrNode(name);
    if (!a || !a.meta.connection) return null;
    const dsp = String(a.meta.dataspace_path || "").replace(/^\/+/, "");
    return { connection: a.meta.connection, path: dsp.startsWith(a.meta.connection + "/") ? dsp.slice(a.meta.connection.length + 1) : "" };
  };
  const label = (name) => { const a = name && addrNode(name); return a ? (a.meta.connection ? a.meta.connection + ":" : "") + (a.label || a.name) : name || "Choose at run time"; };
  const pending = { input_address: d.input_address, output_address: d.output_address, engine: d.engine };
  const triggers = [["manual", "On demand"], ["cron", "On a schedule"], ["interval", "At a fixed interval"], ["watch", "When new data arrives"]];
  bodyEl.innerHTML = '<form class="atl-io" data-assistant-form="off" data-visibility-root>' + lockNote(n) +
    '<div class="atl-io-grid">' +
    section("io-input", "Input", '<p class="atl-io-cur"><b data-io-cur="input_address">' + esc(label(d.input_address)) + '</b></p><div data-picker="input"></div>', { extra: tip("The exact place the pipeline reads from. In a warehouse this is a schema.") }) +
    section("io-engine", "Engine and start", '<div class="pg-fields">' +
      fieldHtml("Engine", selectOf("engine", engines, d.engine), { help: "Where the steps run. It has to support every step of the package." }) +
      fieldHtml("Starts", selectOf("trigger_type", triggers, d.trigger.type)) +
      fieldHtml("Schedule", '<input type="text" name="trigger_cron" value="' + esc(d.trigger.cron || "") + '">', { help: "A cron expression, for example 0 3 * * * for every day at 3:00 AM.", attrs: 'data-show-when="trigger_type=cron"' }) +
      fieldHtml("Minutes between runs", '<input type="number" min="1" name="trigger_interval" value="' + esc(d.trigger.interval_minutes || "") + '">', { attrs: 'data-show-when="trigger_type=interval"' }) +
      '<div class="pg-check"><label><input type="checkbox" name="enabled" value="true"' + (d.enabled ? " checked" : "") + "> Enabled</label></div></div>") +
    section("io-output", "Output", '<p class="atl-io-cur"><b data-io-cur="output_address">' + esc(label(d.output_address)) + '</b></p><div data-picker="output"></div>', { extra: tip("The exact place the pipeline writes to. Read-only storage is not offered. In a warehouse this is a schema.") }) +
    '</div><p class="atl-actions"><button type="submit" class="button primary" data-assistant-control="off">Save</button> ' +
    '<a href="/pipelines/' + enc(n.name) + '/edit">Edit everything</a> <span class="pb-status" data-edit-status role="status"></span></p></form>';
  if (window.Ovid2Visibility) window.Ovid2Visibility.attach($("[data-visibility-root]", bodyEl));
  const status = $("[data-edit-status]", bodyEl);
  const say = (t, cls) => { status.textContent = t; status.className = "pb-status" + (cls ? " " + cls : ""); };
  for (const role of ["input", "output"]) {
    const key = role + "_address";
    new DsPicker($('[data-picker="' + role + '"]', bodyEl), {
      role, accounts, current: cur(d[key]),
      onPick: async (pick) => {
        say("Checking " + pick.label + "…");
        try {
          const r = await api("POST", "/addresses:resolve", { connection: pick.connection, path: pick.path });
          const c = await api("POST", "/atlas/rebind:check", { config: n.name, role, target: r.name });
          if (!c.ok) { say(c.reason, "is-err"); return; }
          pending[key] = r.name;
          $('[data-io-cur="' + key + '"]', bodyEl).textContent = pick.label;
          say("Save to keep " + pick.label + " as the " + role + ".");
        } catch (err) { say(err.message, "is-err"); }
      },
    });
  }
  $("form", bodyEl).addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const engine = String(fd.get("engine") || d.engine);
    if (engine !== d.engine) {
      const c = await api("POST", "/atlas/rebind:check", { config: n.name, role: "engine", target: engine }).catch((err) => ({ ok: false, reason: err.message }));
      if (!c.ok) { say(c.reason, "is-err"); return; }
    }
    const trigger = { type: String(fd.get("trigger_type")) };
    if (trigger.type === "cron") trigger.cron = String(fd.get("trigger_cron") || "");
    if (trigger.type === "interval") trigger.interval_minutes = Number(fd.get("trigger_interval") || 0) || null;
    if (trigger.type === "watch") trigger.watch_min_wait_minutes = d.trigger.watch_min_wait_minutes || null;
    const body = Object.assign(pipelineWrite(d), {
      input_address: pending.input_address || "", output_address: pending.output_address || "",
      engine, enabled: fd.get("enabled") === "true", trigger,
    });
    try {
      await api("PUT", "/pipelines/" + enc(n.name), body);
      say("Saved.", "is-ok");
      emit("refresh-graph");
    } catch (err) { say(err.message, "is-err"); }
  });
}

/* --------------------------------------------------------------- lanes */

async function lanesTab(n, extra) {
  if (n.kind !== "package") { bodyEl.innerHTML = '<p class="pg-none">Only a package has fields.</p>'; return; }
  const still = onScreen();
  const L = await pkgSummary(n.name);
  if (!still()) return;
  const tables = L.tables.filter((t) => t.configured).map((t) => t.table);
  const table = extra.table && tables.includes(extra.table) ? extra.table : tables[0];
  if (!table) { bodyEl.innerHTML = '<p class="pg-none">This package has no tables yet.</p>'; return; }
  current.extra.table = table;
  const health = [];
  if (state.health) for (const cid of configsUsing(n.id)) {
    const cfg = state.byId.get(cid);
    for (const a of [cfg && cfg.meta.input_address, cfg && cfg.meta.output_address]) {
      const h = a && state.health.addresses[a];
      if (h) for (const c of h.tables[table] || []) health.push(c);
    }
  }
  bodyEl.innerHTML = '<div class="atl-lanes-shell"><div class="atl-lanes-bar"><label class="atl-tool"><span class="atl-tool-label">Table</span><select data-lanes-table aria-label="Table">' +
    tables.map((t) => '<option' + (t === table ? " selected" : "") + ">" + esc(t) + "</option>").join("") + "</select></label></div>" +
    '<div class="atl-lanes-split"><div class="atl-lanes-host" data-lanes-host></div><div class="atl-editor-host" data-editor-host><p class="pg-none">Click a step to see it here.</p></div></div></div>';
  $("[data-lanes-table]", bodyEl).addEventListener("change", (e) => openTab("lanes", { table: e.target.value }));
  await drawLanes($("[data-lanes-host]", bodyEl), n.name, table, {
    health,
    canWrite: state.caps.write,
    onOpenStep: (Lt, s) => openStepDoc($("[data-editor-host]", bodyEl), s, n.name, { canWrite: state.caps.write, editable: Lt.editable }),
  });
}

/* ---------------------------------------------------------------- data */

async function dataTab(n, extra) {
  const still = onScreen();
  const base = n.kind === "account" ? "/" + n.name : n.meta.dataspace_path;
  const path = extra.path || base;
  if (!path) { bodyEl.innerHTML = '<p class="pg-none">This location cannot be opened here.</p>'; return; }
  current.extra.path = path;
  const crumbs = path.split("/").filter(Boolean);
  const crumbHtml = '<nav class="atl-crumbs">' + crumbs.map((c, i) =>
    '<button type="button" class="atl-link" data-assistant-control="data-crumb" data-assistant-label="Go up the data path" data-assistant-item="/' + esc(crumbs.slice(0, i + 1).join("/")) + '" data-ds-path="/' + esc(crumbs.slice(0, i + 1).join("/")) + '">' + esc(c) + "</button>").join(" / ") + "</nav>";
  if (extra.table) {
    bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="atl-loading">Reading ' + esc(extra.table) + "…</p></div>";
    let d, sample;
    try { d = await api("GET", "/dataspace/table?path=" + enc(extra.table)); } catch (err) { if (still()) bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="flash error">' + esc(err.message) + "</p></div>"; return; }
    const cols = (d.columns || []).map((c) => "<tr><td class=mono>" + esc(c.name) + "</td><td class=mono>" + esc(c.type) + "</td><td>" + (c.nullable === false ? "Always filled" : "") + "</td></tr>").join("");
    let sampleHtml = '<p><button type="button" class="button" data-assistant-control="load-sample" data-ds-sample="' + esc(extra.table) + '">Show sample rows</button> ' + tip("Up to 50 rows of the table. The values can be health data: an agent needs a person's approval to read them.") + "</p>";
    if (extra.sample) {
      try {
        sample = await api("GET", "/dataspace/table/sample?limit=50&path=" + enc(extra.table));
        sampleHtml = '<div class="atl-sample"><table class="atl-table"><thead><tr>' + sample.columns.map((c) => "<th>" + esc(c) + "</th>").join("") + "</tr></thead><tbody>" +
          sample.rows.map((r) => "<tr>" + r.map((v) => "<td>" + esc(v == null ? "" : v) + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>" +
          (sample.message ? '<p class="pg-note">' + esc(sample.message) + "</p>" : "");
      } catch (err) { sampleHtml = '<p class="flash error">' + esc(err.message) + "</p>"; }
    }
    if (!still()) return;
    bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<h3 class="atl-h">' + esc(d.name || extra.table) + "</h3>" +
      factsDl([["Format", esc(d.format || d.kind || "")], ["Rows", d.row_count != null ? Number(d.row_count).toLocaleString() + (d.row_count_exact ? "" : " (about)") : ""],
        ["Size", d.size_bytes != null ? (d.size_bytes / 1048576).toFixed(1) + " MB" : ""], ["Changed", esc(fmtWhen(d.modified_at))]]) +
      (d.message ? '<p class="pg-note">' + esc(d.message) + "</p>" : "") +
      '<details open><summary data-assistant-control="columns">' + window.Ovid2Words.plural((d.columns || []).length, "column") + '</summary><table class="atl-table"><tbody>' + cols + "</tbody></table></details>" +
      sampleHtml + "</div>";
    return;
  }
  bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="atl-loading">Loading…</p></div>';
  let L;
  try { L = await api("GET", "/dataspace?path=" + enc(path)); } catch (err) { if (still()) bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="flash error">' + esc(err.message) + "</p></div>"; return; }
  if (!still()) return;
  bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml +
    (L.message ? '<p class="pg-note">' + esc(L.message) + "</p>" : "") +
    '<ul class="atl-rows">' + (L.entries || []).map((e) => {
      const leaf = e.kind === "table" || e.kind === "file";
      return '<li class="atl-row" ' + (leaf ? 'data-ds-table="' + esc(e.path) + '"' : 'data-ds-path="' + esc(e.path) + '"') + '><span class="atl-glyph">' + (leaf ? "▦" : "▸") + "</span>" +
        '<span class="atl-row-name mono">' + esc(e.name) + "</span>" +
        (e.row_count != null ? '<span class="atl-sub">' + Number(e.row_count).toLocaleString() + " rows</span>" : "") +
        (e.size_bytes != null ? '<span class="atl-sub">' + (e.size_bytes / 1048576).toFixed(1) + " MB</span>" : "") + "</li>";
    }).join("") + ((L.entries || []).length ? "" : '<li class="atl-row">This folder is empty.</li>') + "</ul></div>";
}

/* ---------------------------------------------------------------- edit */

function fieldInput(f, value, prefix) {
  const id = prefix + f.name;
  const w = f.multiline ? "multiline" : f.widget && f.widget !== "str" ? f.widget : f.type || "str";
  const v = value == null ? "" : value;
  let input;
  if (w === "choices") {
    input = '<select name="' + esc(id) + '">' + (f.required ? "" : '<option value="">Default' + (f.default != null && f.default !== "" ? ": " + esc(window.Ovid2Words.label(f.default)) : "") + "</option>") +
      (f.choices || []).map((c) => '<option value="' + esc(c) + '"' + (String(v) === String(c) ? " selected" : "") + ">" + esc(window.Ovid2Words.label(c)) + "</option>").join("") + "</select>";
  } else if (w === "bool") {
    input = '<select name="' + esc(id) + '"><option value="">Default' + (f.default != null ? ": " + esc(window.Ovid2Words.label(String(f.default))) : "") + "</option>" +
      ["true", "false"].map((c) => '<option value="' + c + '"' + (String(v).toLowerCase() === c ? " selected" : "") + ">" + (c === "true" ? "Yes" : "No") + "</option>").join("") + "</select>";
  } else if (w === "multiline") {
    input = '<textarea name="' + esc(id) + '" rows="3">' + esc(v) + "</textarea>";
  } else {
    input = '<input type="' + (prefix === "sec_" ? "password" : w === "int" ? "number" : "text") + '" name="' + esc(id) + '" value="' + esc(v) + '"' + (f.required ? " required" : "") + ">";
  }
  return fieldHtml(window.Ovid2Words.label(f.name), input, { help: f.help, required: f.required, wide: w === "multiline" });
}

/* ``options``: values, or [value, words] pairs. */
function selectOf(name, options, value) {
  const pairs = options.map((o) => (Array.isArray(o) ? o : [o, o]));
  if (value && !pairs.some(([v]) => v === value)) pairs.push([value, value]);
  return '<select name="' + esc(name) + '">' +
    pairs.map(([v, words]) => '<option value="' + esc(v) + '"' + (v === value ? " selected" : "") + ">" + esc(words) + "</option>").join("") + "</select>";
}

async function editTab(n) {
  if (!state.caps.write) { bodyEl.innerHTML = '<p class="pg-none">Your role may not edit this.</p>'; return; }
  const still = onScreen();
  const lock = lockNote(n);
  if (n.kind === "package") { openTab("lanes"); return; }
  if (n.kind === "workflow") { bodyEl.innerHTML = '<div class="atl-pane">' + lock + '<p>' + link("/workflows/" + enc(n.name), "Edit this workflow") + "</p></div>"; return; }
  if (n.kind === "config") { openTab("io"); return; }
  if (n.kind === "address") {
    if (!n.meta.connection) { bodyEl.innerHTML = '<div class="atl-pane">' + lock + '<p>' + link("/addresses/" + enc(n.name) + "/edit", "Edit this location") + "</p></div>"; return; }
    const [d, spec] = await Promise.all([api("GET", "/addresses/" + enc(n.name)), api("GET", "/atlas/forms/location/" + enc(n.meta.type || ""))]);
    if (!still()) return;
    const accounts = state.graph.nodes.filter((x) => x.kind === "account").map((x) => x.name);
    bodyEl.innerHTML = '<form data-assistant-form="off" data-edit="address">' + lock + '<div class="pg-fields">' +
      fieldHtml("Storage account", selectOf("connection", accounts, d.connection)) +
      spec.args.map((f) => fieldInput(f, (d.location || {})[f.name], "loc_")).join("") + "</div>" +
      '<p class="atl-actions"><button type="submit" class="button primary" data-assistant-control="off">Save</button> <span class="pb-status" data-edit-status role="status"></span></p></form>';
    $("form", bodyEl).addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const location = {};
      for (const f of spec.args) { const v = fd.get("loc_" + f.name); if (v != null && String(v) !== "") location[f.name] = (f.type === "bool" || f.widget === "bool") ? String(v) === "true" : String(v); }
      const status = $("[data-edit-status]", bodyEl);
      try {
        await api("PUT", "/addresses/" + enc(n.name), { connection: String(fd.get("connection")), location });
        status.textContent = "Saved."; status.className = "pb-status is-ok";
        emit("refresh-graph");
      } catch (err) { status.textContent = err.message; status.className = "pb-status is-err"; }
    });
    return;
  }
  if (n.kind === "account" || n.kind === "engine") {
    const isEng = n.kind === "engine";
    if (isEng && !n.meta.configured) { bodyEl.innerHTML = '<div class="atl-pane"><p>A built-in engine has no settings. ' + link("/engines/new", "New engine") + "</p></div>"; return; }
    const [d, spec] = await Promise.all([api("GET", (isEng ? "/engines/" : "/connections/") + enc(n.name)), api("GET", "/atlas/forms/" + (isEng ? "engine" : "connection") + "/" + enc(n.meta.type))]);
    if (!still()) return;
    bodyEl.innerHTML = '<form data-assistant-form="off">' + lock + '<div class="pg-fields">' +
      spec.args.map((f) => fieldInput(f, (d.args || {})[f.name], "arg_")).join("") +
      spec.secrets.map((f) => fieldInput(f, (d.secrets || {})[f.name] ? "***" : "", "sec_")).join("") + "</div>" +
      '<p class="atl-actions"><button type="submit" class="button primary" data-assistant-control="off">Save</button> <span class="pb-status" data-edit-status role="status"></span> ' +
      tip("A stored secret is never shown. Leave *** to keep it.") + "</p></form>";
    $("form", bodyEl).addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const args = {}, secrets = {};
      for (const f of spec.args) { const v = fd.get("arg_" + f.name); if (v != null && String(v) !== "") args[f.name] = String(v); }
      for (const f of spec.secrets) { const v = fd.get("sec_" + f.name); if (v != null && String(v) !== "") secrets[f.name] = String(v); }
      const status = $("[data-edit-status]", bodyEl);
      try {
        await api("PUT", (isEng ? "/engines/" : "/connections/") + enc(n.name), { type: n.meta.type, args, secrets, secret_ref: d.secret_ref || null });
        status.textContent = "Saved."; status.className = "pb-status is-ok";
        emit("refresh-graph");
      } catch (err) { status.textContent = err.message; status.className = "pb-status is-err"; }
    });
  }
}

export function pipelineWrite(d) {
  return {
    kind: d.kind, cdm: d.cdm, input_cdm: d.input_cdm, pipeline: d.pipeline, input_address: d.input_address,
    output_address: d.output_address, tables: d.tables, transformations: d.transformations, packages: d.packages,
    engine: d.engine, description: d.description, workers: d.workers, sf_account: d.sf_account,
    stderr_log: d.stderr_log, allow_overwrite: d.allow_overwrite, enabled: d.enabled, trigger: d.trigger,
  };
}

/* ------------------------------------------------------------- steward */

async function stewardTab(n) {
  const sel = [...new Set([n.id, ...state.pinned])].slice(0, 12);
  bodyEl.innerHTML = '<div class="atl-pane">' +
    '<p>About ' + sel.map((i) => nodeLink(i)).join(" ") + " " + tip("Press p on a selected part to add it. Agent Ovid reads names and settings, never row values or secrets. What it suggests runs only when you say so.") + "</p>" +
    '<textarea class="wide" rows="3" data-steward-q aria-label="Your question" placeholder="Why does this take longer than last week?"></textarea>' +
    '<p class="atl-actions"><button type="button" class="button primary" data-assistant-control="off" data-steward-ask>Ask</button></p></div>';
}

function askSteward(q) {
  // The selection travels as page context (window.Ovid2Atlas.context(),
  // read by llm_panel.js); pinned nodes ride along as a short hint.
  const n = state.byId.get(current.id);
  const sel = [...new Set([n.id, ...state.pinned])].slice(0, 12);
  const prompt = sel.length > 1 ? "[About: " + sel.join(", ") + "]\n" + q : q;
  const input = document.getElementById("llm-input");
  const form = document.getElementById("llm-form");
  if (!input || !form || !window.Ovid2Llm) return;
  window.Ovid2Llm.open();
  input.value = prompt;
  if (form.requestSubmit) form.requestSubmit(); else form.dispatchEvent(new Event("submit"));
}

/* ------------------------------------------------------------- actions */

const TABS = { overview, run: runTab, algorithm: algorithmTab, io: ioTab, lanes: lanesTab, data: dataTab, edit: editTab, steward: stewardTab };

async function onBodyClick(e) {
  const pf = e.target.closest("[data-panel-fold]");
  if (pf) {
    const key = pf.dataset.panelFold;
    const folded = toggleCollapsed("panel", key);
    const sec = pf.closest("[data-fold-section]");
    if (sec) sec.classList.toggle("is-folded", folded);
    pf.setAttribute("aria-expanded", String(!folded));
    if (key === "events" && current.tab === "run") { runKey = ""; const n = state.byId.get(current.id); if (n) refreshRun(n); }
    return;
  }
  const rp2 = e.target.closest("[data-run-pick]");
  if (rp2) { pickRun(rp2.dataset.runPick); return; }
  const rs = e.target.closest("[data-run-step]");
  if (rs) { stepRun(Number(rs.dataset.runStep)); return; }
  const as = e.target.closest("[data-algo-save]");
  if (as) { saveAlgorithm(); return; }
  const g = e.target.closest("[data-goto]");
  if (g) { emit("goto", g.dataset.goto); return; }
  const tg = e.target.closest("[data-tab-go]");
  if (tg) { openTab(tg.dataset.tabGo); return; }
  const ln = e.target.closest("[data-lanes]");
  if (ln) { openTab("lanes", { table: ln.dataset.lanes }); return; }
  const ds = e.target.closest("[data-ds-path]");
  if (ds) { current.extra = { path: ds.dataset.dsPath }; render(); return; }
  const dt = e.target.closest("[data-ds-table]");
  if (dt) { current.extra = { path: current.extra.path, table: dt.dataset.dsTable }; render(); return; }
  const smp = e.target.closest("[data-ds-sample]");
  if (smp) { current.extra = Object.assign({}, current.extra, { sample: true }); render(); return; }
  const rt = e.target.closest("[data-run-table]");
  if (rt) { current.extra.table = rt.dataset.runTable; refreshRun(state.byId.get(current.id)); return; }
  const rp = e.target.closest("[data-replay]");
  if (rp) { let j = null; try { j = JSON.parse(rp.dataset.replayJob); } catch (_e) { /* ignore */ } emit("replay", { configId: current.id, job: j }); return; }
  const ask = e.target.closest("[data-steward-ask]");
  if (ask) { const q = $("[data-steward-q]", bodyEl).value.trim(); if (q) askSteward(q); return; }
  const d = e.target.closest("[data-do]");
  if (d) emit("action", { id: current.id, act: d.dataset.do });
}

/* Pick a run from the history (``null`` = follow the latest again). */
function pickRun(id) {
  const n = state.byId.get(current.id);
  if (!n) return;
  const runs = runsOf(n);
  if (runs.length && (runs[0].instance_id || runs[0].job_id) === id) state.runSel.delete(n.id);
  else state.runSel.set(n.id, id);
  current.extra.table = "";
  refreshRun(n);
}

/* ‹ older / › newer. */
function stepRun(delta) {
  const n = state.byId.get(current.id);
  if (!n) return;
  const runs = runsOf(n);
  const r = chosenRun(n);
  const i = r ? runs.indexOf(r) : 0;
  const next = runs[Math.max(0, Math.min(runs.length - 1, i + delta))];
  if (next) pickRun(next.instance_id || next.job_id);
}

/* Switch the package a config runs (checked by the rebind dry run first). */
async function saveAlgorithm() {
  const n = state.byId.get(current.id);
  const sel = $('select[name="pipeline"]', bodyEl);
  const status = $("[data-algo-status]", bodyEl);
  if (!n || !sel) return;
  const say = (t, cls) => { status.textContent = t; status.className = "pb-status" + (cls ? " " + cls : ""); };
  if (sel.value === n.meta.pipeline) { say("This package is already in use."); return; }
  const c = await api("POST", "/atlas/rebind:check", { config: n.name, role: "package", target: sel.value }).catch((err) => ({ ok: false, reason: err.message }));
  if (!c.ok) { say(c.reason, "is-err"); return; }
  try {
    const d = await api("GET", "/pipelines/" + enc(n.name));
    await api("PUT", "/pipelines/" + enc(n.name), Object.assign(pipelineWrite(d), c.patch));
    say("Saved.", "is-ok");
    emit("refresh-graph");
  } catch (err) { say(err.message, "is-err"); }
}

/* Keyboard: ← / → step through the history while the run tab has focus. */
document.addEventListener("keydown", (e) => {
  if (current.tab !== "run" || !bodyEl || !bodyEl.contains(document.activeElement)) return;
  if (e.target.closest("input, textarea, select")) return;
  if (e.key === "ArrowLeft") { e.preventDefault(); stepRun(1); }
  else if (e.key === "ArrowRight") { e.preventDefault(); stepRun(-1); }
  else if ((e.key === "Enter" || e.key === " ") && e.target.closest("[data-run-pick]")) { e.preventDefault(); pickRun(e.target.closest("[data-run-pick]").dataset.runPick); }
});

export function rerender() { render(); }

export { TAB_LABEL, $$ };
