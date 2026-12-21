/*
 * Pipeline navigator — card renderer.
 *
 * Every node is a fixed-size card in the run-console style (dark pane,
 * mono text, status dots, orange clocks). Cards never expand in place — the
 * lane height (layout.fitLanes) picks a density and the bottom panel shows
 * the rest. No text is cut: every part is as wide as its text and the board
 * scrolls sideways when a line is wider than the canvas (ovid2.css,
 * ``.atlas-lanes``). A run config is one *pipeline line* (``pipelineHtml``):
 *
 *   [trigger] ── [input] ── ┃● name            00:42 ‖ ■┃ ── [output]
 *                           ┃ KIND package · engine  3/12 tables┃
 *
 * The rectangle in the middle (``bodyHtml``) carries the name, the
 * algorithm (run kind · package) and the engine on the left, and the
 * clock (live run, else the latest run), the transport and the table
 * count on the right. The wires between the parts flow to the right only
 * while both of their ends are active (``beam.js::wireFlows``). Every part
 * carries ``data-part-id`` so clicking it opens that node.
 */

import { KINDS, STAGES, STAGE_SHORT, LAZY_STAGES } from "/static/atlas/kinds.js";
import { state } from "/static/atlas/state.js";
import { esc, fmtDur, fmtWhen, itemElapsed, statusClass } from "/static/atlas/util.js";
import { shapeFor, engineFillVar, locationModel, beamVisibility, beamLabel, STATUS_GLYPH, stageState, triggerModel, wireFlows } from "/static/atlas/beam.js";

function badge(text, cls) {
  return '<span class="atl-badge' + (cls ? " " + cls : "") + '">' + esc(text) + "</span>";
}

/* The most relevant job of a config: live first, else the latest. */
export function jobFor(configId) {
  const jobs = state.liveByConfig.get(configId) || [];
  return jobs.find((j) => j.status === "running") || jobs.find((j) => j.status === "queued") || jobs[0] || null;
}

export function jobStatus(job) {
  if (!job) return "idle";
  if (job.status === "running" && (job.paused || job.pause_requested)) return "paused";
  return job.status;
}

function drift(n) {
  if (!state.overlays.has("drift") || !state.drift) return "";
  if (n.kind === "config") {
    const d = state.drift.configs[n.name];
    if (!d) return "";
    if (d.never_succeeded) return badge("never ok", "is-warn");
    return d.changed.length ? badge("changed ×" + d.changed.length, "is-drift") : "";
  }
  for (const d of Object.values(state.drift.configs)) {
    if ((d.changed || []).some((c) => c.node === n.id)) return badge("changed", "is-drift");
  }
  return "";
}

function healthBadge(n) {
  if (!state.overlays.has("health") || !state.health || n.kind !== "address") return "";
  const h = state.health.addresses[n.name];
  if (!h) return "";
  const n2 = Object.values(h.tables).reduce((a, l) => a + l.length, 0);
  return n2 ? badge("✚ " + n2 + " checks", "is-health") : badge("✚ healthy", "is-ok");
}

function presenceDots(id) {
  if (!state.overlays.has("presence")) return "";
  const here = state.presence.filter((p) => p.node === id);
  if (!here.length) return "";
  return '<span class="atl-presence">' + here.slice(0, 4).map((p) =>
    '<i class="atl-avatar' + (p.mode === "edit" ? " is-edit" : "") + '" title="' + esc(p.display_name + (p.mode === "edit" ? " is editing" : " is viewing")) + '">' +
    esc((p.display_name || "?").slice(0, 1).toUpperCase()) + "</i>").join("") + "</span>";
}

function header(n, extra) {
  const k = KINDS[n.kind];
  return '<div class="atl-card-head">' +
    '<span class="atl-glyph is-' + n.kind + '">' + k.glyph + "</span>" +
    '<span class="atl-name mono" title="' + esc(n.name) + '">' + esc(n.label) + "</span>" +
    (extra || "") + presenceDots(n.id) + "</div>";
}

function liveClock(job) {
  if (!job || !job.started_at) return "";
  const running = job.status === "running" || job.status === "queued";
  return '<span class="atl-clock mono' + (running ? " is-live" : "") + '" data-clock-start="' + esc(job.started_at) +
    '" data-clock-end="' + esc(job.ended_at || "") + '" data-clock-paused="' + (jobStatus(job) === "paused" ? "1" : "") + '"></span>';
}

