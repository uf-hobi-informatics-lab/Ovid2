/*
 * Pipeline navigator — the past runs of a line, listed under it.
 *
 * A workflow's rows come from ``GET /api/v1/workflow-runs``: date · status ·
 * length · one cell per step. The steps are the ones *that run* had, so an
 * old run reads right after the workflow was edited. A pipeline's rows come
 * from ``GET /api/v1/atlas/runs/{config}``: date · status · length · tables.
 *
 * This module reads and draws; atlas.js owns which lines are open, when to
 * read again (``pastSignature``) and what a click does. It keeps no state.
 */

import { api, enc, esc, fmtDur, fmtWhen, parseTs, statusWord } from "/static/atlas/util.js";
import { stepStatus } from "/static/atlas/beam.js";

export const PAST_STEP = 5; // rows at first, and per "Show older"
/* The most rows each API returns in one read. */
const MOST = { workflow: 500, pipeline: 200 };

const LIVE_JOB = new Set(["running", "queued"]);
const LIVE_WORKFLOW = new Set(["running", "stopping", "rolling_back", "finishing"]);
const LIVE_STEP = new Set(["running", "queued", "paused"]);

/* A run's id in every list: the instance once it started, else the job. */
export const runKey = (r) => r.instance_id || r.job_id;

/* Saved runs with the live jobs (fresher) folded in, newest first. */
export function mergeRuns(saved, live) {
  const by = new Map((saved || []).map((r) => [r.job_id || runKey(r), r]));
  for (const j of live || []) {
    const k = j.job_id || runKey(j);
    by.set(k, Object.assign({}, by.get(k) || {}, j));
  }
  return [...by.values()].sort((a, b) => String(b.submitted_at).localeCompare(String(a.submitted_at)));
}

/* Read the newest ``limit`` runs: ``{runs, more}``. */
export async function loadPast(kind, name, limit) {
  const most = MOST[kind];
  const ask = Math.min(most, limit + 1); // one extra tells whether there are older ones
  const d = await api("GET", kind === "workflow"
    ? "/workflow-runs?workflow=" + enc(name) + "&limit=" + ask
    : "/atlas/runs/" + enc(name) + "?limit=" + ask);
  const runs = d.runs || [];
  return { runs: runs.slice(0, limit), more: runs.length > limit && limit < most };
}

/*
 * Changes whenever a run of the line starts, moves on or ends, so an open
 * line is read again then and not on every poll.
 */
export function pastSignature(kind, node, configs, live) {
  const latest = live.latest || {};
  const jobs = configs.map((c) => (latest[c] ? latest[c].job_id + ":" + latest[c].status : ""));
  if (kind !== "workflow") return jobs.join("|");
  const m = node.meta || {};
  const now = (live.workflow_runs || []).filter((r) => r.workflow === node.name)
    .map((r) => r.run_id + ":" + r.status + ":" + (r.steps || []).map((s) => s.status).join(","));
  return [m.last_run_id || "", m.last_run_status || "", ...now, ...jobs].join("|");
}

/* How long it took; a clock that ticks (atlas.js) while it is live. */
function lengthHtml(start, end, live) {
  if (!start) return "";
  if (live) return '<span class="mono" data-clock-short="1" data-clock-start="' + esc(start) + '"></span>';
  const a = parseTs(start), b = parseTs(end);
  return a != null && b != null ? esc(fmtDur(b - a)) : "";
}

const dot = (st) => '<span class="atl-dot st-' + esc(st) + '" aria-hidden="true"></span>';

function rowHtml({ href, when, dotStatus, word, error, length, cells }) {
  const date = esc(fmtWhen(when));
  return "<tr><td>" + (href ? '<a href="' + esc(href) + '" title="Open this run">' + date + "</a>" : date) + "</td>" +
    '<td><span class="atl-past-state"' + (error ? ' title="' + esc(error) + '"' : "") + ">" + dot(dotStatus) + esc(word) + "</span></td>" +
    "<td>" + length + "</td>" + cells + "</tr>";
}

