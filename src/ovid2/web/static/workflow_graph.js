/*
 * Workflow graph — layout + SVG rendering shared by the canvas editor
 * (workflow_canvas.js), the run view (workflow_run.js) and the index
 * thumbnails (workflows.js).
 *
 * Model:   { steps: [{id, pipeline, label, overrides, rollback, position}],
 *            edges: [{from, to, type: "data"|"after"}], trigger: {type, ...} }
 * Layout:  layered left → right (longest-path ranks, then a few barycentre
 *          sweeps to reduce crossings). Positions saved on a step win.
 * Render:  plain SVG (no library) styled only by CSS classes (.wf-*), so
 *          every theme applies. Node: kind accent bar, pipeline name, the
 *          resolved input and output, a kind badge and status / rollback marks.
 * Sizing:  text is never cut. ``measure()`` reads the rendered width of every
 *          label and each component grows to hold its whole text; the layout
 *          spaces the columns from those widths (NODE_W / TRIGGER_W are the
 *          minimum widths). The canvas scrolls when the graph is larger than
 *          the stage (PanZoom).
 *
 * Dependency-free ES module.
 */

export const NODE_W = 232; // minimum step width
export const NODE_H = 104;
export const COL_GAP = 96;
export const ROW_GAP = 30;
export const TRIGGER_W = 132; // minimum trigger width
export const TRIGGER_H = 40;
const NODE_PAD = 16;
const IO_VALUE_X = 44; // input / output values start after the "in" / "out" keys
const CHIP_CLEARANCE = 32;

const NS = "http://www.w3.org/2000/svg";

export function svgEl(tag, attrs = {}, parent = null) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) el.setAttribute(k, String(v));
  }
  if (parent) parent.appendChild(el);
  return el;
}