function transport(n, job) {
  if (!state.caps.run) return "";
  const st = jobStatus(job);
  const live = st === "running" || st === "queued" || st === "paused";
  const pausable = job && job.pausable;
  let html = '<span class="atl-transport">';
  if (!live) html += '<button type="button" class="atl-tbtn" data-assistant-control="off" data-act="run" title="Run now">▶</button>';
  if (live && pausable && st !== "paused") html += '<button type="button" class="atl-tbtn" data-assistant-control="off" data-act="pause" title="Pause after the current table">‖</button>';
  if (st === "paused") html += '<button type="button" class="atl-tbtn is-resume" data-assistant-control="off" data-act="resume" title="Resume">▶</button>';
  if (live) html += '<button type="button" class="atl-tbtn is-stop" data-assistant-control="off" data-act="cancel" title="Cancel the run">■</button>';
  return html + "</span>";
}

/* Stage chain of a config's current table. */
export function chainHtml(job, table) {
  const stages = (job && job.stages) || [];
  const mine = stages.filter((s) => s.item.startsWith(table + "/"));
  const byStage = Object.fromEntries(mine.map((s) => [s.item.slice(table.length + 1), s]));
  return '<ol class="atl-chain" aria-label="Transformation chain of ' + esc(table) + '">' + STAGES.map((st) => {
    const r = byStage[st];
    const status = r ? r.status : "pending";
    const lazy = LAZY_STAGES.has(st);
    const t = r ? itemElapsed(r) : 0;
    return '<li class="atl-step ' + statusClass(status) + (lazy ? " is-lazy" : " is-exec") + '" title="' + esc(st + (lazy ? " (builds the lazy plan)" : " (the engine executes the plan)") + (r ? " · " + fmtDur(t) : "")) + '">' +
      '<span class="atl-step-dot"></span><span class="atl-step-name">' + STAGE_SHORT[st] + "</span>" +
      (r && status === "running" ? '<span class="atl-step-clock mono" data-item-clock=\'' + esc(JSON.stringify(r)) + "'></span>" : "") + "</li>";
  }).join('<li class="atl-step-sep" aria-hidden="true">›</li>') + "</ol>";
}

/* One-line summary shown on a collapsed card. */
function summary(n, job) {
  const m = n.meta;
  switch (n.kind) {
    case "config": {
      const st = jobStatus(job);
      const heatC = state.overlays.has("heat") && state.heat && state.heat.configs[n.name];
      return '<span class="atl-sub small mono">' + esc(m.kind_label) + " · " + esc(m.engine) + "</span>" +
        (st !== "idle" ? '<span class="atl-status ' + statusClass(st) + '">' + esc(st) + "</span>" : "") +
        (heatC ? '<span class="atl-heat mono" title="median of ' + heatC.runs + ' runs, ' + heatC.failed + ' failed">' + fmtDur(heatC.median_ms) + (heatC.failed ? " ✗" + heatC.failed : "") + "</span>" : "");
    }
    case "package": return '<span class="atl-sub small mono">' + esc(m.cdm || "") + (m.editable ? "" : " · ro") + " · " + (m.formatted_tables || 0) + "t</span>";
    case "engine": return '<span class="atl-sub small mono">' + esc(m.type) + "</span>";
    case "account": return '<span class="atl-sub small mono">' + esc(m.type) + (m.read_only ? " · ro" : "") + "</span>";
    case "address": return '<span class="atl-sub small mono">' + esc(m.connection || m.type || "") + (m.missing ? " · missing" : "") + "</span>" + healthBadge(n);
    case "workflow": return '<span class="atl-sub small mono">' + (m.steps || []).length + " steps · " + esc(m.trigger) + "</span>" +
      (m.last_run_status ? '<span class="atl-status ' + statusClass(m.last_run_status) + '">' + esc(m.last_run_status) + "</span>" : "");
    default: return "";
  }
}

/* Live progress line of a config card: running table, n/m, pause note. */
function progressHtml(job) {
  if (!job) return "";
  const st = jobStatus(job);
  if (!["running", "queued", "paused"].includes(st)) return "";
  const items = job.items || [];
  const running = items.find((i) => i.status === "running");
  const done = items.filter((i) => ["completed", "passed", "exception"].includes(i.status)).length;
  const failed = items.filter((i) => ["failed", "error"].includes(i.status)).length;
  const total = (job.tables || []).includes("all") ? items.length || "?" : (job.tables || []).length || items.length;
  return '<div class="atl-progress small mono"><span>' + done + "/" + total + " tables</span>" +
    (failed ? '<span class="is-err">' + failed + " failed</span>" : "") +
    (running ? '<span class="is-run" title="' + esc(running.item) + '">▸ ' + esc(running.item) + "</span>" : "") +
    (st === "paused" ? '<span class="is-paused">paused</span>' : job.pause_requested ? '<span class="is-paused">pausing…</span>' : "") + "</div>";
}