/* One step of a past workflow run; a step that ran opens its own run. */
function stepCell(run, s, runLive) {
  const st = stepStatus(s.step_id, { steps: [{ id: s.step_id, status: s.status }] }, null);
  const never = !s.job_id && !s.started_at && !runLive;
  const word = never && st !== "skipped" ? "Not run" : statusWord(s.status);
  const live = runLive && LIVE_STEP.has(st);
  const length = never ? "" : lengthHtml(s.started_at, s.ended_at, live);
  const inner = dot(never ? "idle" : st) + "<span>" + esc(s.step_id) + "</span><span>" + esc(word) + "</span>" + length;
  const why = s.error || s.reason || "";
  const cls = "atl-past-step st-" + esc(never ? "idle" : st) + (never || st === "waiting" ? " is-off" : "");
  const title = why ? ' title="' + esc(why) + '"' : "";
  if (!s.job_id) return '<td><span class="' + cls + '"' + title + ">" + inner + "</span></td>";
  return '<td><button type="button" class="' + cls + '" data-assistant-control="past-step" data-assistant-label="Open a step of a past run" data-assistant-item="' + esc(s.step_id) + '" data-past-step="' + esc(s.pipeline) + '" data-run="' + esc(runKey(s)) + '" data-instance="' + esc(s.instance_id || "") + '"' + title + ">" + inner + "</button></td>";
}

const WORKFLOW_DOT = { succeeded: "done", rolled_back: "failed", rollback_failed: "failed", cancelled: "cancelled" };

export function workflowRow(name, run) {
  const live = LIVE_WORKFLOW.has(run.status);
  return rowHtml({
    href: "/workflows/" + enc(name) + "/runs/" + enc(run.run_id),
    when: run.started_at || run.created_at,
    dotStatus: live ? "running" : WORKFLOW_DOT[run.status] || "idle",
    word: statusWord(run.status),
    error: run.error,
    length: lengthHtml(run.started_at, run.ended_at, live),
    cells: (run.steps || []).map((s) => stepCell(run, s, live)).join(""),
  });
}

export function pipelineRow(run) {
  const live = LIVE_JOB.has(run.status);
  const paused = run.status === "running" && (run.paused || run.pause_requested);
  const st = paused ? "paused" : ["completed", "succeeded"].includes(run.status) ? "done" : run.status === "error" ? "failed" : run.status;
  const c = run.counts;
  return rowHtml({
    href: run.instance_id ? "/runs/" + enc(run.instance_id) : "",
    when: run.started_at || run.submitted_at,
    dotStatus: st,
    word: statusWord(paused ? "paused" : run.status),
    error: run.error,
    length: lengthHtml(run.started_at, run.ended_at, live),
    cells: "<td>" + (c && c.total ? esc(c.done + " of " + c.total + " tables") + (c.failed ? ", " + esc(c.failed) + " failed" : "") : "") + "</td>",
  });
}

/* What stands under an open line. ``past`` is atlas.js's entry for it (or nothing yet). */
export function pastHtml(kind, name, past, liveJobs) {
  const p = past || {};
  const note = (text) => '<p class="atl-past-note">' + esc(text) + "</p>";
  if (!p.runs) return p.error ? note("The past runs could not be read: " + p.error) : note("Reading the past runs…");
  const runs = kind === "workflow" ? p.runs : mergeRuns(p.runs, (liveJobs || []).filter((j) => LIVE_JOB.has(j.status)));
  if (!runs.length) return note("Not run yet.");
  return "<table><tbody>" + runs.map((r) => (kind === "workflow" ? workflowRow(name, r) : pipelineRow(r))).join("") + "</tbody></table>" +
    (p.error ? note("Not up to date: " + p.error) : "") +
    (p.more ? '<button type="button" class="atl-past-more" data-assistant-control="older-runs" data-assistant-label="Show older runs of a line" data-assistant-item="' + esc(name) + '" data-past-more="1">Show older</button>' : "");
}
