/*
 * Pipeline navigator — the pipeline card's *box-plot beam* model (pure, no DOM).
 *
 * A run config reads as one box-and-whisker plot:
 *
 *   [▤ input] ├┄┄┄⟨ KIND  package · engine ⟩┄┄┄┤ [▤ output]
 *
 *   storage   = whiskers, caps and the two location labels;
 *   algorithm = the box *shape*, chosen by run kind;
 *   compute   = the box *fill*, chosen by engine type.
 *
 * Everything here is a catalogue lookup or a pure function so
 * tests/unit/web/test_atlas.py runs it under node / bun, and the U1 rule
 * (no kind-name literal comparisons) holds: a run kind's look is a key in
 * ``RUN_KIND_SHAPE``, never an ``if``. A new run kind needs an entry here
 * (pinned by tests/contract/test_atlas_card_catalogue.py).
 */

/* Run kind (``meta.kind``) → box shape class suffix (``shp-<shape>``). */
export const RUN_KIND_SHAPE = {
  etl: "hex",
  cdm: "hex", // deprecated alias of etl (run_kinds.KIND_ALIASES)
  analysis: "stadium",
  dq_checks: "report",
  health: "octagon",
  copy: "double",
  move: "arrow",
  export: "chevron",
};

/* Engine type (``meta.engine_type``) → fill custom property. */
export const ENGINE_FILL = {
  duckdb: "--atl-e-duckdb",
  pyspark: "--atl-e-pyspark",
  snowpark: "--atl-e-snowpark",
  databricks_spark: "--atl-e-databricks",
};

/* Storage (driver) type → location icon. */
export const STORAGE_ICON = {
  s3: "bucket",
  azure_blob: "bucket",
  gcs: "bucket",
  disc: "folder",
  snowflake: "snowflake",
  postgres: "table",
  mssql: "table",
  access: "table",
  databricks: "table",
};

const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);

/* The box shape of a run kind; an unregistered kind is a plain box. */
export function shapeFor(kind) {
  const k = String(kind || "").toLowerCase();
  return has(RUN_KIND_SHAPE, k) ? RUN_KIND_SHAPE[k] : "box";
}

/* ``var(--atl-e-…)`` for an engine type; unknown / missing → grey. */
export function engineFillVar(type) {
  const t = String(type || "").toLowerCase();
  return "var(" + (has(ENGINE_FILL, t) ? ENGINE_FILL[t] : "--atl-e-none") + ")";
}

export function storageIcon(type) {
  const t = String(type || "").toLowerCase();
  return has(STORAGE_ICON, t) ? STORAGE_ICON[t] : "unknown";
}

/*
 * One end of the beam. ``ids`` are the beam's address node ids for the
 * role, ``byId`` the graph's node map. Returns
 * ``{state: "ok"|"perrun"|"missing", id, account, path, icon, text, title}``.
 */
export function locationModel(ids, byId, role = "input") {
  const list = (ids || []).filter(Boolean);
  if (!list.length) {
    return { state: "perrun", id: null, account: "", path: "at run time", icon: null, text: "at run time", title: role + ": choose at run time" };
  }
  const id = list.find((x) => byId.has(x)) || list[0];
  const n = byId.get(id);
  const name = n ? n.name : id.split(":").slice(1).join(":");
  if (!n || (n.meta && n.meta.missing)) {
    return { state: "missing", id: n ? id : null, account: "", path: name, icon: "unknown", text: name, title: role + " · " + name + " — missing" };
  }
  const m = n.meta || {};
  const account = m.connection || "";
  const path = n.label || n.name;
  return {
    state: "ok", id, account, path, icon: storageIcon(m.type),
    text: (account ? account + ":" : "") + path,
    title: role + " · " + n.name + (account ? " on " + account : "") + (m.type ? " (" + m.type + ")" : ""),
  };
}

/*
 * What the beam draws for the shown layers (UI rule U1: hidden, never
 * greyed). ``storage`` → caps, whiskers, locations; ``box`` → the box is
 * drawn; ``shape`` → the box carries the run-kind shape and label;
 * ``fill`` → the engine colour (and engine text). With algorithms off but
 * compute on the box stays as a plain engine pill so isolating compute
 * still shows something; with both off the whiskers join into one line.
 */