/*
 * A card's inner HTML at a lane density: ``compact`` is one line (name +
 * status / clock), ``normal`` adds the summary line, ``roomy`` adds the
 * live progress and the transformation chain of a running config. Cards
 * never grow: everything else about a node lives in the dock.
 */
export function cardHtml(n, density = "normal") {
  const job = n.kind === "config" ? jobFor(n.id) : null;
  const extra = (n.kind === "config" ? liveClock(job) + transport(n, job) : "") + (density === "compact" ? "" : drift(n));
  let html = header(n, extra);
  if (density !== "compact") html += '<div class="atl-card-sum">' + summary(n, job) + "</div>";
  if (n.kind === "config" && density === "roomy") {
    html += progressHtml(job);
    const running = job && (job.items || []).find((i) => i.status === "running");
    if (running) html += chainHtml(job, running.item);
  }
  return html;
}

/* Status class a card carries (drives the beam animation). */
export function cardStatus(n) {
  if (n.kind === "config") return jobStatus(jobFor(n.id));
  return "";
}

/* ------------------------------------------------- pipeline component */

const LIVE_STATUSES = new Set(["running", "queued", "paused"]);
const STAGE_TITLE = { read: "read", format: "format", deduplicate: "deduplicate", transform: "transform", map: "map", fix: "fix", write: "write (the engine executes the plan)" };

/* 16-unit storage / trigger icons (stroke 1.6), drawn at 12 px in an 18 px tile. */
const ICONS = {
  bucket: '<ellipse cx="8" cy="4" rx="5" ry="2"/><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4"/>',
  folder: '<path d="M2 4.5a1 1 0 0 1 1-1h3l1.5 1.5H13a1 1 0 0 1 1 1V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1z"/>',
  snowflake: '<path d="M8 1.5v13M2.4 4.75l11.2 6.5M2.4 11.25l11.2-6.5"/>',
  table: '<rect x="2" y="2.5" width="12" height="11" rx="1"/><path d="M2 6h12M2 9.5h12M6 6v7.5"/>',
  unknown: '<circle cx="8" cy="8" r="6"/><path d="M6.4 6.3a1.7 1.7 0 1 1 2.3 1.6c-.4.2-.7.6-.7 1v.4M8 11.3h.01"/>',
  hand: '<path d="M5.5 8.5V4a1 1 0 0 1 2 0v3.5M7.5 7V3a1 1 0 0 1 2 0v4M9.5 7V4a1 1 0 0 1 2 0v5a4.5 4.5 0 0 1-4.5 4.5h-.5a3.5 3.5 0 0 1-2.9-1.6L2.3 9.6a1 1 0 0 1 1.6-1.2l1.6 1.6"/>',
  clock: '<circle cx="8" cy="8" r="6"/><path d="M8 4.5V8l2.5 1.5"/>',
  repeat: '<path d="M2.5 7V6a2 2 0 0 1 2-2h8M10.5 2l2 2-2 2M13.5 9v1a2 2 0 0 1-2 2h-8M5.5 14l-2-2 2-2"/>',
  eye: '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>',
};
/* 12-unit transport icons. */
const SVG = {
  play: '<path d="M3 1.5l7 4.5-7 4.5z" fill="currentColor"/>',
  pause: '<rect x="2.5" y="2" width="2.5" height="8" fill="currentColor"/><rect x="7" y="2" width="2.5" height="8" fill="currentColor"/>',
  stop: '<rect x="2.5" y="2.5" width="7" height="7" rx="1" fill="currentColor"/>',
};
const svg12 = (name, cls) => '<svg class="' + (cls || "") + '" viewBox="0 0 12 12" aria-hidden="true" focusable="false">' + SVG[name] + "</svg>";

export function storageIconHtml(name) {
  return '<span class="atl-ico" aria-hidden="true"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" focusable="false">' +
    (ICONS[name] || ICONS.unknown) + "</svg></span>";
}

function pcBadge(text, cls, title) {
  return '<span class="atl-pc-badge ' + cls + '"' + (title ? ' title="' + esc(title) + '"' : "") + ">" + esc(text) + "</span>";
}

