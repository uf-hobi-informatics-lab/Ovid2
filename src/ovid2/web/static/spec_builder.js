/*
 * Ovid2 spec builder — the package builder (/pipeline-packages/{p}/builder),
 * the form of one transform (/transforms?name=…, /transforms/new) and the
 * editor inside the Navigator.
 *
 * Every document has two synchronised views:
 *
 *   Form — generated from the document's schema / catalogue (transform op
 *          params_schema, mapper-op catalogue, fixer catalogue, settings
 *          constants). Editing the form re-serialises the YAML.
 *   YAML — a CodeMirror editor (yaml_editor.js) live-linted through
 *          POST /api/v1/pipeline-packages/{p}/builder:validate.
 *          Editing the YAML re-renders the form when it parses.
 *
 * Saving goes through the matching PUT / PATCH endpoint; the server
 * re-validates before writing (schema, op params, SQL expression
 * allow-list, fixer registry, CDM tables). Comments in the YAML are kept
 * when you edit in the YAML tab; saving from the Form tab re-serialises
 * (the UI warns when that would drop comments).
 *
 * Documents (``doc.type``):
 *   transform    library / private chain     steps of library ops
 *   assignments  transforms/assignments.yaml table → [chain | inline steps]
 *   fixers       fixer_configs.yaml          table → [fix entries]
 *   formatter    formatters/<t>.yaml         adapter, sources, projections …
 *   mapper       mappers/<t>.yaml            ops
 *   settings     pipeline_settings.py        literal constants (PATCH)
 */

const words = window.Ovid2Words;
const root = document.getElementById("spec-builder");
const MODE = root ? root.dataset.mode || "pipeline" : "";
// Mutable so the navigator (/navigator) can re-target the shared editor at
// whichever package is selected — see ``setContext`` below.
let PIPELINE = root ? root.dataset.pipeline || "" : "";
let CAN_WRITE = root ? root.dataset.canWrite === "true" : false;
const API = "/api/v1";

/* -------------------------------------------------------------- helpers */

