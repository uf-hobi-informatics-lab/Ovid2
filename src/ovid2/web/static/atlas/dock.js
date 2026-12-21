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
import { DsPicker } from "/static/atlas/picker.js";
import { $, $$, api, enc, esc, fmtClock, fmtDur, fmtWhen, itemElapsed, parseTs, statusClass, tip } from "/static/atlas/util.js";
import { createEventReader } from "/static/display/terminal/reader.js";
import { formatEvent } from "/static/display/terminal/formatter.js";

const TAB_LABEL = { overview: "overview", run: "run", algorithm: "algorithm & transforms", io: "input · output · engine", lanes: "lanes", data: "data space", edit: "edit", steward: "ask steward" };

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
    if (n && n.kind === "package") { invalidatePackage(n.name); emit("refresh-node", n.id); }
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
  tabsEl.innerHTML = tabs.map((t) => '<button type="button" role="tab" class="atlas-tab' + (t === current.tab ? " is-on" : "") +
    '" data-assistant-control="dock-tab" data-assistant-label="Panel tab" data-assistant-item="' + t + '" data-tab="' + t + '" aria-selected="' + (t === current.tab) + '">' + TAB_LABEL[t] + "</button>").join("") +
    '<span class="atlas-dock-title mono"><span class="atl-glyph is-' + n.kind + '">' + KINDS[n.kind].glyph + "</span> " + esc(n.name) + "</span>";
}