function pcBadges(n, density) {
  if (density === "compact") return "";
  let html = "";
  if (state.overlays.has("drift") && state.drift) {
    const d = state.drift.configs[n.name];
    if (d && d.never_succeeded) html += pcBadge("never ok", "is-never");
    else if (d && d.changed && d.changed.length) html += pcBadge("changed ×" + d.changed.length, "is-drift");
  }
  const heatC = state.overlays.has("heat") && state.heat && state.heat.configs[n.name];
  if (heatC) html += pcBadge(fmtDur(heatC.median_ms) + (heatC.failed ? " ✗" + heatC.failed : ""), "is-heat", "median of " + heatC.runs + " runs, " + heatC.failed + " failed");
  return html;
}

/* Pause asked for but the running table has not finished yet. */
function pausing(job, st) {
  return st === "paused" && !!job && !!job.pause_requested && !job.paused;
}

/* Status pill (``--sc``); each status has a glyph, so colour is never the only cue. */
export function statusPill(st, { label } = {}) {
  if (!st || st === "idle") return "";
  const text = label || st;
  const glyph = st === "running" ? '<span class="atl-pdot" aria-hidden="true"></span>' : '<span class="atl-pg" aria-hidden="true">' + esc(STATUS_GLYPH[st] || "•") + "</span>";
  return '<span class="atl-pill st-' + esc(st) + '" title="' + esc(text) + '">' + glyph + '<span class="atl-pl">' + esc(text) + "</span></span>";
}

/* Run statuses → the card's status class (``st-<x>``). */
const NORM_STATUS = { completed: "done", succeeded: "done", done: "done", failed: "failed", error: "failed", cancelled: "cancelled", queued: "queued", running: "running", paused: "paused" };
export const normStatus = (s) => NORM_STATUS[s] || "idle";

/* The newest finished-or-live run of a config (``/atlas/live`` → ``latest``). */
export function latestFor(n) {
  return (state.live.latest || {})[n.name] || null;
}

/*
 * What a config card shows: ``job`` = its live job (running / queued /
 * paused) or null; ``last`` = the run whose time and tables it shows
 * when nothing is live (the latest run); ``st`` = the card status.
 */
export function runView(n) {
  const job = jobFor(n.id);
  const st = jobStatus(job);
  if (job && LIVE_STATUSES.has(st)) return { job, st, last: null };
  const last = job && job.ended_at ? job : latestFor(n);
  return { job: null, st: last ? normStatus(last.status) : "idle", last };
}

/*
 * A workflow step's run view while its workflow run is live. ``wfStatus``
 * is the step's status in that run (``beam.stepStatus``), or null when the
 * workflow is not running. A step that has not started yet (``waiting``) or
 * was skipped shows no job at all, so the config's previous run does not
 * colour it; an active step shows its config's live job (``queued`` until
 * that job appears); a finished step shows its latest run.
 */
export function stepRunView(n, wfStatus) {
  if (!wfStatus) return runView(n);
  if (wfStatus === "waiting" || wfStatus === "skipped") return { job: null, st: wfStatus, last: null };
  const v = runView(n);
  if ((wfStatus === "running" || wfStatus === "queued") && !v.job) return { job: null, st: "queued", last: null };
  return v;
}

/*
 * The card clock: ticks while a job is live (frozen while paused), else
 * shows how long the latest run took; ``--:--`` before the first run.
 */
function clockHtml(v) {
  if (v.job) {
    const job = v.job, st = v.st;
    const start = st === "queued" ? job.submitted_at : job.started_at;
    if (!start) return '<span class="atl-pc-clock is-live" title="waiting to start">--:--</span>';
    const held = st === "paused" && !pausing(job, st);
    return '<span class="atl-pc-clock ' + (held ? "is-live is-held" : "is-live") + '" title="' + esc(st === "queued" ? "queued for" : "running for") + '" data-clock-short="1" data-clock-start="' + esc(start) +
      '" data-clock-end="" data-clock-paused="' + (held ? "1" : "") + '"></span>';
  }
  const r = v.last;
  if (r && r.started_at) {
    return '<span class="atl-pc-clock is-final" title="' + esc("latest run · " + r.status + " · " + (r.submitted_at || "").slice(0, 16).replace("T", " ")) + '" data-clock-short="1" data-clock-start="' + esc(r.started_at) +
      '" data-clock-end="' + esc(r.ended_at || r.started_at) + '"></span>';
  }
  return '<span class="atl-pc-clock is-none" title="no run yet">--:--</span>';
}