const esc = (s) => String(s == null ? "" : s).replace(/[<>&"']/g,
  (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[c]);
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
const enc = encodeURIComponent;

async function api(method, path, body) {
  const opts = { method, credentials: "same-origin", headers: { Accept: "application/json" } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(API + path, opts);
  let data = null;
  try { data = await r.json(); } catch (_e) { data = null; }
  if (!r.ok) {
    const d = data && data.detail;
    const msg = typeof d === "string" ? d : d && d.status === "awaiting_approval"
      ? window.Ovid2Words.waiting(d.approval_id)
      : JSON.stringify(d || data || r.statusText);
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return data;
}

function debounce(fn, ms) {
  let t = 0;
  return (...a) => { window.clearTimeout(t); t = window.setTimeout(() => fn(...a), ms); };
}

let yamlLib = null;
async function yamlMod() {
  if (!yamlLib) yamlLib = await import("/static/yaml_editor.js");
  return yamlLib;
}

function parseScalar(text, schema) {
  const t = String(text);
  if (schema && (schema.type === "integer" || schema.type === "number")) {
    if (t.trim() === "") return undefined;
    const n = Number(t);
    return Number.isFinite(n) ? n : t;
  }
  if (schema && schema.type === "boolean") return t === "true";
  if (!schema || !schema.type) {
    if (t === "") return undefined;
    if (/^-?\d+(\.\d+)?$/.test(t)) return Number(t);
    if (t === "true" || t === "false") return t === "true";
    if (t === "null") return null;
  }
  return t;
}

/* ----------------------------------------------------- catalogues (cached) */

const cache = {};
async function catalogue(name) {
  if (cache[name]) return cache[name];
  const path = { transforms: "/transforms", mapper_ops: "/mapper-ops", fixers: "/fixers",
    library: "/transform-library" }[name];
  cache[name] = await api("GET", path);
  return cache[name];
}

/* ---------------------------------------------------- closed-set pickers */

/*
 * UI rule U2: a parameter whose value must name something the package
 * knows (a CDM column, a table, a reference table, a vocabulary) is a
 * <select> / multi-select, never free text. ``pickContext.table`` is set by
 * the editor that is rendering (the table the spec belongs to); the lists
 * come from the package inspection (``window.__pbInspect``). With no
 * inspection (e.g. the shared library page) the field stays free text —
 * a library chain is CDM-agnostic, so any name is legitimate there.
 */
const pickContext = { table: "" };

function inspectTable(name) {
  const ins = window.__pbInspect;
  return ins && ins.tables ? ins.tables.find((t) => t.name === name) : null;
}

function choicesFor(key, prop) {
  const ins = window.__pbInspect;
  if (!ins) return null;
  const k = String(key).toLowerCase();
  const isArr = prop && prop.type === "array";
  if (k === "vocabulary") return ins.vocabularies || null;
  if (k === "reference_table" || k === "ref_table") return ins.reference_tables && ins.reference_tables.length ? ins.reference_tables : null;
  if (k === "auxiliary_tables" || k === "table" || k === "tables" || k === "target_table") {
    return (ins.tables || []).map((t) => t.name);
  }
  if (k === "column" || k === "columns" || k === "target_column" || k === "source_column" ||
      k === "key_columns" || k === "partition_by" || k === "order_by" || (isArr && /columns?$/.test(k))) {
    const t = inspectTable(pickContext.table);
    return t && t.columns && t.columns.length ? t.columns : null;
  }
  return null;
}

/* A <select> (single) or <select multiple> (array) over ``choices``; keeps
 * an unknown current value selectable so editing never silently drops it. */
function choiceWidget(choices, cur, multiple, required, onPick) {
  const sel = document.createElement("select");
  const curSet = new Set(multiple ? (Array.isArray(cur) ? cur.map(String) : []) : [cur == null ? "" : String(cur)]);
  const extra = [...curSet].filter((v) => v && !choices.includes(v));
  if (multiple) { sel.multiple = true; sel.size = Math.min(8, Math.max(3, choices.length + extra.length)); }
  sel.innerHTML = (multiple || required ? "" : '<option value="">Not set</option>') +
    [...choices, ...extra].map((c) => '<option value="' + esc(c) + '"' + (curSet.has(String(c)) ? " selected" : "") + ">" +
      esc(c) + (extra.includes(c) ? " (not in CDM)" : "") + "</option>").join("");
  sel.addEventListener("change", () => {
    if (multiple) { const v = Array.from(sel.selectedOptions).map((o) => o.value); onPick(v.length ? v : undefined); }
    else onPick(sel.value === "" ? undefined : sel.value);
  });
  return sel;
}

/* ---------------------------------------------------- parameter widgets */

let fieldIds = 0;

/* One field of the page kit (_form.html ``field``): its name in words, a "?"
 * with ``help``, then ``input``. */
function kitField(name, input, { help = "", required = false, wide = false } = {}) {
  const id = "spec-f" + (fieldIds += 1);
  const field = document.createElement("div");
  field.className = "pg-field" + (wide ? " pg-field--wide" : "");
  const head = document.createElement("div");
  head.className = "pg-field-label";
  const label = document.createElement("label");
  label.htmlFor = id;
  label.textContent = name;
  head.appendChild(label);
  if (required) head.insertAdjacentHTML("beforeend", '<span class="pg-required" aria-hidden="true" title="Needed">*</span>');
  if (help && window.Ovid2HelpTip) head.append(" ", window.Ovid2HelpTip.tip(help));
  input.id = id;
  field.append(head, input);
  return field;
}

/* A titled group of fields (_form.html ``section``). */
function kitGroup(title) {
  const group = document.createElement("fieldset");
  group.className = "form-section";
  const legend = document.createElement("legend");
  legend.textContent = title;
  group.appendChild(legend);
  return group;
}

const quiet = (text) => {
  const p = document.createElement("p");
  p.className = "pg-none";
  p.textContent = text;
  return p;
};

/*
 * Render one JSON-schema object's properties as form fields. ``onChange``
 * receives the full new params object. Returns a DOM node.
 */
function paramsForm(schema, params, onChange, opts = {}) {
  const wrap = document.createElement("div");
  wrap.className = "pg-fields";
  const props = (schema && schema.properties) || {};
  const required = new Set((schema && schema.required) || []);
  const value = { ...(params || {}) };
  const emit = () => onChange(Object.fromEntries(Object.entries(value).filter(([, v]) => v !== undefined)));
  const keys = Object.keys(props);
  // Unknown keys (permissive schemas, e.g. legacy_select) are edited as YAML.
  const extra = Object.keys(value).filter((k) => !props[k]);
  for (const key of keys) {
    const p = props[key] || {};
    let field = null;
    let input;
    const cur = value[key];
    const picks = !p.enum && (p.type === "string" || (p.type === "array" && (!p.items || p.items.type === "string")))
      ? choicesFor(key, p) : null;
    if (picks) {
      input = choiceWidget(picks, cur, p.type === "array", required.has(key), (v) => { value[key] = v; emit(); });
    } else if (p.enum) {
      input = document.createElement("select");
      input.innerHTML = (required.has(key) ? "" : '<option value="">' + (p.default != null ? esc(words.label(p.default)) + " (default)" : "Not set") + "</option>") +
        p.enum.map((e) => '<option value="' + esc(e) + '"' + (cur === e ? " selected" : "") + ">" + esc(words.label(e)) + "</option>").join("");
      input.addEventListener("change", () => { value[key] = input.value === "" ? undefined : parseScalar(input.value, p); emit(); });
    } else if (p.type === "boolean") {
      input = document.createElement("select");
      input.innerHTML = '<option value="">' + (p.default != null ? (p.default ? "Yes" : "No") + " (default)" : "Not set") + '</option><option value="true"' +
        (cur === true ? " selected" : "") + '>Yes</option><option value="false"' + (cur === false ? " selected" : "") + ">No</option>";
      input.addEventListener("change", () => { value[key] = input.value === "" ? undefined : input.value === "true"; emit(); });
    } else if (p.type === "array" && (!p.items || p.items.type === "string" || p.items.type === "integer")) {
      input = document.createElement("input");
      input.type = "text";
      input.value = Array.isArray(cur) ? cur.join(", ") : cur == null ? "" : String(cur);
      input.placeholder = "Separated by commas";
      input.addEventListener("input", () => {
        const parts = input.value.split(",").map((x) => x.trim()).filter(Boolean);
        value[key] = parts.length ? parts.map((x) => (p.items && p.items.type === "integer" ? Number(x) : x)) : undefined;
        emit();
      });
    } else if (p.type === "array" || p.type === "object" || (!p.type && cur && typeof cur === "object")) {
      input = document.createElement("textarea");
      input.rows = 3;
      input.className = "mono";
      input.spellcheck = false;
      yamlMod().then((m) => { input.value = cur == null ? "" : m.yamlStringify(cur).trimEnd(); });
      input.addEventListener("input", debounce(async () => {
        const m = await yamlMod();
        try {
          value[key] = input.value.trim() ? m.yamlParse(input.value) : undefined;
          field.classList.remove("is-invalid");
          emit();
        } catch (_e) { field.classList.add("is-invalid"); }
      }, 300));
    } else {
      input = document.createElement(key === "expr" ? "textarea" : "input");
      if (key === "expr") { input.rows = 2; input.className = "mono"; input.spellcheck = false; }
      else input.type = p.type === "integer" || p.type === "number" ? "number" : "text";
      input.value = cur == null ? "" : String(cur);
      if (p.default != null) input.placeholder = p.default + " (default)";
      input.addEventListener("input", () => { value[key] = parseScalar(input.value, p); emit(); });
    }
    field = kitField(words.label(key), input, {
      help: p.description, required: required.has(key),
      wide: p.type === "array" || p.type === "object" || key === "expr",
    });
    if (key === "expr" && opts.exprCheck) {
      const msg = document.createElement("p");
      msg.className = "pg-field-error";
      field.appendChild(msg);
      const check = debounce(() => opts.exprCheck(input.value, msg, field), 400);
      input.addEventListener("input", check);
      if (input.value) check();
    }
    wrap.appendChild(field);
  }
  if (extra.length) {
    const ta = document.createElement("textarea");
    const field = kitField("Other settings", ta, { wide: true, help: "Settings this form does not know, as YAML." });
    ta.rows = 4; ta.className = "mono"; ta.spellcheck = false;
    yamlMod().then((m) => { ta.value = m.yamlStringify(Object.fromEntries(extra.map((k) => [k, value[k]]))).trimEnd(); });
    ta.addEventListener("input", debounce(async () => {
      const m = await yamlMod();
      try {
        const obj = ta.value.trim() ? m.yamlParse(ta.value) : {};
        for (const k of extra) delete value[k];
        Object.assign(value, obj || {});
        field.classList.remove("is-invalid");
        emit();
      } catch (_e) { field.classList.add("is-invalid"); }
    }, 300));
    wrap.appendChild(field);
  }
  return wrap;
}

/* Expression check through the validator (derive_column / filter_expr). */
async function checkExpr(op, column, text, msg, field) {
  if (!text.trim()) { msg.textContent = ""; return; }
  const doc = "v: 1\nsteps:\n  - op: " + op + "\n" + (op === "derive_column" ? "    column: " + JSON.stringify(column || "X") + "\n" : "") +
    "    expr: " + JSON.stringify(text) + "\n";
  try {
    const r = await api("POST", "/pipeline-packages/" + enc(PIPELINE || "_") + "/builder:validate", { doc_type: "transform", raw_text: doc });
    const errs = (r.errors || []).filter((e) => /expr/.test(e.path || e.message));
    field.classList.toggle("is-invalid", errs.length > 0);
    msg.textContent = errs.map((e) => e.message.replace(/^.*?: /, "")).join("; ");
  } catch (_e) { msg.textContent = ""; }
}

/* ------------------------------------------------------ step list editor */

/* The three buttons of a step: a clone of the page's own (_spec_editor.html). */
function stepTools() {
  return $("template[data-step-tools]").content.firstElementChild.cloneNode(true);
}

/*
 * A list of ``{op, ...params}`` steps with add / reorder / remove. ``ops``
 * is the catalogue ``[{name, summary, params_schema, category?}]``;
 * ``opts.start(op)`` is what a new step starts with.
 */
function stepsEditor(steps, ops, onChange, opts = {}) {
  // Freeze the column-picker table for every later redraw of this list.
  const pickTable = opts.table != null ? opts.table : pickContext.table;
  const box = document.createElement("div");
  const list = document.createElement("ol");
  list.className = "pb-steps";
  box.appendChild(list);
  const byName = Object.fromEntries(ops.map((o) => [o.name, o]));
  const optionsOf = (picked) => {
    const kinds = {};
    for (const o of ops) (kinds[o.category || ""] = kinds[o.category || ""] || []).push(o);
    // A new step is chosen by what it does; a chosen one says that beside it.
    const text = (o) => (picked === undefined && o.summary ? o.name + ": " + o.summary : o.name);
    const options = (os) => os.map((o) => '<option value="' + esc(o.name) + '"' + (o.name === picked ? " selected" : "") + ">" + esc(text(o)) + "</option>").join("");
    return Object.entries(kinds).map(([kind, os]) => (kind ? '<optgroup label="' + esc(words.label(kind)) + '">' + options(os) + "</optgroup>" : options(os))).join("");
  };
  const state = (steps || []).map((s) => ({ ...s }));
  const emit = () => onChange(state.map((s) => ({ ...s })));
  const draw = () => {
    list.replaceChildren();
    state.forEach((step, i) => {
      const li = document.createElement("li");
      li.className = "card card--lite pb-step";
      const head = document.createElement("div");
      head.className = "pb-step-head";
      head.innerHTML = '<span class="pb-step-n" aria-hidden="true">' + (i + 1) + "</span>";
      const sel = document.createElement("select");
      sel.setAttribute("aria-label", "Operation of step " + (i + 1));
      sel.innerHTML = optionsOf(step.op) +
        (byName[step.op] ? "" : '<option value="' + esc(step.op) + '" selected>' + esc(step.op) + " (unknown)</option>");
      sel.addEventListener("change", () => { state[i] = { op: sel.value }; emit(); draw(); });
      head.appendChild(sel);
      const sum = document.createElement("span");
      sum.className = "pb-step-summary";
      const meta = byName[step.op];
      sum.textContent = meta ? meta.summary : "";
      head.appendChild(sum);
      const tools = stepTools();
      const on = (name, fn, disabled) => {
        const b = $("[data-step-" + name + "]", tools);
        b.disabled = !!disabled;
        b.addEventListener("click", fn);
      };
      on("up", () => { [state[i - 1], state[i]] = [state[i], state[i - 1]]; emit(); draw(); }, i === 0);
      on("down", () => { [state[i + 1], state[i]] = [state[i], state[i + 1]]; emit(); draw(); }, i === state.length - 1);
      on("remove", () => { state.splice(i, 1); emit(); draw(); });
      head.appendChild(tools);
      li.appendChild(head);
      const params = Object.fromEntries(Object.entries(step).filter(([k]) => k !== "op"));
      pickContext.table = pickTable;
      li.appendChild(paramsForm(meta ? meta.params_schema : { type: "object", additionalProperties: true }, params, (p) => {
        state[i] = { op: step.op, ...p };
        emit();
      }, {
        exprCheck: (step.op === "derive_column" || step.op === "filter_expr")
          ? (text, msg, field) => checkExpr(step.op, state[i].column, text, msg, field) : null,
      }));
      list.appendChild(li);
    });
    if (!state.length) {
      const li = document.createElement("li");
      li.className = "pg-none";
      li.textContent = opts.emptyText || "No steps yet.";
      list.appendChild(li);
    }
  };
  const add = document.createElement("div");
  add.className = "pb-add";
  const addSel = document.createElement("select");
  addSel.setAttribute("aria-label", "Add a step");
  addSel.innerHTML = '<option value="">Add a step…</option>' + optionsOf();
  addSel.addEventListener("change", () => {
    if (!addSel.value) return;
    state.push({ op: addSel.value, ...(opts.start ? opts.start(byName[addSel.value]) : {}) });
    addSel.value = "";
    emit(); draw();
  });
  add.appendChild(addSel);
  box.appendChild(add);
  draw();
  return box;
}

/* -------------------------------------------------- document definitions */

/*
 * Each doc type: load(ref) → {text, path, readonly?, deletable?},
 * save(ref, text, data), del?(ref), form(data, onChange, ref) → Node,
 * validateType for the live lint, blank(ref) → initial data.
 */
const DOCS = {
  transform: {
    icon: "zap",
    async load(ref) {
      const d = ref.scope === "pipeline"
        ? await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/transforms/" + enc(ref.name))
        : await api("GET", "/transform-library/" + enc(ref.name));
      return { text: d.raw_text, path: d.path, readonly: d.scope === "shipped", deletable: d.scope !== "shipped", scope: d.scope };
    },
    async save(ref, text) {
      return ref.scope === "pipeline"
        ? api("PUT", "/pipeline-packages/" + enc(PIPELINE) + "/transforms/" + enc(ref.name), { raw_text: text })
        : api("PUT", "/transform-library/" + enc(ref.name), { raw_text: text });
    },
    async del(ref) {
      return ref.scope === "pipeline"
        ? api("DELETE", "/pipeline-packages/" + enc(PIPELINE) + "/transforms/" + enc(ref.name))
        : api("DELETE", "/transform-library/" + enc(ref.name));
    },
    blank() { return { v: 1, description: "", steps: [] }; },
    async form(data, onChange) {
      const ops = await catalogue("transforms");
      const box = document.createElement("div");
      const about = document.createElement("div");
      about.className = "pg-fields";
      const di = document.createElement("input");
      di.type = "text"; di.value = data.description || "";
      di.addEventListener("input", () => { data.description = di.value || undefined; onChange(data); });
      about.appendChild(kitField("Description", di, { wide: true }));
      const on = document.createElement("p");
      on.className = "pg-check";
      on.innerHTML = '<label><input type="checkbox"' + (data.enabled === false ? "" : " checked") + "> Use this transform when a pipeline runs</label>";
      on.querySelector("input").addEventListener("change", (e) => { data.enabled = e.target.checked ? undefined : false; onChange(data); });
      const steps = kitGroup("Steps");
      steps.appendChild(stepsEditor(data.steps || [], ops, (list) => { data.steps = list; onChange(data); }));
      box.append(about, on, steps);
      return box;
    },
    validateType: "transform",
  },

  assignments: {
    icon: "zap",
    async load() {
      const d = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/transform-assignments");
      return { text: d.raw_text, path: d.path };
    },
    save(_ref, text) { return api("PUT", "/pipeline-packages/" + enc(PIPELINE) + "/transform-assignments", { raw_text: text }); },
    blank() { return { v: 1, tables: {} }; },
    async form(data, onChange, ref) {
      const [lib, priv, ops] = await Promise.all([
        catalogue("library"),
        api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/transforms"),
        catalogue("transforms"),
      ]);
      const chains = [...priv.map((c) => ({ ...c, scope: "pipeline" })), ...lib];
      const whose = { pipeline: "of this package", user: "yours", shipped: "shipped" };
      const chainOptions = (picked) => chains.map((c) => '<option value="' + esc(c.name) + '"' + (c.name === picked ? " selected" : "") + ">" +
        esc(c.name) + " (" + esc(whose[c.scope] || c.scope) + ")</option>").join("");
      data.tables = data.tables || {};
      const box = document.createElement("div");
      const drawTable = (t) => {
        const sec = kitGroup(t === "*" ? "Every table" : t);
        pickContext.table = t === "*" ? "" : t;
        const entries = data.tables[t] || [];
        const list = document.createElement("ol");
        list.className = "pb-steps";
        entries.forEach((e, i) => {
          const li = document.createElement("li");
          li.className = "card card--lite pb-step";
          const head = document.createElement("div");
          head.className = "pb-step-head";
          head.innerHTML = '<span class="pb-step-n" aria-hidden="true">' + (i + 1) + "</span>";
          if (e.spec !== undefined) {
            const sel = document.createElement("select");
            sel.setAttribute("aria-label", "Transform " + (i + 1));
            sel.innerHTML = chainOptions(e.spec) + (chains.some((c) => c.name === e.spec) ? "" : '<option selected value="' + esc(e.spec) + '">' + esc(e.spec) + " (missing)</option>");
            sel.addEventListener("change", () => { entries[i] = { spec: sel.value }; onChange(data); });
            head.appendChild(sel);
            const link = document.createElement("a");
            link.href = "/transforms?name=" + enc(e.spec);
            link.textContent = "Open it";
            head.appendChild(link);
          } else {
            head.insertAdjacentHTML("beforeend", '<span class="pb-step-summary">Steps written here</span>');
          }
          const tools = stepTools();
          for (const name of ["up", "down"]) $("[data-step-" + name + "]", tools).remove();
          $("[data-step-remove]", tools).addEventListener("click", () => {
            entries.splice(i, 1);
            if (!entries.length) delete data.tables[t]; else data.tables[t] = entries;
            onChange(data); redraw();
          });
          head.appendChild(tools);
          li.appendChild(head);
          if (e.steps !== undefined) {
            li.appendChild(stepsEditor(e.steps, ops, (steps) => { entries[i] = { steps }; onChange(data); }));
          }
          list.appendChild(li);
        });
        sec.appendChild(list);
        const add = document.createElement("div");
        add.className = "pb-add";
        add.innerHTML = '<select aria-label="Add a transform"><option value="">Add a transform…</option>' +
          chainOptions() + '<option value="__inline__">Write the steps here</option></select>';
        add.querySelector("select").addEventListener("change", (ev) => {
          const v = ev.target.value;
          if (!v) return;
          data.tables[t] = [...(data.tables[t] || []), v === "__inline__" ? { steps: [] } : { spec: v }];
          onChange(data); redraw();
        });
        sec.appendChild(add);
        return sec;
      };
      const redraw = () => {
        box.replaceChildren();
        const keys = ref && ref.table ? [ref.table] : Object.keys(data.tables);
        if (!keys.length) box.appendChild(quiet("No table uses a transform yet."));
        for (const t of keys) box.appendChild(drawTable(t));
        if (!(ref && ref.table)) {
          const add = document.createElement("div");
          add.className = "pb-add";
          const opts = ['<option value="">Add a table…</option>', '<option value="*">Every table</option>',
            ...(window.__pbTables || []).filter((x) => !data.tables[x]).map((x) => '<option value="' + esc(x) + '">' + esc(x) + "</option>")];
          add.innerHTML = '<select aria-label="Add a table">' + opts.join("") + "</select>";
          add.querySelector("select").addEventListener("change", (ev) => {
            if (!ev.target.value) return;
            data.tables[ev.target.value] = data.tables[ev.target.value] || [];
            redraw();
          });
          box.appendChild(add);
        }
      };
      redraw();
      return box;
    },
    validateType: "assignments",
  },

  fixers: {
    icon: "shield-check",
    async load() {
      const d = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/fixers");
      const legacy = root.dataset.profile === "legacy_ovid";
      return {
        text: d.raw_text, path: d.path, readonly: legacy,
        note: legacy ? "This package runs the fixers of the old Ovid; it has no fix chains of its own."
          : d.source === "python" ? "Read from fixer_configs.py. Saving writes fixer_configs.yaml, which is used from then on." : d.error,
      };
    },
    save(_ref, text) { return api("PUT", "/pipeline-packages/" + enc(PIPELINE) + "/fixers", { raw_text: text }); },
    blank() { return { v: 1, fixer_chains: {}, multi_table_fixes: [] }; },
    async form(data, onChange, ref) {
      const cdm = root.dataset.cdm || "";
      const fixers = await api("GET", "/fixers" + (cdm ? "?cdm=" + enc(cdm) : ""));
      const ops = fixers.map((f) => {
        const props = {};
        const pos = Object.entries(f.aliases || {});
        for (const [alias, slot] of pos) props[alias] = { type: "string", description: "Stored as " + slot + "." };
        if (!pos.length) { props.src1 = { type: "string" }; props.src2 = { type: "string" }; }
        props.version = { type: "string" };
        return { name: f.name, summary: f.summary, category: f.scope, params_schema: { type: "object", properties: props } };
      });
      // Store fix entries as {op: fix} for the step editor, convert back.
      data.fixer_chains = data.fixer_chains || {};
      const toSteps = (entries) => (entries || []).map((e) => {
        const { fix, ...rest } = e;
        const meta = fixers.find((f) => f.name === fix);
        const out = { op: fix };
        const back = meta ? Object.fromEntries(Object.entries(meta.aliases || {}).map(([a, s]) => [s, a])) : {};
        for (const [k, v] of Object.entries(rest)) out[back[k] || k] = v;
        return out;
      });
      const fromSteps = (steps) => steps.map(({ op, ...rest }) => ({ fix: op, ...rest }));
      const box = document.createElement("div");
      const keys = ref && ref.table ? [ref.table] : Object.keys(data.fixer_chains);
      for (const t of keys) {
        const sec = kitGroup(t);
        pickContext.table = t;
        sec.appendChild(stepsEditor(toSteps(data.fixer_chains[t]), ops, (steps) => {
          if (steps.length) data.fixer_chains[t] = fromSteps(steps); else delete data.fixer_chains[t];
          onChange(data);
        }, { emptyText: "No fixes for this table." }));
        box.appendChild(sec);
      }
      if (!(ref && ref.table)) {
        const sec = kitGroup("Fixes across tables, after every table");
        sec.appendChild(stepsEditor(toSteps(data.multi_table_fixes), ops, (steps) => {
          data.multi_table_fixes = fromSteps(steps); onChange(data);
        }, { emptyText: "None yet." }));
        box.appendChild(sec);
      }
      return box;
    },
    validateType: "fixers",
  },

  mapper: {
    icon: "layers",
    async load(ref) {
      try {
        const d = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/mappers/" + enc(ref.table));
        return { text: d.raw_text, path: d.path, readonly: d.source_kind !== "yaml", deletable: d.source_kind === "yaml" };
      } catch (err) {
        if (err.status !== 404) throw err;
        const t = window.__pbInspect && window.__pbInspect.tables.find((x) => x.name === ref.table);
        const note = t && t.mapper === "cdm_default" ? "This table uses the CDM's own mapper. Saving creates one for this package that replaces it."
          : t && t.mapper === "legacy_class" ? "This table uses a mapper written in Python. Saving this one replaces it." : "No mapper yet: the rows pass through as they are.";
        return { text: "v: 1\ntable: " + ref.table + "\nops: []\n", path: "mappers/" + ref.table + ".yaml", isNew: true, note };
      }
    },
    save(ref, text) { return api("PUT", "/pipeline-packages/" + enc(PIPELINE) + "/mappers/" + enc(ref.table), { raw_text: text }); },
    del(ref) { return api("DELETE", "/pipeline-packages/" + enc(PIPELINE) + "/mappers/" + enc(ref.table)); },
    async form(data, onChange) {
      const ops = await catalogue("mapper_ops");
      if (data.class) {
        const p = quiet("");
        p.innerHTML = "This mapper is the Python class <code>" + esc(data.class) + "</code>. Change it in the YAML.";
        return p;
      }
      return stepsEditor(data.ops || [], ops, (steps) => { data.ops = steps; onChange(data); });
    },
    validateType: "mapper",
  },

  formatter: {
    icon: "table",
    async load(ref) {
      try {
        const d = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/formatters/" + enc(ref.table));
        const generated = /Do not hand-edit|ovid2: legacy-port/.test(d.raw_text || "");
        return { text: d.raw_text, path: d.path, readonly: d.source_kind !== "yaml" || generated,
          deletable: d.source_kind === "yaml" && !generated,
          note: generated ? "This file is generated from the old Ovid, so it cannot be edited here." : "" };
      } catch (err) {
        if (err.status !== 404) throw err;
        const t = window.__pbInspect && window.__pbInspect.tables.find((x) => x.name === ref.table);
        if (t && t.formatter === "custom") {
          const rel = "formatters_custom/" + ref.table + "_formatter.py";
          const f = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/file?relative_path=" + enc(rel));
          return { text: f.content, path: f.absolute_path || rel, readonly: true, code: true,
            note: "This formatter is written in Python, so it cannot be edited here." };
        }
        return { text: "v: 1\nformatter: " + ref.table + "\nadapter: source_passthrough\ninput_file_name: \"*" + ref.table + "*\"\n",
          path: "formatters/" + ref.table + ".yaml", isNew: true, note: "No formatter yet: a run skips this table until you save one." };
      }
    },
    save(ref, text) { return api("PUT", "/pipeline-packages/" + enc(PIPELINE) + "/formatters/" + enc(ref.table), { raw_text: text }); },
    del(ref) { return api("DELETE", "/pipeline-packages/" + enc(PIPELINE) + "/formatters/" + enc(ref.table)); },
    async form(data, onChange, ref) {
      const box = document.createElement("div");
      box.className = "pb-form";  // the fields, then the columns
      const schema = {
        type: "object",
        required: ["adapter"],
        properties: {
          // Served from formatter_spec.v1.json via the inspection (no JS copy to drift).
          adapter: { type: "string", enum: (window.__pbInspect && window.__pbInspect.formatter_adapters) || ["source_passthrough", "custom"] },
          input_file_name: { type: "string", description: "Glob of the primary source file(s) in the input address." },
          auxiliary_tables: { type: "array", items: { type: "string" }, description: "Tables registered as views before this formatter runs." },
          class: { type: "string", description: "Dotted class path (adapter: custom)." },
          enabled: { type: "boolean", default: true },
        },
      };
      const head = Object.fromEntries(Object.entries(data).filter(([k]) => k in schema.properties));
      box.appendChild(paramsForm(schema, head, (p) => {
        for (const k of Object.keys(schema.properties)) delete data[k];
        Object.assign(data, p);
        onChange(data);
      }));
      // Projections: OUT_COL → SQL expression, as a key/value grid.
      if (data.adapter !== "custom" && data.adapter !== "union_of_specs") {
        const sec = kitGroup("Columns");
        const grid = document.createElement("div");
        grid.className = "pb-kv";
        const proj = { ...(data.projections || {}) };
        const draw = () => {
          grid.innerHTML = '<span class="pg-field-label">Output column</span><span class="pg-field-label">SQL expression</span><span></span>';
          // UI rule U2: an output column is one of the CDM table's columns.
          const cols = (inspectTable(ref && ref.table) || {}).columns || [];
          for (const [k, v] of Object.entries(proj)) {
            let ki;
            if (cols.length) {
              ki = document.createElement("select");
              ki.innerHTML = [...cols, ...(cols.includes(k) ? [] : [k])].map((c) =>
                '<option value="' + esc(c) + '"' + (c === k ? " selected" : "") + ">" + esc(c) + (cols.includes(c) ? "" : " (not in CDM)") + "</option>").join("");
            } else { ki = document.createElement("input"); ki.type = "text"; ki.value = k; }
            ki.className = "mono"; ki.setAttribute("aria-label", "Output column");
            const vi = document.createElement("input"); vi.type = "text"; vi.value = v; vi.className = "mono"; vi.setAttribute("aria-label", "SQL expression for " + k);
            const rm = $("[data-step-remove]", stepTools());
            let key = k;
            ki.addEventListener("change", () => { const val = proj[key]; delete proj[key]; key = ki.value.toUpperCase(); proj[key] = val; data.projections = { ...proj }; onChange(data); draw(); });
            vi.addEventListener("input", () => { proj[key] = vi.value; data.projections = { ...proj }; onChange(data); });
            rm.addEventListener("click", () => { delete proj[key]; data.projections = { ...proj }; onChange(data); draw(); });
            grid.append(ki, vi, rm);
          }
          const add = document.createElement("button");
          add.type = "button"; add.className = "button small"; add.textContent = "Add a column";
          add.setAttribute("data-assistant-control", "off");
          add.addEventListener("click", () => {
            const free = cols.find((c) => !(c in proj));
            let n = free || "NEW_COLUMN", i = 1;
            while (proj[n]) n = "NEW_COLUMN_" + i++;
            proj[n] = ""; draw();
          });
          grid.append(add);
        };
        draw();
        sec.appendChild(grid);
        box.appendChild(sec);
      }
      const more = Object.keys(data).filter((k) => !["v", "formatter", "projections", ...Object.keys(schema.properties)].includes(k));
      if (more.length) {
        // Status (which keys this form cannot edit) + a "?" for the why.
        const n = quiet("");
        n.innerHTML = "Also set, in the YAML: <code>" + more.map(esc).join("</code>, <code>") + "</code>";
        box.appendChild(n);
      }
      return box;
    },
    validateType: "formatter",
  },

  settings: {
    icon: "sliders",
    async load() {
      const d = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/settings");
      return { settings: d, path: d.path, formOnly: true };
    },
    async form(_data, onChange, _ref, loaded) {
      const box = document.createElement("div");
      const groups = {};
      for (const c of loaded.settings.constants) (groups[c.category] = groups[c.category] || []).push(c);
      const changes = {};
      const names = { cdm: "CDM", harvest: "Network and datamart", warehouse: "Warehouse", datavant: "Datavant", omop_source: "OMOP source", other: "Other settings" };
      for (const [cat, rows] of Object.entries(groups)) {
        const group = kitGroup(names[cat] || words.label(cat));
        const fields = document.createElement("div");
        fields.className = "pg-fields";
        for (const c of rows) {
          let input;
          if (c.choices && c.choices.length) {
            input = document.createElement("select");
            input.innerHTML = c.choices.map((x) => '<option value="' + esc(x) + '"' + (x === c.value ? " selected" : "") + ">" + esc(words.label(x)) + "</option>").join("");
          } else if (c.type === "bool") {
            input = document.createElement("select");
            input.innerHTML = '<option value="true"' + (c.value ? " selected" : "") + '>Yes</option><option value="false"' + (!c.value ? " selected" : "") + ">No</option>";
          } else {
            input = document.createElement("input");
            input.type = c.type === "int" || c.type === "float" ? "number" : "text";
            input.value = c.value == null ? "" : (typeof c.value === "object" ? JSON.stringify(c.value) : String(c.value));
          }
          input.disabled = !c.editable || !CAN_WRITE;
          const handler = () => {
            const v = c.type === "bool" ? input.value === "true" : input.value;
            if (String(v) === String(c.value)) delete changes[c.key]; else changes[c.key] = v;
            onChange(changes);
          };
          input.addEventListener("input", handler);
          input.addEventListener("change", handler);
          const why = c.must_match ? c.must_match + "."
            : !c.editable ? (c.alias_of ? "Follows " + c.alias_of + "." : "Worked out by the package's code.") : "";
          fields.appendChild(kitField(c.label || words.label(c.key), input, { help: [why, "Stored as " + c.key + "."].filter(Boolean).join(" ") }));
        }
        group.appendChild(fields);
        box.appendChild(group);
      }
      return box;
    },
    async saveForm(changes) {
      return api("PATCH", "/pipeline-packages/" + enc(PIPELINE) + "/settings", { values: changes });
    },
  },
};

/* ------------------------------------------------------------- editor */

/* The parts of templates/_spec_editor.html inside ``panel``. A page of its
 * own (one transform) has its name in its title and Cancel in its save bar,
 * so the title, the path, "Undo changes" and "Delete" may be missing. */
class Editor {
  constructor(panel) {
    this.panel = panel;
    this.title = $("[data-editor-title]", panel);
    this.pathEl = $("[data-editor-path]", panel);
    this.tabs = $("[data-editor-tabs]", panel);
    this.body = $("[data-editor-body]", panel);
    this.yamlPane = $('[data-pane="yaml"]', panel);
    this.textarea = $("[data-yaml-source]", panel);
    this.errors = $("[data-editor-errors]", panel);
    this.actions = $("[data-editor-actions]", panel);
    this.status = $("[data-editor-status]", panel);
    this.saveBtn = $("[data-editor-save]", panel);
    this.delBtn = $("[data-editor-delete]", panel);
    this.revertBtn = $("[data-editor-revert]", panel);
    this.cm = null;
    this.tab = "form";
    this.tabs.addEventListener("click", (e) => {
      const b = e.target.closest("[data-tab]");
      if (b && !b.disabled) this.showTab(b.dataset.tab);
    });
    if (this.saveBtn && this.saveBtn.type === "button") this.saveBtn.addEventListener("click", () => this.save());
    if (this.revertBtn) this.revertBtn.addEventListener("click", () => this.open(this.type, this.ref, { force: true }));
    if (this.delBtn) this.delBtn.addEventListener("click", () => this.remove());
    window.addEventListener("beforeunload", (e) => { if (this.dirty) { e.preventDefault(); e.returnValue = ""; } });
  }

  setStatus(text, cls) {
    if (!this.status) return;
    this.status.textContent = text || "";
    this.status.className = "pg-status" + (cls ? " " + cls : "");
  }

  showErrors(list) {
    if (!list || !list.length) { this.errors.hidden = true; this.errors.replaceChildren(); return; }
    this.errors.hidden = false;
    this.errors.innerHTML = list.map((e) => "<li>" + esc(typeof e === "string" ? e : e.message) + "</li>").join("");
  }

  async ensureCm() {
    if (this.cm) return this.cm;
    const m = await yamlMod();
    this.cm = m.mountYamlEditor(this.textarea, {
      validate: async (text) => {
        if (!this.def || !this.def.validateType) return [];
        const r = await api("POST", "/pipeline-packages/" + enc(PIPELINE || "_") + "/builder:validate",
          { doc_type: this.def.validateType, raw_text: text });
        return (r.errors || []).map((e) => ({ path: e.path, message: e.message }));
      },
      onChange: (text) => this.fromYaml(text),
    });
    return this.cm;
  }

  async open(type, ref, opts = {}) {
    if (this.dirty && !opts.force && !window.confirm("Discard unsaved changes?")) return false;
    this.type = type;
    this.ref = ref || {};
    this.def = DOCS[type];
    this.dirty = false;
    this.commentsLost = false;
    this.showErrors([]);
    this.setStatus("Loading…");
    if (this.title) this.title.textContent = ref && ref.label ? ref.label : type;
    this.tabs.hidden = false;
    if (this.actions) this.actions.hidden = false;
    let loaded;
    try {
      loaded = opts.loaded || await this.def.load(this.ref);
    } catch (err) {
      this.body.innerHTML = '<p class="flash error">' + esc(err.message) + "</p>";
      this.setStatus("");
      return true;
    }
    this.loaded = loaded;
    this.readonly = !!loaded.readonly || !CAN_WRITE;
    if (this.pathEl) this.pathEl.textContent = loaded.path || "";
    if (this.delBtn) this.delBtn.hidden = !(loaded.deletable && CAN_WRITE && this.def.del);
    if (this.saveBtn) { this.saveBtn.disabled = this.readonly; this.saveBtn.hidden = !!loaded.readonly; }
    if (this.revertBtn) this.revertBtn.hidden = !!loaded.readonly;
    $('[data-tab="yaml"]', this.tabs).disabled = !!loaded.formOnly;
    $('[data-tab="form"]', this.tabs).disabled = !!loaded.code;
    if (loaded.formOnly) {
      this.data = {};
      this.yamlPane.hidden = true;
      await this.renderForm();
      this.showTab("form");
    } else {
      const m = await yamlMod();
      await this.ensureCm();
      this.cm.setValue(loaded.text || "");
      this.hasComments = /(^|\s)#/.test(loaded.text || "");
      try { this.data = m.yamlParse(loaded.text || "") || (this.def.blank ? this.def.blank(this.ref) : {}); } catch (_e) { this.data = null; }
      this.cm.view.dispatch({});  // trigger lint
      await this.renderForm();
      this.showTab(loaded.code || !this.data ? "yaml" : opts.tab || this.tab || "form");
    }
    const notes = [loaded.note, this.readonly && !loaded.readonly ? "You may look at this, not change it." : ""].filter(Boolean);
    this.setStatus(notes.join(" "), "");
    return true;
  }

  showTab(tab) {
    this.tab = tab;
    for (const b of $$("[data-tab]", this.tabs)) b.setAttribute("aria-selected", b.dataset.tab === tab ? "true" : "false");
    this.body.hidden = tab !== "form";
    this.yamlPane.hidden = tab !== "yaml" || !!(this.loaded && this.loaded.formOnly);
    if (tab === "form" && this.data && this.formStale) this.renderForm();
    if (tab === "yaml" && this.cm) this.cm.view.requestMeasure();
  }

  async renderForm() {
    this.formStale = false;
    if (!this.def.form) { this.body.innerHTML = ""; return; }
    if (this.data == null) {
      this.body.replaceChildren(quiet("The YAML has a syntax error. Fix it there first."));
      return;
    }
    // Column pickers resolve against the table this spec belongs to.
    pickContext.table = (this.ref && this.ref.table) || (this.data && (this.data.table || this.data.formatter)) || "";
    const node = await this.def.form(this.data, (d) => this.fromForm(d), this.ref, this.loaded);
    if (this.readonly) $$("input, select, textarea, button", node).forEach((n) => { n.disabled = true; });
    this.body.replaceChildren(node);
  }

  async fromForm(data) {
    if (this.readonly) return;
    this.dirty = true;
    if (this.loaded.formOnly) {
      this.formChanges = data;
      this.setStatus(Object.keys(data).length ? words.plural(Object.keys(data).length, "change") + " not saved" : "", "");
      return;
    }
    this.data = data;
    const m = await yamlMod();
    const text = m.yamlStringify(data, { lineWidth: 0 });
    this.cm.setValue(text);
    if (this.hasComments && !this.commentsLost) {
      this.commentsLost = true;
      this.setStatus("Not saved yet. Saving from the form drops the comments in the YAML.", "is-err");
    } else this.setStatus("Not saved yet", "");
  }

  async fromYaml(text) {
    this.dirty = true;
    const m = await yamlMod();
    try {
      this.data = m.yamlParse(text);
      this.formStale = true;
      if (this.tab === "form") this.renderForm();
      this.setStatus("Not saved yet", "");
    } catch (_e) { this.data = null; this.formStale = true; }
  }

  async save() {
    if (this.readonly) return;
    this.saveBtn.disabled = true;
    this.setStatus("Saving…");
    this.showErrors([]);
    try {
      let res = null;
      if (this.loaded.formOnly) res = await this.def.saveForm(this.formChanges || {});
      else res = await this.def.save(this.ref, this.cm.getValue(), this.data);
      this.dirty = false;
      if (this.onSaved) { this.onSaved(res); return; }
      document.dispatchEvent(new CustomEvent("ovid2:spec-saved", { detail: { type: this.type, ref: this.ref } }));
      if (this.loaded.formOnly || this.loaded.isNew) await this.open(this.type, this.ref, { force: true, tab: this.tab });
      this.setStatus("Saved", "is-ok");
    } catch (err) {
      this.setStatus("Not saved", "is-err");
      this.showErrors(String(err.message).split("; "));
    } finally {
      this.saveBtn.disabled = this.readonly;
    }
  }

  async remove() {
    if (!this.def.del || !window.confirm("Delete " + (this.ref.label || this.type) + "?")) return;
    try {
      await this.def.del(this.ref);
      this.dirty = false;
      this.setStatus("Deleted", "is-ok");
      document.dispatchEvent(new CustomEvent("ovid2:spec-saved", { detail: { type: this.type, ref: this.ref, deleted: true } }));
    } catch (err) {
      this.setStatus("Not deleted", "is-err");
      this.showErrors([err.message]);
    }
  }
}

/* ------------------------------------------------------- package builder */

/* The document behind a box of the flow, where the name differs. */
const STAGE_DOCS = { transform: "assignments" };

async function bootPipeline() {
  let ins = JSON.parse($("#pb-inspection").textContent);
  window.__pbInspect = ins;
  window.__pbTables = ins.tables.map((t) => t.name);
  const editor = new Editor($("#pb-editor-panel"));
  const flow = $("[data-table-flow]");
  let currentTable = "";

  /* What the fact boxes say changes with every save. */
  const drawFacts = () => {
    const s = ins.summary;
    const say = (name, text) => { $("[data-stat-" + name + "] dd").textContent = text; };
    say("transforms", words.plural(s.with_transforms, "table"));
    say("fixes", words.plural(s.with_fixers, "table"));
    say("checks", [s.errors ? words.plural(s.errors, "problem") : "", s.warnings ? s.warnings + " to check" : ""]
      .filter(Boolean).join(", ") || "All match");
  };

  const refresh = async () => {
    ins = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/inspect");
    window.__pbInspect = ins;
    for (const t of ins.tables) {
      const item = $('[data-table="' + CSS.escape(t.name) + '"]');
      if (!item) continue;
      const dots = $$(".pb-tree-dots i", item);
      [t.formatter, t.transforms.length, t.mapper, t.fixers.length].forEach((on, i) => dots[i].className = on ? "on" : "");
      item.classList.toggle("is-unconfigured", !t.configured);
    }
    drawFacts();
    if (currentTable) drawFlow(currentTable);
  };

  const drawFlow = (name) => {
    const t = ins.tables.find((x) => x.name === name);
    if (!t) return;
    flow.hidden = false;
    // ``open`` is a stage that does nothing yet, as a side chosen later is.
    const box = (stage, value, { open = false, title = "" } = {}) => {
      const node = $('[data-stage="' + stage + '"]', flow);
      $(".pg-box-value", node).textContent = value;
      node.classList.toggle("is-open", open);
      node.title = title;
      if (node.hasAttribute("aria-pressed")) node.setAttribute("aria-pressed", String((STAGE_DOCS[stage] || stage) === editor.type));
    };
    const files = [...t.inputs, ...t.auxiliary_tables];
    box("source", t.inputs[0] ? t.inputs[0] + (files.length > 1 ? " and " + (files.length - 1) + " more" : "") : t.formatter ? "Made by the format" : "None",
      { open: !t.inputs.length && !t.formatter, title: files.join("\n") });
    box("formatter", t.formatter === "yaml" ? words.label(t.adapter) : t.formatter ? "Own code" : "None", { open: !t.formatter });
    box("transform", t.transforms.join(", ") || "None", { open: !t.transforms.length });
    box("mapper", t.mapper === "yaml" ? words.plural(t.mapper_ops.length, "change") : t.mapper === "cdm_default" ? "Default" : t.mapper ? "Own code" : "None",
      { open: !t.mapper, title: t.mapper === "yaml" ? t.mapper_ops.join("\n") : "" });
    box("fixers", t.fixers.length ? words.plural(t.fixers.length, "fix", "fixes") : "None", { open: !t.fixers.length, title: t.fixers.join("\n") });
    box("output", name, { open: !t.configured, title: t.configured ? "" : "A run skips this table until it has a format" });
  };

  const selectTree = (sel) => {
    $$(".pb-tree-item").forEach((b) => b.classList.remove("is-current"));
    const n = $(sel);
    if (n) n.classList.add("is-current");
  };

  const openTableStage = async (name, stage) => {
    currentTable = name;
    selectTree('[data-table="' + CSS.escape(name) + '"]');
    drawFlow(name);
    const label = { formatter: "Format of ", transform: "Transforms of ", mapper: "Map of ", fixers: "Fixes of " }[stage];
    if (label) await editor.open(STAGE_DOCS[stage] || stage, { table: name, label: label + name });
    drawFlow(name);
    history.replaceState(null, "", "?table=" + enc(name) + "&doc=" + enc(stage));
  };

  const showChecks = () => {
    selectTree('[data-doc="checks"]');
    flow.hidden = true;
    editor.tabs.hidden = true;
    editor.actions.hidden = true;
    editor.yamlPane.hidden = true;
    editor.body.hidden = false;
    editor.title.textContent = "Names that have to match";
    editor.pathEl.textContent = "";
    const order = { error: 0, warn: 1, info: 2, ok: 3 };
    const said = { error: "Problem", warn: "Check this", info: "Not checked", ok: "Matches" };
    const rows = [...ins.bindings].sort((a, b) => order[a.status] - order[b.status]);
    editor.body.innerHTML = '<ul class="nw-bindings">' + rows.map((b) =>
      '<li class="nw-binding is-' + esc(b.status) + '"><span class="nw-binding-dot" role="img" aria-label="' + (said[b.status] || "") + '"></span><span class="nw-binding-body">' +
      '<span class="nw-binding-label">' + esc(b.label) + " <code>" + esc(b.value) + "</code></span>" +
      '<span class="nw-binding-meta">' + esc(b.must_match) + (b.detail ? ". " + esc(b.detail) : "") +
      (b.where ? " (" + esc(b.where) + ")" : "") + "</span></span></li>").join("") + "</ul>";
  };

  const openPrivate = async (name) => {
    if (await editor.open("transform", { scope: "pipeline", name, label: name })) {
      history.replaceState(null, "", "?doc=transforms&name=" + enc(name));
    }
  };

  const showPrivateTransforms = async () => {
    selectTree('[data-doc="transforms"]');
    flow.hidden = true;
    const list = await api("GET", "/pipeline-packages/" + enc(PIPELINE) + "/transforms");
    editor.tabs.hidden = true; editor.actions.hidden = true; editor.yamlPane.hidden = true; editor.body.hidden = false;
    editor.title.textContent = "Transforms of this package";
    editor.pathEl.textContent = "";
    // The page's own row (cards.row), one per transform.
    const row = $("template[data-row=\"transform\"]").content.firstElementChild;
    const rows = document.createElement("ul");
    rows.className = "pg-rows";
    for (const c of list) {
      const li = row.cloneNode(true);
      const name = $(".pg-row-name", li);
      name.textContent = c.name;
      name.href = "?doc=transforms&name=" + enc(c.name);
      name.addEventListener("click", (e) => { e.preventDefault(); openPrivate(c.name); });
      $(".pg-row-sub", li).textContent = c.description || c.ops.join(", ");
      $(".pg-row-meta", li).textContent = words.plural(c.steps, "step");
      rows.appendChild(li);
    }
    editor.body.replaceChildren(list.length ? rows
      : quiet("None yet. A transform of this package replaces the one of the same name under Transforms, for this package only."));
    if (!CAN_WRITE) return;
    const name = document.createElement("input");
    name.type = "text"; name.pattern = "[a-z][a-z0-9_]*"; name.required = true; name.autocomplete = "off"; name.spellcheck = false;
    const form = document.createElement("form");
    form.className = "pb-new";
    form.setAttribute("data-assistant-form", "off");
    const create = document.createElement("button");
    create.type = "submit"; create.className = "button"; create.textContent = "New transform";
    create.setAttribute("data-assistant-control", "off");
    form.append(kitField("Name", name, { help: "Lower-case letters, digits and underscores. It starts with a letter." }), create);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const wanted = name.value.trim();
      editor.open("transform", { scope: "pipeline", name: wanted, label: wanted },
        { loaded: { text: "v: 1\ndescription: \"\"\nsteps:\n  - op: trim\n    columns: []\n", path: "transforms/" + wanted + ".yaml", isNew: true } });
    });
    editor.body.appendChild(form);
  };

  $("#pb-tree").addEventListener("click", async (e) => {
    const t = e.target.closest("[data-table]");
    if (t) {
      // Going through the tables stays at the same stage.
      const row = ins.tables.find((x) => x.name === t.dataset.table);
      const stay = row && row.formatter && { mapper: "mapper", fixers: "fixers", assignments: "transform" }[editor.type];
      await openTableStage(t.dataset.table, stay || "formatter");
      return;
    }
    const d = e.target.closest("[data-doc]");
    if (!d) return;
    currentTable = "";
    const doc = d.dataset.doc;
    history.replaceState(null, "", "?doc=" + enc(doc));
    if (doc === "checks") return showChecks();
    if (doc === "transforms") return showPrivateTransforms();
    selectTree('[data-doc="' + doc + '"]');
    flow.hidden = true;
    const labels = { assignments: "Transforms per table", fixers: "Fixes per table", settings: "Settings" };
    editor.body.hidden = false;
    await editor.open(doc, { label: labels[doc] || doc });
  });
  const filter = $("[data-tree-filter]");
  filter.addEventListener("input", () => {
    const q = filter.value.toLowerCase();
    $$("[data-table]").forEach((b) => { b.hidden = q && !b.dataset.table.includes(q); });
  });
  flow.addEventListener("click", (e) => {
    const stage = e.target.closest("button[data-stage]");
    if (stage && currentTable) openTableStage(currentTable, stage.dataset.stage);
  });
  document.addEventListener("ovid2:spec-saved", () => refresh().catch(() => {}));

  drawFacts();
  const it = root.dataset.initialTable;
  const idoc = root.dataset.initialDoc;
  const named = new URLSearchParams(location.search).get("name");
  if (it) await openTableStage(it, idoc || "formatter");
  else if (idoc === "transforms" && named) { selectTree('[data-doc="transforms"]'); await openPrivate(named); }
  else if (idoc && $('[data-doc="' + CSS.escape(idoc) + '"]')) $('[data-doc="' + CSS.escape(idoc) + '"]').click();
  else showChecks();
}

/* ------------------------------------------- the form of one transform */

const NEW_TRANSFORM = "v: 1\ndescription: \"\"\nsteps:\n  - op: trim\n    columns: []\n";

async function bootTransform() {
  const { name, scope, from } = root.dataset;
  const editor = new Editor(root);
  const typed = $("[data-editor-name]");
  const url = (which) => "/transforms?name=" + enc(which);

  if (name) await editor.open("transform", { scope, name });
  else {
    // A copy leaves out the name it may state: the server takes the new one.
    const text = from ? (await api("GET", "/transform-library/" + enc(from))).raw_text.replace(/^name:.*\n/m, "") : NEW_TRANSFORM;
    await editor.open("transform", { scope: "user", name: "" }, { loaded: { text, isNew: true } });
    editor.onSaved = () => window.location.assign(url(editor.ref.name));
    typed.addEventListener("input", () => editor.showErrors([]));
  }
  $("[data-editor-form]").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (typed) {
      const wanted = typed.value.trim();
      // Saving under a name that exists would replace that transform.
      if ((await catalogue("library")).some((t) => t.name === wanted)) {
        editor.showErrors(["There already is a transform named " + wanted + "."]);
        typed.focus();
        return;
      }
      editor.ref.name = wanted;
    }
    editor.save();
  });
  bootUse(name, editor);
}