/* Select a node; ``tab`` optional; ``extra`` carries e.g. {table, path, step}. */
export function show(id, tab, extra) {
  emit("dock-open");
  const n = state.byId.get(id);
  if (!n) { bodyEl.innerHTML = '<p class="empty">Select a card.</p>'; tabsEl.innerHTML = ""; return; }
  if (editorDirty() && current.id !== id && !window.confirm("Discard unsaved changes in the editor?")) return;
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

function render() {
  closeReader();
  parkEditor(root);
  const n = state.byId.get(current.id);
  if (!n) return;
  emit("presence-mode", current.tab === "edit" || current.tab === "lanes" ? "edit" : "view");
  const fn = TABS[current.tab] || TABS.overview;
  Promise.resolve(fn(n, current.extra)).catch((err) => { bodyEl.innerHTML = '<p class="flash error">' + esc(err.message) + "</p>"; });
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
  return locks.length ? '<p class="flash warn small">' + esc(locks.map((p) => p.display_name).join(", ")) + " is editing this right now.</p>" : "";
}

function factsDl(pairs) {
  return '<dl class="atl-dl">' + pairs.filter(([, v]) => v != null && v !== "").map(([k, v]) => "<dt>" + esc(k) + "</dt><dd>" + v + "</dd>").join("") + "</dl>";
}

const link = (href, label) => '<a href="' + esc(href) + '">' + esc(label) + "</a>";
const nodeLink = (id, label) => '<button type="button" class="atl-link mono" data-assistant-control="goto-node" data-assistant-label="Open a linked node" data-assistant-item="' + esc(id) + '" data-goto="' + esc(id) + '">' + esc(label || id.split(":").slice(1).join(":")) + "</button>";

async function overview(n) {
  const m = n.meta;
  let html = lockNote(n);
  if (n.kind === "config") {
    const job = jobFor(n.id);
    const heat = state.heat && state.heat.configs[n.name];
    const drift = state.drift && state.drift.configs[n.name];
    html += factsDl([
      ["kind", esc(m.kind_label)],
      ["package", m.pipeline ? nodeLink("package:" + m.pipeline, m.pipeline) : ""],
      ["input", m.input_address ? nodeLink("address:" + m.input_address, m.input_address) : '<span class="nw-muted">choose at run time</span>'],
      ["engine", nodeLink("engine:" + m.engine, m.engine)],
      ["output", m.output_address ? nodeLink("address:" + m.output_address, m.output_address) : '<span class="nw-muted">choose at run time</span>'],
      ["tables", esc((m.tables || []).join(", "))],
      ["trigger", esc(m.trigger) + (m.enabled ? "" : " (disabled)")],
      ["last run", job ? '<span class="atl-status ' + statusClass(jobStatus(job)) + '">' + esc(jobStatus(job)) + "</span> " + esc((job.submitted_at || "").slice(0, 19).replace("T", " ")) : "—"],
      ["typical", heat ? fmtDur(heat.median_ms) + " over " + heat.runs + " runs" + (heat.failed ? ", " + heat.failed + " failed" : "") : ""],
      ["changed", drift && drift.changed && drift.changed.length ? drift.changed.map((c) => nodeLink(c.node) + " " + esc(c.at.slice(0, 16).replace("T", " "))).join("<br>") : ""],
    ]);
    html += '<p class="atl-actions">' + (state.caps.run ? '<button type="button" class="button small primary" data-assistant-control="off" data-do="run">▶ run now</button> ' : "") +
      '<button type="button" class="button small" data-assistant-control="blast-radius" data-do="impact">blast radius</button> ' +
      link("/pipelines/" + enc(n.name), "pipeline page") + " · " + link("/runs", "jobs") + "</p>";
    try {
      const d = await api("GET", "/atlas/nodes/" + enc(n.id));
      const jobs = d.recent_jobs || [];
      if (jobs.length) {
        html += '<h3 class="atl-h">recent runs ' + tip("Replay any finished run on the canvas: the beam and the table rows animate along the run's saved timeline.") + '</h3><ul class="atl-rows">' + jobs.map((j) =>
          '<li class="atl-row table-row ' + statusClass(j.status) + '"><span class="table-row-dot ' + statusClass(j.status) + '"></span>' +
          '<span class="atl-row-name mono">' + esc((j.submitted_at || "").slice(0, 19).replace("T", " ")) + "</span>" +
          '<span class="atl-sub mono small">' + esc(j.status) + (j.started_at && j.ended_at ? " · " + fmtDur(parseTs(j.ended_at) - parseTs(j.started_at)) : "") + "</span>" +
          (j.instance_id ? '<a class="atl-link" href="/runs/' + esc(j.instance_id) + '">console</a>' : "") +
          (j.instance_id && !["running", "queued"].includes(j.status) ? '<button type="button" class="atl-link" data-assistant-control="replay" data-assistant-label="Replay a past run" data-assistant-item="' + esc(j.instance_id) + '" data-replay="' + esc(j.instance_id) + '" data-replay-job=\'' + esc(JSON.stringify(j)) + "'>replay</button>" : "") +
          "</li>").join("") + "</ul>";
      }
    } catch (_e) { /* the facts are enough */ }
  } else if (n.kind === "package") {
    html += factsDl([["cdm", esc(m.cdm)], ["profile", esc(m.profile)], ["template", esc(m.template)], ["tables", String(m.formatted_tables)],
      ["fixers", esc(m.fixer_source || "—")], ["editing", m.editable ? (state.caps.write ? "editable" : "read-only (needs manage-config)") : "generated port — read-only"],
      ["used by", configsUsing(n.id).map((c) => nodeLink(c)).join(", ")]]);
    html += '<p class="atl-actions">' + link("/pipeline-packages/" + enc(n.name) + "/builder", "builder") + " · " + link("/pipeline-packages/" + enc(n.name), "package hub") + "</p>";
    try {
      const L = await pkgSummary(n.name);
      html += '<h3 class="atl-h">tables</h3><ul class="atl-rows">' + L.tables.filter((t) => t.configured).map((t) =>
        '<li class="atl-row" data-lanes="' + esc(t.table) + '"><span class="atl-row-name mono">' + esc(t.table) + '</span><span class="atl-sub small">' + t.fields + " fields</span></li>").join("") + "</ul>";
    } catch (err) { html += '<p class="flash error">' + esc(err.message) + "</p>"; }
  } else if (n.kind === "engine") {
    html += factsDl([["type", esc(m.type)], ["family", esc(m.family)], ["config", m.configured ? "saved engine config" : "built-in type"],
      ["capabilities", '<span class="small mono">' + esc((m.capabilities || []).join(" · ")) + "</span>"],
      ["used by", configsUsing(n.id).map((c) => nodeLink(c)).join(", ")]]);
    if (m.configured) html += '<p class="atl-actions">' + link("/engines/" + enc(n.name) + "/edit", "engine page") + "</p>";
  } else if (n.kind === "account") {
    html += factsDl([["type", esc(m.type)], ["read-only", m.read_only ? "yes (never an output)" : "no"], ["data space", esc(m.dataspace_path)]]);
    html += '<p class="atl-actions">' + (state.caps.data ? '<button type="button" class="button small" data-assistant-control="browse-data" data-tab-go="data">browse data</button> ' : "") +
      link("/connections/" + enc(n.name) + "/edit", "storage account page") + "</p>";
  } else if (n.kind === "address") {
    html += factsDl([["account", m.connection ? nodeLink("account:" + m.connection, m.connection) : "legacy"], ["location", '<code>' + esc(JSON.stringify(m.location || {})) + "</code>"],
      ["data space", esc(m.dataspace_path || "")], ["used by", configsUsing(n.id).map((c) => nodeLink(c)).join(", ")]]);
    const h = state.health && state.health.addresses[n.name];
    if (h) {
      html += '<h3 class="atl-h">data health ' + tip("The latest health run on this location. Each failed check is pinned to the tables its metrics point at, with the fixers / transforms the check catalogue recommends.") + "</h3>" +
        '<p class="small mono">' + esc((h.generated_at || "").slice(0, 16).replace("T", " ")) + " · " + esc(JSON.stringify(h.summary)) + "</p>" +
        '<ul class="atl-rows">' + Object.entries(h.tables).map(([t, list]) => list.map((c) =>
          '<li class="atl-row"><span class="atl-badge is-health sev-' + esc(c.severity) + '">' + esc(c.severity) + '</span><span class="atl-row-name mono">' + esc(t) + " · " + esc(c.check_id) + " " + esc(c.name || "") + "</span>" +
          '<span class="atl-sub small">' + c.exceptions + " exc.</span>" + ((c.remediation.fixers || []).length ? '<span class="atl-sub small">fix: ' + esc(c.remediation.fixers.join(", ")) + "</span>" : "") + "</li>").join("")).join("") + "</ul>";
    }
    html += '<p class="atl-actions">' + (state.caps.data ? '<button type="button" class="button small" data-assistant-control="browse-data" data-tab-go="data">browse data</button> ' : "") +
      '<button type="button" class="button small" data-assistant-control="blast-radius" data-do="impact">blast radius</button></p>';
  } else if (n.kind === "workflow") {
    html += factsDl([["trigger", esc(m.trigger)], ["enabled", m.enabled ? "yes" : "no"], ["last run", esc(m.last_run_status || "—")],
      ["steps", (m.steps || []).map((s) => nodeLink("config:" + s.pipeline, s.label || s.id)).join(" → ")]]);
    html += '<p class="atl-actions">' + (state.caps.run ? '<button type="button" class="button small primary" data-assistant-control="off" data-do="run-workflow">▶ run workflow</button> ' : "") +
      link("/workflows/" + enc(n.name), "workflow canvas") + "</p>";
  }
  bodyEl.innerHTML = '<div class="atl-pane">' + html + "</div>";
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
  const hist = state.runs.get(n.id) || [];
  const live = state.liveByConfig.get(n.id) || [];
  const by = new Map(hist.map((r) => [r.instance_id || r.job_id, r]));
  for (const j of live) by.set(j.instance_id || j.job_id, Object.assign({}, by.get(j.instance_id || j.job_id) || {}, j));
  return [...by.values()].sort((a, b) => String(b.submitted_at).localeCompare(String(a.submitted_at)));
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

function historyHtml(n) {
  const runs = runsOf(n);
  const sel = chosenRun(n);
  if (!runs.length) return '<p class="empty small">No runs yet.</p>';
  return '<ol class="atl-hist" role="listbox" aria-label="Run history">' + runs.map((r, i) => {
    const st = runStatusOf(r);
    const id = r.instance_id || r.job_id;
    const on = sel && id === (sel.instance_id || sel.job_id);
    const dur = r.started_at ? fmtDur((parseTs(r.ended_at) || parseTs(r.started_at)) - parseTs(r.started_at)) : "";
    const c = r.counts || null;
    return '<li role="option" aria-selected="' + String(!!on) + '" class="atl-hrow st-' + esc(st) + (on ? " is-on" : "") + (LIVE_ST.has(r.status) ? " is-live" : "") + '" data-run-pick="' + esc(id) + '" tabindex="0">' +
      '<span class="atl-dot st-' + esc(st) + '" aria-hidden="true"></span>' +
      '<span class="atl-hwhen mono">' + esc(fmtWhen(r.submitted_at)) + (i === 0 ? ' <span class="atl-hlatest">latest</span>' : "") + "</span>" +
      '<span class="atl-hmeta mono small">' + esc(st) +
      (LIVE_ST.has(r.status) && r.started_at ? ' · <span data-clock-short="1" data-clock-start="' + esc(r.started_at) + '"></span>' : dur ? " · " + esc(dur) : "") +
      (c && c.total ? " · " + c.done + "/" + c.total : "") + "</span></li>";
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
    '<span class="mono atl-run-when">' + (r ? esc(fmtWhen(r.submitted_at)) : "no run yet") + "</span>" +
    (r ? '<span class="atl-status ' + statusClass(st) + '">' + esc(st) + "</span>" : "") +
    (r && r.error ? '<span class="atl-run-err small" title="' + esc(r.error) + '">' + esc(String(r.error).slice(0, 80)) + "</span>" : "") +
    '<span class="pl-flex"></span>' + clock + '<span class="atl-c-transport">' + tr + "</span>" +
    (r && r.instance_id ? '<a class="atl-link small" href="/runs/' + esc(r.instance_id) + '">run page</a>' : "") + "</div>";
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
      '<span class="atl-sub small mono">' + esc(s) + "</span>" +
      (it ? '<span class="atl-row-clock mono' + (s === "running" ? " is-live" : "") + '" data-item-clock=\'' + esc(JSON.stringify(it)) + "'>" + fmtClock(itemElapsed(it)) + "</span>" : "") + "</li>";
  }).join("") || '<li class="atl-row small">' + (live ? "waiting for the first table…" : "no table timings saved") + "</li>") + "</ul>";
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
    '<aside class="atl-runside">' + section("history", "runs", '<div data-run-history>' + historyHtml(n) + "</div>") + "</aside>" +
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
      section("tables", "tables", '<div data-run-tables-host>' + tablesHtml(r) + "</div>") +
      section("events", "events", '<div class="run-detail-log atl-log mono" data-run-log></div>', { extra: tip("The run's event log. Steps before write only build the lazy plan (instant); the engine does the work during write.") }) +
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
  return '<div class="atl-chain-wide"><span class="term-split-title">chain · <span class="mono">' + esc(table) + "</span> " +
    tip("Every table passes read → format → … → fix → write. Steps before write only build Spark's / DuckDB's lazy plan, so they finish almost instantly; the engine executes the whole chain during write. Pending steps are hollow, finished ones filled, the running one pulses.") + "</span>" +
    '<ol class="atl-chain is-wide">' + shown.map((st) => {
      const r = by[st];
      const status = r ? r.status : "pending";
      return '<li class="atl-step ' + statusClass(status) + (LAZY_STAGES.has(st) ? " is-lazy" : " is-exec") + '"><span class="atl-step-dot"></span><span class="atl-step-name">' + esc(st) + "</span>" +
        (r ? '<span class="atl-step-clock mono" data-item-clock=\'' + esc(JSON.stringify(r)) + "'>" + fmtClock(itemElapsed(r)) + "</span>" : "") + "</li>";
    }).join('<li class="atl-step-sep" aria-hidden="true">›</li>') + "</ol></div>";
}

/* A run that starts while its pipeline is open is picked automatically (the panel follows the latest). */
on("run-started", (configId) => { state.runSel.delete(configId); });

/* ----------------------------------------------------------- algorithm */

async function algorithmTab(n) {
  const m = n.meta;
  const pkgs = state.graph.nodes.filter((x) => x.kind === "package").map((x) => x.name).sort();
  const kindSpec = window.Ovid2Visibility ? window.Ovid2Visibility.kindSpec(m.kind) : null;
  const needsPkg = kindSpec ? !!kindSpec.package_required : m.package_required !== false;
  const usesTx = kindSpec ? !!kindSpec.uses_transformations : m.uses_transformations !== false;
  const lock = lockNote(n);
  let typeRows = "<tr><th>type " + tip("The run kind. Changing it changes what the pipeline is (its fields and stages): create a new pipeline for another kind.") + "</th><td><span class=\"mono\">" + esc(m.kind_label || m.kind) + "</span></td></tr>";
  if (needsPkg) {
    typeRows += "<tr><th>package " + tip("The algorithm: the pipeline package whose formatters, transforms, mappers and fixers run. Switching it is checked against the engine's capabilities first.") + "</th><td>" +
      (state.caps.write ? selectOf("pipeline", pkgs, m.pipeline) + ' <button type="button" class="button small" data-assistant-control="off" data-algo-save>use</button> <span class="pb-status small" data-algo-status></span>' : '<span class="mono">' + esc(m.pipeline) + "</span>") + "</td></tr>";
  }
  let html = '<div class="atl-pane atl-algo">' + lock + section("algo-type", "pipeline type", '<table class="kv-table edit atl-form"><tbody>' + typeRows + "</tbody></table>");
  if (!needsPkg || !m.pipeline) {
    bodyEl.innerHTML = html + "</div>";
    return;
  }
  html += usesTx ? section("algo-assign", "transformations", '<div data-algo-assign><p class="atl-loading small">loading</p></div>') : "";
  html += section("algo-lanes", "fields & functions", '<div class="atl-lanes-shell"><div class="atl-lanes-bar" data-algo-tables></div><div class="atl-lanes-split"><div class="atl-lanes-host" data-lanes-host></div><div class="atl-editor-host" data-editor-host><p class="empty small">Click a chip to open its spec.</p></div></div></div>');
  bodyEl.innerHTML = html + "</div>";
  if (usesTx) drawAssignments(n);
  let L;
  try { L = await pkgSummary(m.pipeline); } catch (err) { $("[data-lanes-host]", bodyEl).innerHTML = '<p class="flash error">' + esc(err.message) + "</p>"; return; }
  const tables = L.tables.filter((t) => t.configured).map((t) => t.table);
  const table = current.extra.table && tables.includes(current.extra.table) ? current.extra.table : tables[0];
  if (!table) { $("[data-lanes-host]", bodyEl).innerHTML = '<p class="empty">No configured tables.</p>'; return; }
  current.extra.table = table;
  $("[data-algo-tables]", bodyEl).innerHTML = '<label class="atl-tool"><span class="atl-tool-label">table</span><select data-lanes-table aria-label="Table">' +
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
  host.innerHTML = '<table class="atl-table small"><thead><tr><th>table</th><th>chain</th><th></th></tr></thead><tbody>' +
    (rows.map((r) => "<tr><td class=mono>" + esc(r.t === "*" ? "every table" : r.t) + "</td><td class=mono>" +
      esc(r.e.spec || "inline: " + (r.e.steps || []).map((x) => x.op).join(" → ")) + (r.e.enabled === false ? " (off)" : "") + "</td><td>" +
      (editable ? '<button type="button" class="atl-link" data-assistant-control="off" data-assign-del="' + esc(r.t) + '" data-assign-i="' + r.i + '">remove</button>' : "") + "</td></tr>").join("") ||
      '<tr><td colspan="3" class="small">no transformation assigned</td></tr>') + "</tbody></table>" +
    (editable && chains.length ? '<form class="atl-actions atl-form" data-assign-form><label class="atl-tool"><span class="atl-tool-label">assign</span><select name="chain" aria-label="Transform chain">' +
      chains.map((c) => "<option>" + esc(c) + "</option>").join("") + '</select></label><label class="atl-tool"><span class="atl-tool-label">to</span><select name="table" aria-label="Table">' +
      tableNames.map((t) => '<option value="' + esc(t) + '">' + esc(t === "*" ? "every table" : t) + "</option>").join("") + '</select></label><button type="submit" class="button small primary" data-assistant-control="off">assign</button>' +
      '<span class="pb-status small" data-assign-status></span></form>' : "") +
    (editable ? "" : L.editable === false ? '<p class="small">generated port — read-only</p>' : "");
  const form = $("[data-assign-form]", host);
  const status = () => $("[data-assign-status]", host);
  if (form) form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    try {
      await api("POST", "/transform-library/" + enc(String(fd.get("chain"))) + "/assign", { pipeline: p, tables: [String(fd.get("table"))] });
      invalidatePackage(p);
      drawAssignments(n);
    } catch (err) { const st = status(); if (st) { st.textContent = err.message; st.className = "pb-status small is-err"; } }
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
  if (!state.caps.write) { bodyEl.innerHTML = '<p class="empty">Changing the input, output or engine needs the manage-config capability.</p>'; return; }
  const d = await api("GET", "/pipelines/" + enc(n.name));
  const accounts = state.graph.nodes.filter((x) => x.kind === "account").sort((a, b) => a.name.localeCompare(b.name));
  const engines = state.graph.nodes.filter((x) => x.kind === "engine").map((x) => x.name).sort();
  const addrNode = (name) => state.byId.get("address:" + name);
  const cur = (name) => {
    const a = name && addrNode(name);
    if (!a || !a.meta.connection) return null;
    const dsp = String(a.meta.dataspace_path || "").replace(/^\/+/, "");
    return { connection: a.meta.connection, path: dsp.startsWith(a.meta.connection + "/") ? dsp.slice(a.meta.connection.length + 1) : "" };
  };
  const label = (name) => { const a = name && addrNode(name); return a ? (a.meta.connection ? a.meta.connection + ":" : "") + (a.label || a.name) : name || "choose at run time"; };
  const pending = { input_address: d.input_address, output_address: d.output_address, engine: d.engine };
  const triggers = ["manual", "cron", "interval", "watch"];
  bodyEl.innerHTML = '<form class="atl-form atl-io" data-visibility-root>' + lockNote(n) +
    '<div class="atl-io-grid">' +
    section("io-input", "input", '<p class="atl-io-cur mono small">now: <b data-io-cur="input_address">' + esc(label(d.input_address)) + '</b></p><div data-picker="input"></div>', { extra: tip("The exact location the pipeline reads. A warehouse offers only DATABASE/SCHEMA.") }) +
    section("io-engine", "engine & trigger", '<table class="kv-table edit"><tbody>' +
      "<tr><th>engine " + tip("Where the algorithms run; checked against the capabilities every step needs.") + "</th><td>" + selectOf("engine", engines, d.engine) + "</td></tr>" +
      "<tr><th>trigger</th><td>" + selectOf("trigger_type", triggers, d.trigger.type) + "</td></tr>" +
      '<tr data-show-when="trigger_type=cron"><th>cron</th><td><input type="text" name="trigger_cron" class="mono wide" value="' + esc(d.trigger.cron || "") + '"></td></tr>' +
      '<tr data-show-when="trigger_type=interval"><th>every (min)</th><td><input type="number" min="1" name="trigger_interval" class="mono" value="' + esc(d.trigger.interval_minutes || "") + '"></td></tr>' +
      "<tr><th>enabled</th><td>" + selectOf("enabled", ["true", "false"], String(d.enabled)) + "</td></tr>" +
      "</tbody></table>") +
    section("io-output", "output", '<p class="atl-io-cur mono small">now: <b data-io-cur="output_address">' + esc(label(d.output_address)) + '</b></p><div data-picker="output"></div>', { extra: tip("The exact location the pipeline writes. Read-only storage is not offered; a warehouse offers only DATABASE/SCHEMA.") }) +
    '</div><p class="atl-actions"><span class="pb-status small" data-edit-status></span><button type="submit" class="button primary small" data-assistant-control="off">save</button> ' +
    '<a href="/pipelines/' + enc(n.name) + '/edit">full editor</a></p></form>';
  if (window.Ovid2Visibility) window.Ovid2Visibility.attach($("[data-visibility-root]", bodyEl));
  const status = $("[data-edit-status]", bodyEl);
  const say = (t, cls) => { status.textContent = t; status.className = "pb-status small" + (cls ? " " + cls : ""); };
  for (const role of ["input", "output"]) {
    const key = role + "_address";
    new DsPicker($('[data-picker="' + role + '"]', bodyEl), {
      role, accounts, current: cur(d[key]),
      onPick: async (pick) => {
        say("checking " + pick.label + "…");
        try {
          const r = await api("POST", "/addresses:resolve", { connection: pick.connection, path: pick.path });
          const c = await api("POST", "/atlas/rebind:check", { config: n.name, role, target: r.name });
          if (!c.ok) { say(c.reason, "is-err"); return; }
          pending[key] = r.name;
          $('[data-io-cur="' + key + '"]', bodyEl).textContent = pick.label + " (unsaved)";
          say(role + " → " + pick.label + " — save to keep it");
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
      say("saved", "is-ok");
      emit("refresh-graph");
    } catch (err) { say(err.message, "is-err"); }
  });
}

/* --------------------------------------------------------------- lanes */

async function lanesTab(n, extra) {
  if (n.kind !== "package") { bodyEl.innerHTML = '<p class="empty">Lanes are per package table.</p>'; return; }
  const L = await pkgSummary(n.name);
  const tables = L.tables.filter((t) => t.configured).map((t) => t.table);
  const table = extra.table && tables.includes(extra.table) ? extra.table : tables[0];
  if (!table) { bodyEl.innerHTML = '<p class="empty">No configured tables.</p>'; return; }
  current.extra.table = table;
  const health = [];
  if (state.health) for (const cid of configsUsing(n.id)) {
    const cfg = state.byId.get(cid);
    for (const a of [cfg && cfg.meta.input_address, cfg && cfg.meta.output_address]) {
      const h = a && state.health.addresses[a];
      if (h) for (const c of h.tables[table] || []) health.push(c);
    }
  }
  bodyEl.innerHTML = '<div class="atl-lanes-shell"><div class="atl-lanes-bar"><label class="atl-tool"><span class="atl-tool-label">table</span><select data-lanes-table aria-label="Table">' +
    tables.map((t) => '<option' + (t === table ? " selected" : "") + ">" + esc(t) + "</option>").join("") + "</select></label></div>" +
    '<div class="atl-lanes-split"><div class="atl-lanes-host" data-lanes-host></div><div class="atl-editor-host" data-editor-host><p class="empty small">Click a chip to open the spec that defines it.</p></div></div></div>';
  $("[data-lanes-table]", bodyEl).addEventListener("change", (e) => openTab("lanes", { table: e.target.value }));
  await drawLanes($("[data-lanes-host]", bodyEl), n.name, table, {
    health,
    canWrite: state.caps.write,
    onOpenStep: (Lt, s) => openStepDoc($("[data-editor-host]", bodyEl), s, n.name, { canWrite: state.caps.write, editable: Lt.editable }),
  });
}

/* ---------------------------------------------------------------- data */

async function dataTab(n, extra) {
  const base = n.kind === "account" ? "/" + n.name : n.meta.dataspace_path;
  const path = extra.path || base;
  if (!path) { bodyEl.innerHTML = '<p class="empty">This location has no Data Space path.</p>'; return; }
  current.extra.path = path;
  const crumbs = path.split("/").filter(Boolean);
  const crumbHtml = '<nav class="atl-crumbs mono small">' + crumbs.map((c, i) =>
    '<button type="button" class="atl-link" data-assistant-control="data-crumb" data-assistant-label="Go up the data path" data-assistant-item="/' + esc(crumbs.slice(0, i + 1).join("/")) + '" data-ds-path="/' + esc(crumbs.slice(0, i + 1).join("/")) + '">' + esc(c) + "</button>").join(" / ") + "</nav>";
  if (extra.table) {
    bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="atl-loading small">describing ' + esc(extra.table) + "…</p></div>";
    let d, sample;
    try { d = await api("GET", "/dataspace/table?path=" + enc(extra.table)); } catch (err) { bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="flash error">' + esc(err.message) + "</p></div>"; return; }
    const cols = (d.columns || []).map((c) => "<tr><td class=mono>" + esc(c.name) + "</td><td class=mono>" + esc(c.type) + "</td><td>" + (c.nullable === false ? "not null" : "") + "</td></tr>").join("");
    let sampleHtml = '<p><button type="button" class="button small" data-assistant-control="load-sample" data-ds-sample="' + esc(extra.table) + '">load sample rows</button> ' + tip("Up to 50 rows of the table. Row values may be PHI: an agent asking for them needs a human approval; you see them because you hold the view-pipeline-data capability.") + "</p>";
    if (extra.sample) {
      try {
        sample = await api("GET", "/dataspace/table/sample?limit=50&path=" + enc(extra.table));
        sampleHtml = '<div class="atl-sample"><table class="atl-table mono small"><thead><tr>' + sample.columns.map((c) => "<th>" + esc(c) + "</th>").join("") + "</tr></thead><tbody>" +
          sample.rows.map((r) => "<tr>" + r.map((v) => "<td>" + esc(v == null ? "∅" : v) + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>" +
          (sample.message ? '<p class="small">' + esc(sample.message) + "</p>" : "");
      } catch (err) { sampleHtml = '<p class="flash error">' + esc(err.message) + "</p>"; }
    }
    bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<h3 class="atl-h mono">▦ ' + esc(d.name || extra.table) + "</h3>" +
      factsDl([["format", esc(d.format || d.kind || "")], ["rows", d.row_count != null ? Number(d.row_count).toLocaleString() + (d.row_count_exact ? "" : " (est.)") : ""],
        ["size", d.size_bytes != null ? (d.size_bytes / 1048576).toFixed(1) + " MiB" : ""], ["modified", esc((d.modified_at || "").slice(0, 19).replace("T", " "))]]) +
      (d.message ? '<p class="small">' + esc(d.message) + "</p>" : "") +
      '<details open><summary class="small" data-assistant-control="columns">columns (' + (d.columns || []).length + ')</summary><table class="atl-table small"><tbody>' + cols + "</tbody></table></details>" +
      sampleHtml + "</div>";
    return;
  }
  bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="atl-loading small">listing…</p></div>';
  let L;
  try { L = await api("GET", "/dataspace?path=" + enc(path)); } catch (err) { bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml + '<p class="flash error">' + esc(err.message) + "</p></div>"; return; }
  bodyEl.innerHTML = '<div class="atl-pane">' + crumbHtml +
    (L.message ? '<p class="small">' + esc(L.message) + "</p>" : "") +
    '<ul class="atl-rows">' + (L.entries || []).map((e) => {
      const leaf = e.kind === "table" || e.kind === "file";
      return '<li class="atl-row" ' + (leaf ? 'data-ds-table="' + esc(e.path) + '"' : 'data-ds-path="' + esc(e.path) + '"') + '><span class="atl-glyph">' + (leaf ? "▦" : "▸") + "</span>" +
        '<span class="atl-row-name mono">' + esc(e.name) + "</span>" +
        (e.row_count != null ? '<span class="atl-sub small mono">' + Number(e.row_count).toLocaleString() + " rows</span>" : "") +
        (e.size_bytes != null ? '<span class="atl-sub small mono">' + (e.size_bytes / 1048576).toFixed(1) + " MiB</span>" : "") + "</li>";
    }).join("") + ((L.entries || []).length ? "" : '<li class="atl-row small">empty</li>') + "</ul></div>";
}

/* ---------------------------------------------------------------- edit */

function fieldInput(f, value, prefix) {
  const id = prefix + f.name;
  const w = f.multiline ? "multiline" : f.widget && f.widget !== "str" ? f.widget : f.type || "str";
  const v = value == null ? "" : value;
  let input;
  if (w === "choices") {
    input = '<select name="' + esc(id) + '" class="mono">' + (f.required ? "" : '<option value="">(default' + (f.default != null && f.default !== "" ? " — " + esc(f.default) : "") + ")</option>") +
      (f.choices || []).map((c) => '<option value="' + esc(c) + '"' + (String(v) === String(c) ? " selected" : "") + ">" + esc(c) + "</option>").join("") + "</select>";
  } else if (w === "bool") {
    input = '<select name="' + esc(id) + '" class="mono"><option value="">(default' + (f.default != null ? " — " + esc(f.default) : "") + ")</option>" +
      ["true", "false"].map((c) => '<option value="' + c + '"' + (String(v).toLowerCase() === c ? " selected" : "") + ">" + c + "</option>").join("") + "</select>";
  } else if (w === "multiline") {
    input = '<textarea name="' + esc(id) + '" class="mono wide" rows="3">' + esc(v) + "</textarea>";
  } else {
    input = '<input type="' + (prefix === "sec_" ? "password" : w === "int" ? "number" : "text") + '" name="' + esc(id) + '" value="' + esc(v) + '" class="mono wide"' + (f.required ? " required" : "") + ">";
  }
  return "<tr><th><label>" + esc(f.name) + (f.required ? " *" : "") + "</label> " + (f.help ? tip(f.help) : "") + "</th><td>" + input + "</td></tr>";
}

function selectOf(name, options, value, { allowEmpty = "" } = {}) {
  return '<select name="' + esc(name) + '" class="mono">' + (allowEmpty ? '<option value="">' + esc(allowEmpty) + "</option>" : "") +
    options.map((o) => '<option value="' + esc(o) + '"' + (o === value ? " selected" : "") + ">" + esc(o) + "</option>").join("") +
    (value && !options.includes(value) ? '<option value="' + esc(value) + '" selected>' + esc(value) + " (current)</option>" : "") + "</select>";
}

async function editTab(n) {
  if (!state.caps.write) { bodyEl.innerHTML = '<p class="empty">Editing needs the manage-config capability.</p>'; return; }
  const lock = lockNote(n);
  if (n.kind === "package") { openTab("lanes"); return; }
  if (n.kind === "workflow") { bodyEl.innerHTML = '<div class="atl-pane">' + lock + '<p>Workflows are edited on their DAG canvas: ' + link("/workflows/" + enc(n.name), "open " + n.name) + ".</p></div>"; return; }
  if (n.kind === "config") { openTab("io"); return; }
  if (n.kind === "address") {
    if (!n.meta.connection) { bodyEl.innerHTML = '<div class="atl-pane">' + lock + '<p>Legacy address: ' + link("/addresses/" + enc(n.name) + "/edit", "edit on its page") + ".</p></div>"; return; }
    const [d, spec] = await Promise.all([api("GET", "/addresses/" + enc(n.name)), api("GET", "/atlas/forms/location/" + enc(n.meta.type || ""))]);
    const accounts = state.graph.nodes.filter((x) => x.kind === "account").map((x) => x.name);
    bodyEl.innerHTML = '<form class="atl-form" data-edit="address">' + lock + '<table class="kv-table edit"><tbody>' +
      "<tr><th>storage account</th><td>" + selectOf("connection", accounts, d.connection) + "</td></tr>" +
      spec.args.map((f) => fieldInput(f, (d.location || {})[f.name], "loc_")).join("") + "</tbody></table>" +
      '<p class="atl-actions"><span class="pb-status small" data-edit-status></span><button type="submit" class="button primary small" data-assistant-control="off">save</button></p></form>';
    $("form", bodyEl).addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const location = {};
      for (const f of spec.args) { const v = fd.get("loc_" + f.name); if (v != null && String(v) !== "") location[f.name] = (f.type === "bool" || f.widget === "bool") ? String(v) === "true" : String(v); }
      const status = $("[data-edit-status]", bodyEl);
      try {
        await api("PUT", "/addresses/" + enc(n.name), { connection: String(fd.get("connection")), location });
        status.textContent = "saved"; status.className = "pb-status small is-ok";
        emit("refresh-graph");
      } catch (err) { status.textContent = err.message; status.className = "pb-status small is-err"; }
    });
    return;
  }
  if (n.kind === "account" || n.kind === "engine") {
    const isEng = n.kind === "engine";
    if (isEng && !n.meta.configured) { bodyEl.innerHTML = '<div class="atl-pane"><p>Built-in engine type — nothing to edit. ' + link("/engines/new", "create an engine config") + ".</p></div>"; return; }
    const [d, spec] = await Promise.all([api("GET", (isEng ? "/engines/" : "/connections/") + enc(n.name)), api("GET", "/atlas/forms/" + (isEng ? "engine" : "connection") + "/" + enc(n.meta.type))]);
    bodyEl.innerHTML = '<form class="atl-form">' + lock + '<table class="kv-table edit"><tbody>' +
      spec.args.map((f) => fieldInput(f, (d.args || {})[f.name], "arg_")).join("") +
      spec.secrets.map((f) => fieldInput(f, (d.secrets || {})[f.name] ? "***" : "", "sec_")).join("") + "</tbody></table>" +
      '<p class="atl-actions"><span class="pb-status small" data-edit-status></span><button type="submit" class="button primary small" data-assistant-control="off">save</button> ' +
      tip("Secrets are never shown: a stored secret reads ***; leave it to keep the stored value.") + "</p></form>";
    $("form", bodyEl).addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const args = {}, secrets = {};
      for (const f of spec.args) { const v = fd.get("arg_" + f.name); if (v != null && String(v) !== "") args[f.name] = String(v); }
      for (const f of spec.secrets) { const v = fd.get("sec_" + f.name); if (v != null && String(v) !== "") secrets[f.name] = String(v); }
      const status = $("[data-edit-status]", bodyEl);
      try {
        await api("PUT", (isEng ? "/engines/" : "/connections/") + enc(n.name), { type: n.meta.type, args, secrets, secret_ref: d.secret_ref || null });
        status.textContent = "saved"; status.className = "pb-status small is-ok";
        emit("refresh-graph");
      } catch (err) { status.textContent = err.message; status.className = "pb-status small is-err"; }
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
    '<p class="small">context: ' + sel.map((i) => nodeLink(i)).join(" ") + " " + tip("Pin nodes (p) to add them. Agent Ovid reads only their metadata and links (no row values, no secrets) through its navigator tool. Anything it proposes to change appears highlighted on the canvas and in the assistant panel; nothing runs until you click Run there.") + "</p>" +
    '<textarea class="wide mono" rows="3" data-steward-q placeholder="e.g. why does this run take longer than last week? / move this pipeline to DuckDB / what would break if I change this location?"></textarea>' +
    '<p class="atl-actions"><button type="button" class="button primary small" data-assistant-control="off" data-steward-ask>ask Agent Ovid</button></p></div>';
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
  const say = (t, cls) => { status.textContent = t; status.className = "pb-status small" + (cls ? " " + cls : ""); };
  if (sel.value === n.meta.pipeline) { say("unchanged"); return; }
  const c = await api("POST", "/atlas/rebind:check", { config: n.name, role: "package", target: sel.value }).catch((err) => ({ ok: false, reason: err.message }));
  if (!c.ok) { say(c.reason, "is-err"); return; }
  try {
    const d = await api("GET", "/pipelines/" + enc(n.name));
    await api("PUT", "/pipelines/" + enc(n.name), Object.assign(pipelineWrite(d), c.patch));
    say("saved", "is-ok");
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