export function tbtn(act, icon, label, cls) {
  return '<button type="button" class="atl-c-btn' + (cls ? " " + cls : "") + '" data-assistant-control="off" data-act="' + esc(act) + '" aria-label="' + esc(label) + '" title="' + esc(label) + '">' + svg12(icon) + "</button>";
}

function pcTransport(n, job, st) {
  if (!state.caps.run) return "";
  let html = "";
  if (st === "running") {
    if (job && job.pausable && !job.pause_requested) html += tbtn("pause", "pause", "Pause " + n.name + " after the current table");
    html += tbtn("cancel", "stop", "Stop the run of " + n.name, "is-stop");
  } else if (st === "paused") {
    html += tbtn("resume", "play", "Resume " + n.name, "is-go") + tbtn("cancel", "stop", "Stop the run of " + n.name, "is-stop");
  } else if (st === "queued") {
    html += tbtn("cancel", "stop", "Cancel the queued run of " + n.name, "is-stop");
  } else {
    html += tbtn("run", "play", "Run " + n.name + " now", "is-go");
  }
  return '<span class="atl-c-transport">' + html + "</span>";
}

function pcPresence(id) {
  if (!state.overlays.has("presence")) return "";
  const here = state.presence.filter((p) => p.node === id);
  if (!here.length) return "";
  return '<span class="atl-c-pres">' + here.slice(0, 4).map((p) =>
    '<i class="atl-c-av' + (p.mode === "edit" ? " is-edit" : "") + '" title="' + esc(p.display_name + (p.mode === "edit" ? " is editing" : " is viewing")) + '">' +
    esc(initials(p.display_name)) + "</i>").join("") + "</span>";
}

function initials(name) {
  const base = String(name || "?").split("@")[0];
  const parts = base.split(/[\s._-]+/).filter(Boolean);
  return ((parts[0] || "?")[0] + (parts[1] ? parts[1][0] : "")).toUpperCase();
}

function locHealth(loc) {
  if (!loc.id || !state.overlays.has("health") || !state.health) return "";
  const a = state.byId.get(loc.id);
  const h = a && state.health.addresses[a.name];
  if (!h) return "";
  const k = Object.values(h.tables).reduce((s, l) => s + l.length, 0);
  return k ? '<span class="atl-hb is-bad">✚ ' + k + " checks</span>" : '<span class="atl-hb">✚ healthy</span>';
}

/* The small IN / OUT kicker that, with the chip's colour, tells the two sides apart. */
const LOC_KICKER = { input: "in", output: "out" };

/*
 * A saved location's text. With the account shown it is two lines — the
 * icon, kicker and ``account:`` on top, the path below — so a long
 * ``account: folder/path`` never runs as one wide line. Returns
 * ``{html, twoLine}``.
 */
export function locTextHtml(loc, { icon = "", kicker = "", short = false } = {}) {
  const kick = kicker ? '<span class="kk" aria-hidden="true">' + esc(kicker) + "</span>" : "";
  if (loc.state === "ok" && loc.account && !short) {
    return { twoLine: true, html: '<span class="l1">' + icon + kick + '<span class="k">' + esc(loc.account) + ':</span></span><span class="p">' + esc(loc.path) + "</span>" };
  }
  const p = loc.state === "ok" && loc.account ? loc.path : loc.text;
  return { twoLine: false, html: icon + kick + '<span class="p">' + esc(p) + "</span>" };
}

/*
 * A location button (one end of a line). ``opts.short`` hides the account
 * prefix (workflow chains; it stays in the tooltip). ``role`` marks a
 * drop end and picks the chip's colour (input teal, output amber).
 */
export function locButton(role, loc, opts = {}) {
  const drag = loc.id && loc.state !== "perrun" && state.caps.write ? ' draggable="true" data-drag-id="' + esc(loc.id) + '"' : "";
  const t = locTextHtml(loc, { icon: loc.icon ? storageIconHtml(loc.icon) : "", kicker: LOC_KICKER[role] || "", short: opts.short });
  const title = loc.state === "ok" ? role + " · " + loc.text + (loc.title.includes("(") ? " " + loc.title.slice(loc.title.indexOf("(")) : "") : loc.title;
  const inner = t.html + locHealth(loc);
  const cls = "atl-loc is-" + role + " is-" + loc.state + (t.twoLine ? " is-2l" : "") + (opts.cls ? " " + opts.cls : "");
  const attrs = ' data-role="' + esc(role) + '"' + (opts.step ? ' data-step="' + esc(opts.step) + '" data-config="' + esc(opts.config || "") + '"' : "");
  if (!loc.id) return '<span class="' + cls + '"' + attrs + ' title="' + esc(title) + '">' + inner + "</span>";
  return '<button type="button" class="' + cls + '" data-assistant-control="select-part" data-assistant-label="Select a part" data-assistant-item="' + esc(loc.id) + '" data-part-id="' + esc(loc.id) + '"' + attrs + drag + ' title="' + esc(title) + '">' + inner + "</button>";
}