/* "Used in": use the transform for tables of a package (UI rule U2: the
 * tables come from the package's data model). */
function bootUse(name, editor) {
  const form = $("[data-use-form]");
  if (!form) return;
  const tablesOf = JSON.parse($("#pipeline-tables").textContent);
  const pick = $("[data-use-package]", form);
  const box = $("[data-use-tables]", form);
  const wrong = $("[data-use-error]", form);
  const say = (text) => { wrong.textContent = text; wrong.hidden = !text; };
  pick.addEventListener("change", () => {
    say("");
    $("[data-use-tables-field]", form).hidden = !pick.value;
    box.innerHTML = [["*", "Every table"], ...(tablesOf[pick.value] || []).map((t) => [t, t])].map(([value, text]) =>
      '<label><input type="checkbox" value="' + esc(value) + '" data-assistant-control="off"> ' + esc(text) + "</label>").join("");
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const tables = $$("input:checked", box).map((i) => i.value);
    if (!tables.length) { say("Choose at least one table."); return; }
    if (editor.dirty) { say("Save the transform first."); return; }
    try {
      await api("POST", "/transform-library/" + enc(name) + "/assign", { pipeline: pick.value, tables });
      window.location.reload();
    } catch (err) { say(err.message); }
  });
}

/* ------------------------------------------------------- embedding API */

/*
 * The pipeline navigator embeds the same editor (one Editor per page) and
 * points it at a package / inspection before each ``open``.
 */
function setContext({ pipeline, canWrite, inspection }) {
  PIPELINE = pipeline || "";
  CAN_WRITE = !!canWrite;
  if (inspection !== undefined) window.__pbInspect = inspection;
}

export { Editor, DOCS, api, setContext, stepsEditor, yamlMod };

if (root) {
  (MODE === "transform" ? bootTransform() : bootPipeline()).catch((err) => {
    const panel = $("[data-editor-body]");
    if (panel) panel.innerHTML = '<p class="flash error">The editor could not start: ' + esc(err.message) + "</p>";
  });
}