export const esc = (s) => String(s == null ? "" : s).replace(/[<>&"']/g,
  (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[c]);

/* ------------------------------------------------------------- measuring */

const widthCache = new Map();
let ruler = null;

/*
 * Rendered width (px) of ``text`` as a <text class=textCls> inside a
 * <g class=groupCls> — the same classes the drawing uses, so the theme's own
 * font decides the size.
 */
export function textWidth(text, textCls = "", groupCls = "") {
  const str = String(text == null ? "" : text);
  if (!str) return 0;
  const key = `${groupCls}|${textCls}|${str}`;
  if (widthCache.has(key)) return widthCache.get(key);
  if (!ruler) {
    ruler = svgEl("svg", { class: "wf-measure", width: 0, height: 0, "aria-hidden": "true" }, document.body);
  }
  const g = svgEl("g", { class: groupCls || null }, ruler);
  const t = svgEl("text", { class: textCls || null }, g);
  t.textContent = str;
  let w = 0;
  try { w = t.getComputedTextLength(); } catch (_e) { w = 0; }
  g.remove();
  // No layout yet (hidden tab): estimate, and do not cache the guess.
  if (!w) return str.length * 7.5;
  w = Math.ceil(w);
  widthCache.set(key, w);
  return w;
}

/*
 * Run ``cb`` whenever page fonts have loaded (widths measured before are
 * stale). A font is only fetched when the first text needs it, which may be
 * after this call: so listen, and do not trust "loaded" now.
 */
export function whenFontsReady(cb) {
  if (!document.fonts || !document.fonts.addEventListener) return;
  const again = () => { widthCache.clear(); cb(); };
  document.fonts.addEventListener("loadingdone", again);
  if (document.fonts.status !== "loaded") document.fonts.ready.then(again);
}

function kindOf(step, ctx) {
  const pipe = (ctx.pipelines || {})[step.pipeline] || null;
  return pipe ? pipe.kind : "missing";
}

const LATER = "choose at run time"; // an input or output that is still open

/* The texts one step shows: kind badge, title and its input / output lines. */
function nodeTexts(step, ctx) {
  const io = ctx.resolveIO ? ctx.resolveIO(step) : null;
  return {
    kind: String(kindOf(step, ctx)).replace("_", " "),
    title: step.label || step.pipeline || "",
    io: io ? [
      ["in", io.inputFrom ? `\u21e2 ${io.inputFrom}` : io.input || LATER],
      ["out", io.output || LATER],
    ] : null,
    plain: io ? "" : step.pipeline || "",
  };
}

function kindBadgeWidth(kindText) {
  return Math.max(34, textWidth(kindText, "", "wf-node-kind") + 14);
}

/* "Starts" over what starts it. ``ctx.startsText`` may know better words
   ("Daily 3:00 AM") than the browser can make of a cron expression. */
function triggerTexts(trigger, ctx = {}) {
  const t = (trigger && trigger.type) || "manual";
  const sub = (ctx.startsText && trigger && ctx.startsText(trigger)) ||
    (t === "cron" ? trigger.cron || "On a schedule"
      : t === "interval" ? (trigger.interval_minutes ? `Every ${trigger.interval_minutes} minutes` : "At a fixed interval")
      : t === "watch" ? "When new data arrives" : "On demand");
  return { type: t, label: "Starts", sub };
}

function chipLabel(edge, ctx) {
  const extra = ctx.edgeLabel ? ctx.edgeLabel(edge) : null;
  return { extra, label: extra ? `${edge.type} \u00b7 ${extra.text}` : edge.type };
}

/*
 * Width every component needs to show its whole text:
 *   { nodes: {stepId: w}, trigger: w, chips: [w per edge] }
 */
export function measure(model, ctx = {}) {
  const nodes = {};
  for (const s of model.steps || []) {
    const tx = nodeTexts(s, ctx);
    // Header row: kind badge, then room for the three top-right marks.
    let w = NODE_PAD + kindBadgeWidth(tx.kind) + 8 + 3 * 22 + 4;
    w = Math.max(w, NODE_PAD + textWidth(tx.title, "wf-node-title") + NODE_PAD);
    if (tx.io) {
      for (const [, value] of tx.io) w = Math.max(w, IO_VALUE_X + textWidth(value, "wf-node-sub") + NODE_PAD);
    } else {
      w = Math.max(w, NODE_PAD + textWidth(tx.plain, "wf-node-sub") + NODE_PAD);
    }
    nodes[s.id] = Math.max(NODE_W, Math.ceil(w));
  }
  const tt = triggerTexts(model.trigger, ctx);
  const trigger = Math.max(TRIGGER_W, 40 + Math.max(
    textWidth(tt.label, "wf-trigger-label"), textWidth(tt.sub, "wf-trigger-sub")) + 18);
  const chips = (model.edges || []).map((e) =>
    Math.max(40, textWidth(chipLabel(e, ctx).label, "", "wf-edge-chip is-cond") + 18));
  return { nodes, trigger, chips };
}

const widthOf = (sizes, id) => (sizes && sizes.nodes && sizes.nodes[id]) || NODE_W;
const triggerWidth = (sizes) => (sizes && sizes.trigger) || TRIGGER_W;

/* ------------------------------------------------------------------ layout */

export function ranks(steps, edges) {
  const ids = steps.map((s) => s.id);
  const parents = new Map(ids.map((i) => [i, []]));
  for (const e of edges) if (parents.has(e.to) && parents.has(e.from)) parents.get(e.to).push(e.from);
  const rank = new Map();
  const visiting = new Set();
  const visit = (id) => {
    if (rank.has(id)) return rank.get(id);
    if (visiting.has(id)) return 0; // cycle guard (validation reports it)
    visiting.add(id);
    let r = 0;
    for (const p of parents.get(id) || []) r = Math.max(r, visit(p) + 1);
    visiting.delete(id);
    rank.set(id, r);
    return r;
  };
  ids.forEach(visit);
  return rank;
}

/*
 * Return {id: {x, y, w}} — auto layout for every step (ignores saved
 * positions). ``sizes`` (from ``measure``) widens each column to its widest
 * step and each gap to the widest link label crossing it.
 */
export function autoLayout(steps, edges, sizes = null) {
  const rank = ranks(steps, edges);
  const cols = [];
  for (const s of steps) {
    const r = rank.get(s.id) || 0;
    (cols[r] = cols[r] || []).push(s.id);
  }
  const parents = new Map(steps.map((s) => [s.id, []]));
  const children = new Map(steps.map((s) => [s.id, []]));
  for (const e of edges) {
    if (parents.has(e.to) && children.has(e.from)) {
      parents.get(e.to).push(e.from);
      children.get(e.from).push(e.to);
    }
  }
  const order = new Map();
  cols.forEach((col) => col && col.forEach((id, i) => order.set(id, i)));
  const bary = (id, nb) => {
    const ns = nb.get(id) || [];
    if (!ns.length) return order.get(id);
    return ns.reduce((a, n) => a + order.get(n), 0) / ns.length;
  };
  for (let sweep = 0; sweep < 4; sweep++) {
    const forward = sweep % 2 === 0;
    const seq = forward ? cols.slice(1) : cols.slice(0, -1).reverse();
    for (const col of seq) {
      if (!col) continue;
      col.sort((a, b) => bary(a, forward ? parents : children) - bary(b, forward ? parents : children));
      col.forEach((id, i) => order.set(id, i));
    }
  }
  const P = NODE_H + ROW_GAP;
  const tallest = Math.max(1, ...cols.map((c) => (c ? c.length : 0)));
  const pos = {};
  // Column x: running sum of the widest step per column plus the gap its
  // outgoing link labels need.
  const colX = [];
  let nextX = triggerWidth(sizes) + COL_GAP;
  for (let r = 0; r < cols.length; r++) {
    colX[r] = nextX;
    const colW = Math.max(NODE_W, ...(cols[r] || []).map((id) => widthOf(sizes, id)));
    let gap = COL_GAP;
    edges.forEach((e, i) => {
      if (rank.get(e.from) === r && rank.get(e.to) === r + 1 && sizes && sizes.chips && sizes.chips[i]) {
        gap = Math.max(gap, sizes.chips[i] + CHIP_CLEARANCE);
      }
    });
    nextX += colW + gap;
  }
  cols.forEach((col, r) => {
    if (!col) return;
    const x = colX[r];
    // Stacked slots (centred on the tallest column) are the fallback.
    const slot = col.map((_, i) => ((tallest - col.length) * P) / 2 + i * P);
    // Desired y: mean of the parents' y, so a child meets its parents midway.
    const want = col.map((id, i) => {
      const ys = (parents.get(id) || []).filter((p) => pos[p]).map((p) => pos[p].y);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : slot[i];
    });
    const ys = [];
    want.forEach((d, i) => ys.push(i ? Math.max(d, ys[i - 1] + P) : d));
    // Centre the whole column on what its members wanted (spacing preserved).
    const shift = want.reduce((a, d, i) => a + d - ys[i], 0) / col.length;
    col.forEach((id, i) => {
      pos[id] = { x, y: ys[i] + shift, w: widthOf(sizes, id) };
    });
  });
  const top = Math.min(0, ...Object.values(pos).map((p) => p.y));
  if (top < 0) for (const id in pos) pos[id].y -= top;
  return pos;
}

/* Positions honouring saved coordinates; unsaved steps get the auto layout. */
export function layout(steps, edges, sizes = null) {
  const auto = autoLayout(steps, edges, sizes);
  const pos = {};
  for (const s of steps) {
    const p = s.position;
    pos[s.id] = p && Number.isFinite(p.x) && Number.isFinite(p.y)
      ? { x: p.x, y: p.y, w: widthOf(sizes, s.id) } : auto[s.id];
  }
  return pos;
}

export function rootIds(steps, edges) {
  const targets = new Set(edges.map((e) => e.to));
  return steps.filter((s) => !targets.has(s.id)).map((s) => s.id);
}

export function triggerPos(steps, edges, pos, sizes = null) {
  const roots = rootIds(steps, edges);
  const ys = roots.map((id) => pos[id]).filter(Boolean).map((p) => p.y + NODE_H / 2);
  const xs = roots.map((id) => pos[id]).filter(Boolean).map((p) => p.x);
  const cy = ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : NODE_H / 2;
  const w = triggerWidth(sizes);
  const x = xs.length ? Math.min(...xs) - COL_GAP - w : 0;
  return { x, y: cy - TRIGGER_H / 2, w };
}

/* Bezier from (x1,y1) to (x2,y2), horizontal tangents. */
export function curve(x1, y1, x2, y2) {
  const dx = Math.max(40, Math.abs(x2 - x1) * 0.5);
  return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
}

/* ------------------------------------------------------------------ render */

export const TRIGGER_GLYPH = {
  manual: '<path d="M9 11V5a1.5 1.5 0 0 1 3 0v6M12 10V4a1.5 1.5 0 0 1 3 0v6M15 10.5V6a1.5 1.5 0 0 1 3 0v8a6 6 0 0 1-6 6h-1.5a6 6 0 0 1-4.6-2.2L3.5 14a1.6 1.6 0 0 1 2.4-2.1L9 14"/>',
  cron: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  interval: '<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v4h-4"/>',
  watch: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
};

function glyph(parent, inner, x, y, size, cls) {
  const g = svgEl("svg", {
    x, y, width: size, height: size, viewBox: "0 0 24 24", class: cls,
    fill: "none", stroke: "currentColor", "stroke-width": 2,
    "stroke-linecap": "round", "stroke-linejoin": "round",
  }, parent);
  g.innerHTML = inner;
  return g;
}

export function ensureDefs(svg) {
  let defs = svg.querySelector("defs");
  if (defs) return defs;
  defs = svgEl("defs", {}, svg);
  for (const [id, cls] of [["wf-arrow-data", "wf-arrow is-data"], ["wf-arrow-after", "wf-arrow is-after"],
                           ["wf-arrow-sel", "wf-arrow is-selected"], ["wf-arrow-trig", "wf-arrow is-trigger"]]) {
    const m = svgEl("marker", {
      id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse",
    }, defs);
    svgEl("path", { d: "M0,0 L10,5 L0,10 z", class: cls }, m);
  }
  const pat = svgEl("pattern", { id: "wf-grid", width: 24, height: 24, patternUnits: "userSpaceOnUse" }, defs);
  svgEl("circle", { cx: 1, cy: 1, r: 1, class: "wf-grid-dot" }, pat);
  return defs;
}

/*
 * Draw the whole graph into ``layer`` (a <g>). ``ctx``:
 *   pipelines   {name: {kind, input_address, output_address, ...}}
 *   status      {stepId: status}    (run view) — optional
 *   selected    {kind: "step"|"edge", id}     — optional
 *   errors      {stepId: [msg]}               — optional
 *   resolveIO   (step) => {input, output, inputFrom}
 *   edgeLabel   (edge) => {text, cls, title} | null   — optional branch chip
 *   decisions   {"from→to": {taken, reason}}  (run view) — optional
 *   sizes       measure(model, ctx)           — optional (measured if absent)
 */
export function drawGraph(layer, model, pos, ctx = {}) {
  layer.innerHTML = "";
  const { steps, edges } = model;
  const sizes = ctx.sizes || measure(model, ctx);
  const wOf = (id) => (pos[id] && pos[id].w) || widthOf(sizes, id);
  const edgesG = svgEl("g", { class: "wf-edges" }, layer);
  const nodesG = svgEl("g", { class: "wf-nodes" }, layer);

  // Trigger pill → roots.
  if (steps.length && model.trigger) {
    const tp = triggerPos(steps, edges, pos, sizes);
    const tt = triggerTexts(model.trigger, ctx);
    const t = tt.type;
    const tg = svgEl("g", { class: `wf-trigger is-${t}`, transform: `translate(${tp.x},${tp.y})`, "data-trigger": "1" }, nodesG);
    svgEl("rect", { width: tp.w, height: TRIGGER_H, rx: TRIGGER_H / 2, class: "wf-trigger-body" }, tg);
    glyph(tg, TRIGGER_GLYPH[t] || TRIGGER_GLYPH.manual, 12, 10, 20, "wf-trigger-icon");
    const label = svgEl("text", { x: 40, y: 18, class: "wf-trigger-label" }, tg);
    label.textContent = tt.label;
    const sub = svgEl("text", { x: 40, y: 31, class: "wf-trigger-sub" }, tg);
    sub.textContent = tt.sub;
    for (const id of rootIds(steps, edges)) {
      const p = pos[id];
      if (!p) continue;
      svgEl("path", {
        d: curve(tp.x + tp.w, tp.y + TRIGGER_H / 2, p.x - 2, p.y + NODE_H / 2),
        class: "wf-edge is-trigger", "marker-end": "url(#wf-arrow-trig)",
      }, edgesG);
    }
  }

  // Edges.
  edges.forEach((e, i) => {
    const a = pos[e.from];
    const b = pos[e.to];
    if (!a || !b) return;
    const sel = ctx.selected && ctx.selected.kind === "edge" && ctx.selected.id === i;
    const aw = wOf(e.from);
    const d = curve(a.x + aw, a.y + NODE_H / 2, b.x - 2, b.y + NODE_H / 2);
    const g = svgEl("g", { class: `wf-edge-g${sel ? " is-selected" : ""}`, "data-edge": i }, edgesG);
    svgEl("path", { d, class: "wf-edge-hit" }, g);
    const st = ctx.status ? ctx.status[e.from] : null;
    // Run view: whether the link was taken ("is-taken" / "is-not-taken").
    const dec = ctx.decisions ? ctx.decisions[`${e.from}\u2192${e.to}`] : null;
    const decCls = dec ? (dec.taken ? " is-taken" : " is-not-taken") : "";
    const { extra, label } = chipLabel(e, ctx);
    const branchCls = extra ? ` ${extra.cls}` : "";
    svgEl("path", {
      d,
      class: `wf-edge is-${e.type}${branchCls}${st ? " from-" + st : ""}${decCls}${sel ? " is-selected" : ""}`,
      "marker-end": `url(#${sel ? "wf-arrow-sel" : e.type === "data" ? "wf-arrow-data" : "wf-arrow-after"})`,
    }, g);
    // Mid-point chip: the link type, plus its branch label (if / else / on fail).
    const mx = (a.x + aw + b.x) / 2;
    const my = (a.y + b.y) / 2 + NODE_H / 2;
    const w = (sizes.chips && sizes.chips[i]) || Math.max(40, textWidth(label, "", "wf-edge-chip is-cond") + 18);
    const chip = svgEl("g", { class: `wf-edge-chip is-${e.type}${branchCls}${decCls}`, transform: `translate(${mx},${my})` }, g);
    svgEl("rect", { x: -w / 2, y: -9, width: w, height: 18, rx: 9 }, chip);
    const tx = svgEl("text", { x: 0, y: 4, "text-anchor": "middle" }, chip);
    tx.textContent = label;
    const tip = (extra && extra.title ? extra.title : "") + (dec && dec.reason ? `${extra && extra.title ? "\n" : ""}${dec.taken ? "taken" : "not taken"}: ${dec.reason}` : "");
    if (tip) svgEl("title", {}, chip).textContent = tip;
  });

  // Nodes.
  for (const s of steps) {
    const p = pos[s.id];
    if (!p) continue;
    const pipe = (ctx.pipelines || {})[s.pipeline] || null;
    const kind = kindOf(s, ctx);
    const nw = wOf(s.id);
    const tx = nodeTexts(s, ctx);
    const st = ctx.status ? ctx.status[s.id] || "waiting" : null;
    const sel = ctx.selected && ctx.selected.kind === "step" && ctx.selected.id === s.id;
    const err = ctx.errors && ctx.errors[s.id] && ctx.errors[s.id].length;
    const g = svgEl("g", {
      class: `wf-node${sel ? " is-selected" : ""}${err ? " has-error" : ""}${st ? " status-" + st : ""}${pipe ? "" : " is-missing"}`,
      transform: `translate(${p.x},${p.y})`, "data-step": s.id, "data-kind": kind,
      tabindex: 0, role: "button", "aria-label": `Step ${s.label || s.pipeline}`,
    }, nodesG);
    svgEl("rect", { width: nw, height: NODE_H, rx: 12, class: "wf-node-body" }, g);
    svgEl("rect", { width: 5, height: NODE_H - 16, x: 0, y: 8, rx: 2.5, class: "wf-node-accent" }, g);
    // Header line: kind badge + title.
    const kb = svgEl("g", { class: "wf-node-kind", transform: "translate(16,12)" }, g);
    const kindText = tx.kind;
    const kw = kindBadgeWidth(kindText);
    svgEl("rect", { width: kw, height: 17, rx: 8.5 }, kb);
    const kt = svgEl("text", { x: kw / 2, y: 12.2, "text-anchor": "middle" }, kb);
    kt.textContent = kindText;
    const title = svgEl("text", { x: 16, y: 47, class: "wf-node-title" }, g);
    title.textContent = tx.title;
    if (tx.io) {
      // One line each for the input and the output, in full.
      tx.io.forEach(([key, value], row) => {
        const y = 68 + row * 17;
        svgEl("text", { x: NODE_PAD, y, class: "wf-node-sub wf-node-io-key" }, g).textContent = key;
        svgEl("text", { x: IO_VALUE_X, y, class: "wf-node-sub" }, g).textContent = value;
      });
    } else {
      svgEl("text", { x: NODE_PAD, y: 68, class: "wf-node-sub" }, g).textContent = tx.plain;
    }
    // Status / rollback / error marks (top-right).
    let mx = nw - 22;
    if (st) {
      const dot = svgEl("g", { class: `wf-node-status status-${st}`, transform: `translate(${mx},20)` }, g);
      svgEl("circle", { r: 7 }, dot);
      if (st === "running" || st === "queued" || st === "snapshotting" || st === "probing" || st === "rolling_back" || st === "cleaning") {
        svgEl("circle", { r: 11, class: "wf-pulse" }, dot);
      }
      const tt = svgEl("title", {}, dot);
      tt.textContent = st.replace(/_/g, " ");
      mx -= 22;
    }
    if (s.rollback !== false) {
      const sh = glyph(g, '<path d="M12 21s7-3.5 7-9V6l-7-3-7 3v6c0 5.5 7 9 7 9z"/>', mx - 8, 12, 16, "wf-node-shield");
      const tt = svgEl("title", {}, sh);
      tt.textContent = "rolled back if the workflow fails";
      mx -= 22;
    }
    if (err) {
      const w = glyph(g, '<path d="M12 3l9.5 17h-19z"/><path d="M12 10v4M12 17v.5"/>', mx - 8, 12, 16, "wf-node-warn");
      const tt = svgEl("title", {}, w);
      tt.textContent = ctx.errors[s.id].join("\n");
    }
    // Ports.
    svgEl("circle", { cx: 0, cy: NODE_H / 2, r: 6, class: "wf-port is-in", "data-port": "in" }, g);
    svgEl("circle", { cx: nw, cy: NODE_H / 2, r: 6, class: "wf-port is-out", "data-port": "out" }, g);
  }
  return { edgesG, nodesG, sizes };
}

/* Bounding box of the drawn graph (for fit-to-screen). */
export function bounds(steps, edges, pos, sizes = null) {
  if (!steps.length) return { x: 0, y: 0, w: 600, h: 300 };
  const tp = triggerPos(steps, edges, pos, sizes);
  let x0 = tp.x, y0 = Math.min(tp.y, Infinity), x1 = -Infinity, y1 = -Infinity;
  for (const s of steps) {
    const p = pos[s.id];
    if (!p) continue;
    x0 = Math.min(x0, p.x); y0 = Math.min(y0, p.y);
    x1 = Math.max(x1, p.x + (p.w || widthOf(sizes, s.id))); y1 = Math.max(y1, p.y + NODE_H);
  }
  y0 = Math.min(y0, tp.y);
  y1 = Math.max(y1, tp.y + TRIGGER_H);
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/*
 * Scroll + zoom for the canvas (no d3 dependency).
 *
 * The <svg> is as large as the graph (never smaller than the stage) and lives
 * in a scrolling element (``.wf-scroll``), so a workflow wider than the stage
 * gets a horizontal scroll bar instead of being shrunk. Dragging the
 * background scrolls; Ctrl / ⌘ + wheel and the buttons zoom; ``fit`` shrinks
 * the whole graph into view on demand.
 */
export class PanZoom {
  constructor(svg, layer, onChange) {
    this.svg = svg;
    this.layer = layer;
    this.scroller = svg.closest("[data-wf-scroll]") || svg.parentElement;
    this.k = 1; this.tx = 40; this.ty = 40;
    this.pad = 40;
    this.box = null;      // graph bounds the canvas currently holds
    this.ox = 0; this.oy = 0; // centring offset, set by centre() / fit()
    this.onChange = onChange || (() => {});
    this._drag = null;
    svg.addEventListener("wheel", (ev) => {
      if (!ev.ctrlKey && !ev.metaKey) return; // plain wheel scrolls the stage
      ev.preventDefault();
      const r = this.scroller.getBoundingClientRect();
      this.zoomAt(ev.clientX - r.left, ev.clientY - r.top, ev.deltaY < 0 ? 1.12 : 1 / 1.12);
    }, { passive: false });
    svg.addEventListener("pointerdown", (ev) => {
      if (ev.target !== svg && !ev.target.classList.contains("wf-bg")) return;
      this._drag = {
        x: ev.clientX, y: ev.clientY, moved: false,
        left: this.scroller.scrollLeft, top: this.scroller.scrollTop,
      };
      svg.setPointerCapture(ev.pointerId);
      svg.classList.add("is-panning");
    });
    svg.addEventListener("pointermove", (ev) => {
      if (!this._drag) return;
      const dx = ev.clientX - this._drag.x, dy = ev.clientY - this._drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) this._drag.moved = true;
      this.scroller.scrollLeft = this._drag.left - dx;
      this.scroller.scrollTop = this._drag.top - dy;
    });
    const end = () => {
      if (this._drag) this._panEndedMoved = this._drag.moved;
      this._drag = null;
      svg.classList.remove("is-panning");
    };
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
    this.apply();
  }
  /* Size the <svg> to the graph and place the layer; the stage scrolls the rest. */
  apply() {
    const b = this.box || { x: 0, y: 0, w: 0, h: 0 };
    this.tx = this.pad + this.ox - b.x * this.k;
    this.ty = this.pad + this.oy - b.y * this.k;
    // CSS min-width / min-height: 100% keeps it at least as large as the stage.
    // (Set as styles: the page-wide ``svg { height: auto }`` beats attributes.)
    this.svg.style.width = `${Math.ceil(b.w * this.k + 2 * this.pad + this.ox)}px`;
    this.svg.style.height = `${Math.ceil(b.h * this.k + 2 * this.pad + this.oy)}px`;
    this.layer.setAttribute("transform", `translate(${this.tx},${this.ty}) scale(${this.k})`);
    this.onChange(this.k);
  }
  /*
   * Tell the canvas what it holds (``bounds(...)``), after every draw. The
   * first call centres a graph that is smaller than the stage. ``growOnly``
   * (while a step is being dragged) only extends right / down, so nothing
   * moves under the pointer.
   */
  setContent(box, { growOnly = false } = {}) {
    const old = this.box;
    if (!old) {
      this.box = { ...box };
      this.centre();
      return;
    }
    if (growOnly) {
      this.box = {
        x: old.x, y: old.y,
        w: Math.max(old.w, box.x + box.w - old.x), h: Math.max(old.h, box.y + box.h - old.y),
      };
      this.apply();
      return;
    }
    this.box = { ...box };
    this.apply();
    // The graph grew to the left / top: keep what was in view where it was.
    this.scroller.scrollLeft += (old.x - box.x) * this.k;
    this.scroller.scrollTop += (old.y - box.y) * this.k;
  }
  /* Centre a graph smaller than the stage; a larger one starts at its left edge. */
  centre() {
    const b = this.box;
    if (!b) return;
    const cw = this.scroller.clientWidth, ch = this.scroller.clientHeight;
    this.ox = Math.max(0, (cw - b.w * this.k) / 2 - this.pad);
    this.oy = Math.max(0, (ch - b.h * this.k) / 2 - this.pad);
    this.apply();
    this.scroller.scrollLeft = 0;
    this.scroller.scrollTop = 0;
  }
  /* Zoom keeping the point at (cx, cy) of the visible stage in place. */
  zoomAt(cx, cy, f) {
    const k = Math.min(2.5, Math.max(0.25, this.k * f));
    const gx = (this.scroller.scrollLeft + cx - this.tx) / this.k;
    const gy = (this.scroller.scrollTop + cy - this.ty) / this.k;
    this.k = k;
    this.apply();
    this.scroller.scrollLeft = gx * k + this.tx - cx;
    this.scroller.scrollTop = gy * k + this.ty - cy;
  }
  zoom(f) {
    this.zoomAt(this.scroller.clientWidth / 2, this.scroller.clientHeight / 2, f);
  }
  /* Shrink (or enlarge, up to 125%) so the whole graph is visible at once. */
  fit(box) {
    const cw = this.scroller.clientWidth, ch = this.scroller.clientHeight;
    if (!cw || !ch) return;
    this.box = { ...box };
    this.k = Math.min(1.25, Math.max(0.25, Math.min((cw - 2 * this.pad) / box.w, (ch - 2 * this.pad) / box.h)));
    this.centre();
  }
  /* Client → graph coordinates. */
  toGraph(clientX, clientY) {
    const r = this.svg.getBoundingClientRect();
    return { x: (clientX - r.left - this.tx) / this.k, y: (clientY - r.top - this.ty) / this.k };
  }
}

/* Build the canvas skeleton: background grid rect + transformed layer. */
export function mountCanvas(svg) {
  svg.innerHTML = "";
  ensureDefs(svg);
  svgEl("rect", { x: 0, y: 0, width: "100%", height: "100%", fill: "url(#wf-grid)", class: "wf-bg" }, svg);
  const layer = svgEl("g", { class: "wf-layer" }, svg);
  const overlay = svgEl("g", { class: "wf-overlay" }, layer);
  const graph = svgEl("g", { class: "wf-graph" }, layer);
  layer.insertBefore(graph, overlay);
  return { layer, graph, overlay };
}