/* The nodes / labels a pipeline line draws (shared by cards and workflow chains). */
export function beamModel(n, beam) {
  const m = n.meta || {};
  const pkgId = (beam.package || []).find((x) => state.byId.has(x)) || null;
  const engId = (beam.engine || []).find((x) => state.byId.has(x)) || null;
  const e = engId ? state.byId.get(engId) : null;
  const engType = (e && e.meta.type) || m.engine_type || m.engine || "";
  const engName = (e && e.name) || m.engine || engType;
  const pkg = m.package_required === false ? "" : (m.pipeline || "");
  return {
    kindLabel: m.kind_label || m.kind || "", shape: shapeFor(m.kind), fill: engineFillVar(engType),
    pkg, pkgId, engId, engName, engType,
    input: locationModel(beam.input, state.byId, "input"),
    output: locationModel(beam.output, state.byId, "output"),
  };
}

/* A wire end for a location: a saved address, or the config itself when chosen per run. */
export function locEnd(loc, config) {
  return loc.state === "ok" && loc.id ? { kind: "address", name: loc.id.slice("address:".length) } : { kind: "perrun", config };
}

/* A connecting wire; it flows to the right only while both ends are active. */
export function wireHtml(a, b, cls) {
  const flows = wireFlows(a, b, state.active || { configs: new Set(), addresses: new Set() });
  return '<span class="atl-wire' + (cls ? " " + cls : "") + (flows ? " is-flow" : "") + '" aria-hidden="true"></span>';
}

/*
 * The trigger chip at the left end of a line, on two lines: the "start"
 * kicker and the next fire time, then the icon and the trigger text.
 * ``ownerId`` is the node it opens.
 */
export function triggerHtml(meta, ownerId) {
  const t = triggerModel(meta, fmtWhen);
  return '<button type="button" class="atl-trig t-' + esc(t.type) + (t.off ? " is-off" : "") + '" data-assistant-control="show-trigger" data-assistant-item="' + esc(ownerId) + '" data-trigger-of="' + esc(ownerId) + '" title="' + esc(t.title) + '" aria-label="' + esc(t.title) + '">' +
    '<span class="tr1"><span class="tk" aria-hidden="true">start</span>' + (t.next ? '<span class="tn">next ' + esc(t.next) + "</span>" : "") + "</span>" +
    '<span class="tr2"><span class="atl-ico is-trig" aria-hidden="true"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" focusable="false">' + ICONS[t.icon] + "</svg></span>" +
    '<span class="tt">' + esc(t.text) + "</span></span></button>";
}

function jobCounts(job) {
  const items = job.items || [];
  const done = items.filter((i) => ["completed", "passed", "exception", "done"].includes(i.status)).length;
  const failed = items.filter((i) => ["failed", "error"].includes(i.status)).length;
  const listed = (job.tables || []).filter((t) => t !== "all").length;
  const total = Math.max(listed || items.length, items.length, done + failed);
  return { done, failed, total, running: items.find((i) => i.status === "running") || null };
}

/* The table count (its own line on the right of the rectangle). */
function tablesHtml(n, v, short) {
  let c = null, cls = "", what = "";
  if (v.job) { c = jobCounts(v.job); cls = " is-live"; what = "this run"; }
  else if (v.last && v.last.counts && v.last.counts.total) { c = v.last.counts; what = "latest run"; }
  if (!c) {
    const t = (n.meta && n.meta.tables) || [];
    const text = t.includes("all") ? "all tables" : t.length ? t.length + " table" + (t.length === 1 ? "" : "s") : "";
    return text ? '<span class="atl-tables" title="tables this pipeline runs">' + esc(text) + "</span>" : "";
  }
  const title = what + ": " + c.done + " of " + (c.total || "?") + " tables done" + (c.failed ? ", " + c.failed + " failed" : "");
  return '<span class="atl-tables' + cls + '" title="' + esc(title) + '"><b>' + c.done + "</b>/" + (c.total || "?") + (short ? "" : " tables") +
    (c.failed ? ' <span class="atl-c-failn">✗' + c.failed + "</span>" : "") + "</span>";
}