export function beamVisibility(layers) {
  const alg = layers.has("algorithm"), cmp = layers.has("compute"), sto = layers.has("storage");
  return { storage: sto, box: alg || cmp, shape: alg, fill: cmp };
}

/* Accessible name of a beam. */
export function beamLabel({ kindLabel, pkg, engine, input, output }) {
  return [kindLabel, pkg].filter(Boolean).join(" ") + (engine ? " on " + engine : "") +
    ", from " + input.text + " to " + output.text;
}

/*
 * A workflow lane as a *linear chain* of steps, or ``null`` when it
 * branches (fan-out / fan-in, a non-success ``on`` branch, a ``join: any``
 * step) — those keep the DAG layout. Returns ``{order, joints}``:
 * ``order`` the step ids in run order, ``joints[i]`` what sits between
 * ``order[i]`` and ``order[i+1]``:
 *
 *   {kind: "fused", address}  step i's output is step i+1's input: one
 *                              joint cap, the location printed once;
 *   {kind: "gap", label}       no shared data (``after`` link, or the
 *                              locations differ): each beam keeps its
 *                              own cap, a dotted gap between them.
 */
export function chainSegments(lane) {
  const steps = (lane && lane.steps) || [];
  if (!steps.length) return null;
  const ids = steps.map((s) => s.id);
  if (new Set(ids).size !== ids.length) return null;
  const edges = lane.edges || [];
  let order, types;
  if (!edges.length) {
    order = ids;
    types = ids.slice(1).map(() => "after");
  } else {
    if (edges.length !== ids.length - 1) return null;
    const out = new Map(), inn = new Map();
    for (const e of edges) {
      if ((e.on || "success") !== "success") return null;
      if (out.has(e.from) || inn.has(e.to)) return null;
      out.set(e.from, e);
      inn.set(e.to, e);
    }
    const starts = ids.filter((id) => !inn.has(id));
    if (starts.length !== 1) return null;
    order = [starts[0]];
    types = [];
    while (out.has(order[order.length - 1])) {
      const e = out.get(order[order.length - 1]);
      if (order.includes(e.to)) return null;
      order.push(e.to);
      types.push(e.type || "data");
    }
    if (order.length !== ids.length) return null;
  }
  const beams = lane.beams || {};
  const joints = types.map((t, i) => {
    const a = ((beams[order[i]] || {}).output || []);
    const b = ((beams[order[i + 1]] || {}).input || []);
    if (t !== "after" && a.length === 1 && b.length === 1 && a[0] === b[0]) return { kind: "fused", address: a[0] };
    return { kind: "gap", label: t === "after" || t === "order" ? "after" : t };
  });
  return { order, joints };
}

/* Run-card status → pill glyph (colour is never the only cue). */
export const STATUS_GLYPH = { queued: "◌", paused: "‖", done: "✓", completed: "✓", failed: "✗", cancelled: "⊘" };

/* A stage run item's status → chain-dot class suffix. */
export function stageState(status, jobPaused) {
  const s = String(status || "pending");
  if (s === "running") return jobPaused ? "paused" : "run";
  if (["completed", "passed", "done", "exception"].includes(s)) return "done";
  if (["failed", "error"].includes(s)) return "failed";
  return "pending";
}

/* Status glyphs used in a workflow head's "last …" summary. */
const LAST_GLYPH = { done: "✓", completed: "✓", succeeded: "✓", failed: "✗", rolled_back: "✗", cancelled: "⊘", running: "▸" };

/*
 * The second line of a workflow lane's head panel:
 * ``3 steps · cron · last ✓ done`` (the "last" part only once it ran).
 */
export function workflowSummary(meta) {
  const m = meta || {};
  const n = (m.steps || []).length;
  const parts = [n + " step" + (n === 1 ? "" : "s"), (m.trigger || "manual") + (m.enabled === false ? " · disabled" : "")];
  const last = m.last_run_status;
  if (last) parts.push("last " + (LAST_GLYPH[last] ? LAST_GLYPH[last] + " " : "") + last);
  return parts.join(" · ");
}