/* Stage chain R › F › D › T › M › X › W of ``table``; lazy steps never show a time. */
export function stageChainHtml(job, table) {
  const stages = (job && job.stages) || [];
  const by = {};
  for (const s of stages) if (s.item.startsWith(table + "/")) by[s.item.slice(table.length + 1)] = s;
  const paused = jobStatus(job) === "paused";
  return '<span class="atl-c-chain" role="list" aria-label="Stage chain of ' + esc(table) + '">' + STAGES.map((st, i) => {
    const r = by[st];
    const s = stageState(r && r.status, paused);
    const lazy = LAZY_STAGES.has(st);
    const clock = !lazy && r && s !== "pending" && s !== "done" ? '<span class="atl-c-st-t" data-item-clock=\'' + esc(JSON.stringify(r)) + "'></span>" : "";
    return (i ? '<span class="atl-c-sep" aria-hidden="true">›</span>' : "") +
      '<span role="listitem" class="atl-c-step s-' + s + (lazy ? " lazy" : "") + '" title="' + esc(STAGE_TITLE[st] + (lazy ? " — builds the lazy plan" : "") + " · " + (s === "run" ? "running" : s)) + '">' +
      '<span class="atl-c-sdot"></span>' + STAGE_SHORT[st] + clock + "</span>";
  }).join("") + "</span>";
}

/* Roomy density: the running table and its stage chain, under the rectangle's two rows. */
function liveRow(job, st) {
  if (!job) return "";
  const c = jobCounts(job);
  const table = c.running ? c.running.item : "";
  const note = pausing(job, st) ? "pausing…" : st === "paused" ? "paused after table" : "";
  if (!table && !note) return "";
  return '<div class="atl-b-live">' +
    (table ? '<span class="atl-c-cur" title="' + esc(table) + '"><span class="k">▸</span> ' + esc(table) + "</span>" : "") +
    (note ? '<span class="atl-c-state-note">' + esc(note) + "</span>" : "") +
    (table ? stageChainHtml(job, table) : "") + "</div>";
}

function progressTrack(v) {
  if (!v.job || !["running", "paused"].includes(v.st)) return "";
  const c = jobCounts(v.job);
  const pct = c.total ? Math.round((c.done / c.total) * 100) : 0;
  return '<span class="atl-c-track" aria-hidden="true"></span><span class="atl-c-prog" aria-hidden="true" style="width:' + pct + '%"></span>';
}

/* The status a pipeline card carries (``st-<status>``): live, else its latest run. */
export function pipeStatus(n) {
  return runView(n).st;
}

/* The status dot that marks a pipeline (it replaced the ▶ glyph). */
function dotHtml(st) {
  return '<span class="atl-dot st-' + esc(st) + '" role="img" aria-label="' + esc(st === "idle" ? "never run" : st) + '"></span>';
}

/*
 * The algorithm and engine, inside the rectangle: the run-kind chip
 * (shape = run kind, fill = engine type), the package and the engine;
 * each opens its node. Layer toggles hide their part (UI rule U1).
 */
function algoHtml(b, vis) {
  const parts = [];
  if (vis.shape && b.kindLabel) {
    parts.push('<span class="atl-sw sw-' + b.shape + '" style="--eng:' + (vis.fill ? b.fill : "var(--atl-surface-3)") + '"><span class="atl-shp shp-' + b.shape + ' is-chip' + (vis.fill ? "" : " no-fill") + '">' + esc(b.kindLabel) + "</span></span>");
  }
  if (vis.shape && b.pkg) {
    parts.push(b.pkgId
      ? '<button type="button" class="atl-bpart is-pkg" data-assistant-control="select-part" data-assistant-item="' + esc(b.pkgId) + '" data-part-id="' + esc(b.pkgId) + '" title="' + esc("algorithm · package " + b.pkg) + '">' + esc(b.pkg) + "</button>"
      : '<span class="atl-bpart is-pkg" title="' + esc("package " + b.pkg) + '">' + esc(b.pkg) + "</span>");
  }
  if (vis.fill && b.engName) {
    const drag = b.engId && state.caps.write ? ' draggable="true" data-drag-id="' + esc(b.engId) + '"' : "";
    const title = "engine " + b.engName + (b.engType && b.engType !== b.engName ? " (" + b.engType + ")" : "") + (b.engId && state.caps.write ? " — drag onto another pipeline to re-bind its engine" : "");
    parts.push((parts.length ? '<span class="atl-bsep" aria-hidden="true">·</span>' : "") +
      (b.engId ? '<button type="button" class="atl-bpart is-eng" style="--eng:' + b.fill + '" data-assistant-control="select-part" data-assistant-item="' + esc(b.engId) + '" data-part-id="' + esc(b.engId) + '" data-engine-id="' + esc(b.engId) + '"' + drag + ' title="' + esc(title) + '">' + esc(b.engName) + "</button>"
        : '<span class="atl-bpart is-eng" style="--eng:' + b.fill + '" title="' + esc(title) + '">' + esc(b.engName) + "</span>"));
  }
  return parts.join("");
}

/*
 * The pipeline rectangle: name + algorithm + engine (left), clock +
 * transport over the table count (right). ``opts.label`` replaces the name
 * (a workflow step), ``opts.badges`` adds header badges, ``opts.step``
 * marks a workflow step and ``opts.wfStatus`` is its status in the live
 * workflow run (see ``stepRunView``).
 */
export function bodyHtml(n, beam, density = "normal", opts = {}) {
  const v = stepRunView(n, opts.wfStatus);
  const b = beamModel(n, beam);
  const vis = beamVisibility(state.layers);
  const name = opts.label || n.label;
  const title = n.name + (opts.label ? " · step " + opts.label : "") + (n.meta.description ? " — " + n.meta.description : "");
  const nameEl = '<span class="atl-c-name" title="' + esc(title) + '">' + esc(name) + "</span>";
  const algo = algoHtml(b, vis);
  const pill = v.job ? statusPill(v.st, { label: pausing(v.job, v.st) ? "pausing…" : "" }) : "";
  const right1 = clockHtml(v) + pcTransport(n, v.job, v.job ? v.st : "idle") + pcPresence(n.id);
  let html;
  if (density === "compact") {
    html = '<div class="atl-b-l"><div class="atl-b-row">' + dotHtml(v.st) + nameEl + (algo ? '<span class="atl-b-algo">' + algo + "</span>" : "") + "</div></div>" +
      '<div class="atl-b-r"><div class="atl-b-row">' + tablesHtml(n, v, true) + right1 + "</div></div>";
  } else {
    html = '<div class="atl-b-l"><div class="atl-b-row">' + dotHtml(v.st) + nameEl + (opts.badges || "") + pcBadges(n, density) + pill + "</div>" +
      (algo ? '<div class="atl-b-row atl-b-algo">' + algo + "</div>" : "") + "</div>" +
      '<div class="atl-b-r"><div class="atl-b-row">' + right1 + '</div><div class="atl-b-row atl-b-count">' + tablesHtml(n, v, false) + "</div></div>";
    if (density === "roomy") html += liveRow(v.job, v.st);
  }
  return '<div class="atl-body st-' + esc(v.st) + '" data-act-id="' + esc(n.id) + '"' + (opts.step ? ' data-step="' + esc(opts.step) + '"' : "") + ">" + html + progressTrack(v) + "</div>";
}

/*
 * One pipeline line's inner HTML: ``[trigger] ── [input] ── body ──
 * [output]``. ``opts.noTrigger`` drops the trigger (a workflow step: the
 * workflow owns the trigger), ``opts.collapsed`` draws only the compact
 * rectangle.
 */
export function pipelineHtml(n, beam, density = "normal", opts = {}) {
  if (opts.collapsed) return '<div class="atl-line d-compact is-collapsed">' + bodyHtml(n, beam, "compact", opts) + "</div>";
  const vis = beamVisibility(state.layers);
  const b = beamModel(n, beam);
  const me = { kind: "config", name: n.name };
  const inEnd = locEnd(b.input, n.name), outEnd = locEnd(b.output, n.name);
  let html = "";
  if (!opts.noTrigger) html += triggerHtml(n.meta, n.id) + wireHtml({ kind: "trigger", config: n.name }, vis.storage ? inEnd : me, "is-trig");
  if (vis.storage) html += locButton("input", b.input) + wireHtml(inEnd, me);
  html += bodyHtml(n, beam, density, opts);
  if (vis.storage) html += wireHtml(me, outEnd, "to") + locButton("output", b.output);
  const aria = beamLabel({ kindLabel: vis.shape ? b.kindLabel : "", pkg: vis.shape ? b.pkg : "", engine: vis.fill ? b.engName : "", input: b.input, output: b.output });
  return '<div class="atl-line d-' + density + '" role="group" aria-label="' + esc(aria) + '">' + html + "</div>";
}