/*
 * A workflow step's box text and accessible name. The engine colour
 * carries the engine visually; its name moves to title / aria-label.
 */
export function stepBoxLabel({ kindLabel, stepId, engine }) {
  const aria = "step " + stepId + " · " + (kindLabel || "pipeline") + (engine ? " · engine " + engine : "");
  return { kind: kindLabel || "", name: stepId, title: aria + " — Alt-click opens the engine", aria };
}

/*
 * A workflow step's live status: the live workflow run's step status
 * wins, else the status of its config's own job.
 */
const STEP_TO_STATUS = {
  waiting: "waiting", starting: "running", snapshotting: "running", queued: "queued", running: "running",
  probing: "running", cleaning: "running", rolling_back: "running", done: "done", succeeded: "done",
  completed: "done", failed: "failed", error: "failed", rollback_failed: "failed", rolled_back: "cancelled",
  cancelled: "cancelled", skipped: "skipped", paused: "paused", idle: "idle",
};

/* A workflow run's status → head pill status. */
const RUN_TO_STATUS = { running: "running", stopping: "running", rolling_back: "running", finishing: "running" };

export function stepStatus(stepId, run, configStatus) {
  const s = run && (run.steps || []).find((x) => x.id === stepId);
  const st = (s && s.status) || configStatus || "idle";
  return has(STEP_TO_STATUS, st) ? STEP_TO_STATUS[st] : "idle";
}

export function runStatus(run) {
  return run && has(RUN_TO_STATUS, run.status) ? RUN_TO_STATUS[run.status] : "idle";
}

/* ------------------------------------------------------------ triggers */

/* Trigger type → chip icon key (``cards.js`` draws the icon). */
export const TRIGGER_ICON = { manual: "hand", cron: "clock", interval: "repeat", watch: "eye" };

/*
 * The trigger chip at the left end of a line: ``{type, icon, text, title,
 * off}``. ``meta`` is a config (or workflow) node's meta: ``trigger``
 * (type), ``trigger_detail`` ({cron, interval_minutes}), ``enabled``,
 * ``next_fire_at``. ``fmtNext`` formats the next fire time (injected so
 * this stays pure).
 */
export function triggerModel(meta, fmtNext = (s) => s) {
  const m = meta || {};
  const type = has(TRIGGER_ICON, m.trigger) ? m.trigger : "manual";
  const d = m.trigger_detail || {};
  let text = type;
  if (type === "cron" && d.cron) text = "cron " + d.cron;
  else if (type === "interval" && d.interval_minutes) text = "every " + d.interval_minutes + "m";
  const off = m.enabled === false;
  const next = !off && type !== "manual" && m.next_fire_at ? fmtNext(m.next_fire_at) : "";
  const title = "trigger · " + text + (off ? " · disabled" : "") + (next ? " · next " + next : "");
  return { type, icon: TRIGGER_ICON[type], text, next, off, title };
}

/* ------------------------------------------------------------ activity */

/*
 * What is active right now, from the live jobs: a job that is running
 * (not paused / pausing) makes its config, its input address and its
 * output address active. Returns ``{configs: Set, addresses: Set}``
 * (config names and address names).
 */
export function activeSets(jobs) {
  const configs = new Set(), addresses = new Set();
  for (const j of jobs || []) {
    if (!j || j.status !== "running" || j.paused || j.pause_requested) continue;
    if (j.config) configs.add(j.config);
    if (j.input_address) addresses.add(j.input_address);
    if (j.output_address) addresses.add(j.output_address);
  }
  return { configs, addresses };
}

/*
 * Is one end of a wire active? ``end`` is ``{kind: "config"|"address"|
 * "trigger"|"perrun", name, config}``. A trigger, or a location chosen
 * per run, is active while its config's job runs.
 */
export function endActive(end, act) {
  if (!end) return false;
  if (end.kind === "address") return act.addresses.has(end.name);
  return act.configs.has(end.config || end.name);
}

/* A wire flows (animates to the right) only while *both* of its ends are active. */
export function wireFlows(a, b, act) {
  return endActive(a, act) && endActive(b, act);
}

