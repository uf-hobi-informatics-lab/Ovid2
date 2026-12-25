/*
 * "Add a transform" in the Navigator: the window of
 * templates/_transform_dialog.html, for one field or a whole table.
 *
 * A transform is declarative: library operations and Spark SQL formulas
 * checked against an allow-list. Python functions are deliberately not
 * supported (adr-pipeline-builder.md). Three ways to say what happens:
 *
 *   computed  a formula for one column (derive_column), checked while it is
 *             typed (POST /expressions:check), with the names of columns and
 *             functions to click.
 *   steps     the step editor of the transform page (spec_builder.js).
 *   library   a transform that exists.
 *
 * One write: POST /pipeline-packages/{p}/udfs:apply (validated by the
 * server; nothing is written on an error). Fires ``ovid2:spec-saved``, like
 * the editor, so the page draws the table again.
 */

import { api, stepsEditor } from "/static/spec_builder.js";

const words = window.Ovid2Words;
const esc = (s) => String(s == null ? "" : s).replace(/[<>&"']/g,
  (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[c]);
const enc = encodeURIComponent;
const NAME_RE = /^[a-z][a-z0-9_]*$/;
const WHOSE = { pipeline: "of this package", user: "yours", shipped: "shipped" };

/* The operations for one column; row filters and reshapes belong on the
 * transform's own page. */
const COLUMN_OPS = ["trim", "to_upper", "to_lower", "to_title", "normalize_whitespace", "standardize_null",
  "strip_non_numeric", "strip_non_alpha", "regex_replace", "null_if", "default_value", "pad", "clamp", "cast"];

const lists = {};
const once = async (path) => (lists[path] = lists[path] || await api("GET", path));

/* A new step starts with the field it was opened for. */
function startOf(op, field) {
  const props = (op.params_schema && op.params_schema.properties) || {};
  if (!field) return {};
  if (op.name === "cast") return { types: { [field]: "string" } };
  if (props.columns) return { columns: [field] };
  return props.column ? { column: field } : {};
}

let dlg = null;
let now = null;  // what the window is open for

const $ = (sel) => dlg.querySelector(sel);
const $$ = (sel) => Array.from(dlg.querySelectorAll(sel));
const kind = () => $('input[name="tx_kind"]:checked').value;
const options = (rows, picked) => rows.map(([value, text]) =>
  '<option value="' + esc(value) + '"' + (value === picked ? " selected" : "") + ">" + esc(text) + "</option>").join("");

/* UI rule U1: only what the chosen way needs. */
function relevant() {
  for (const part of $$("[data-tx-kind]")) part.hidden = part.dataset.txKind !== kind();
  $("[data-tx-keep]").hidden = kind() === "library";
  const named = kind() !== "library" && $("#tx-save").value !== "inline";
  for (const field of $$("[data-tx-named]")) field.hidden = !named;
  $("#tx-name").required = named;
}

function errors(list) {
  const box = $("[data-tx-errors]");
  box.hidden = !list.length;
  box.innerHTML = list.map((e) => "<li>" + esc(e) + "</li>").join("");
  if (list.length) box.scrollIntoView({ block: "nearest" });
}

/* ------------------------------------------------------- a formula */

let timer = 0;
const later = (ms) => { window.clearTimeout(timer); timer = window.setTimeout(check, ms); };

async function check() {
  const out = $("[data-tx-check]");
  const expr = $("#tx-expr").value.trim();
  const say = (text, cls) => { out.textContent = text; out.className = "pg-status" + (cls ? " " + cls : ""); };
  if (!expr) { say(""); now.valid = false; return; }
  try {
    const r = await api("POST", "/expressions:check", { expr, pipeline: now.pipeline, table: now.table });
    now.valid = r.ok;
    if (!r.ok) say(r.errors.join(". "), "is-err");
    else if (r.unknown_columns.length) say(now.table + " has no " + r.unknown_columns.join(", "), "is-err");
    else say(r.columns.length ? "Reads " + r.columns.join(", ") : "Reads no column", "is-ok");
  } catch (err) { say(err.message, "is-err"); now.valid = false; }
}

/* The columns and functions that start like the word being typed. */
function suggest() {
  const input = $("#tx-expr");
  const at = input.selectionStart;
  const word = (/[A-Za-z_][A-Za-z0-9_]*$/.exec(input.value.slice(0, at)) || [""])[0].toLowerCase();
  const box = $("[data-tx-words]");
  const hits = word.length < 2 ? [] : [
    ...now.columns.filter((c) => c.toLowerCase().startsWith(word)),
    ...now.functions.filter((f) => f.startsWith(word)).map((f) => f + "("),
  ].slice(0, 12);
  box.innerHTML = hits.map((h) => '<button type="button" class="button small mono" data-word="' + esc(h) + '" data-assistant-control="off">' + esc(h) + "</button>").join("");
  for (const button of box.children) button.addEventListener("click", () => {
    const before = input.value.slice(0, at - word.length) + button.dataset.word;
    input.value = before + input.value.slice(at);
    input.focus();
    input.setSelectionRange(before.length, before.length);
    box.replaceChildren();
    later(250);
  });
}

/* ------------------------------------------- a transform that exists */

async function about() {
  const chain = now.chains.find((c) => c.name === $("#tx-chain").value);
  const out = $("[data-tx-about]");
  if (!chain) { out.textContent = ""; return; }
  const what = chain.description || (chain.ops || []).join(", then ");
  out.textContent = what;
  try {
    const used = await api("GET", "/transform-library/" + enc(chain.name) + "/usage");
    const where = [...new Set(used.map((u) => u.pipeline))];
    out.textContent = [what.replace(/\.$/, ""), where.length ? "Used in " + where.join(", ") : "Not used yet"].filter(Boolean).join(". ");
  } catch (_e) { /* the description alone */ }
}

/* ------------------------------------------------------------ add it */

async function add() {
  errors([]);
  const body = { table: now.table, scope: $("#tx-scope").value };
  if (kind() === "library") {
    body.chain = $("#tx-chain").value;
    body.save_to = "inline";
    if (!body.chain) { errors(["There is no transform to choose from."]); return; }
  } else {
    body.save_to = $("#tx-save").value;
    if (body.save_to !== "inline") {
      body.name = $("#tx-name").value.trim();
      body.description = $("#tx-about").value.trim();
      if (!NAME_RE.test(body.name)) { errors(["Give it a name of lower-case letters, digits and underscores that starts with a letter."]); return; }
    }
    if (kind() === "computed") {
      if (!now.valid) await check();
      if (!now.valid) { errors(["The formula does not work yet."]); return; }
      const step = { op: "derive_column", column: $("#tx-column").value, expr: $("#tx-expr").value.trim() };
      if ($("#tx-cast").value) step.cast = $("#tx-cast").value;
      body.steps = [step];
    } else {
      if (!now.steps.length) { errors(["Add at least one step."]); return; }
      body.steps = now.steps;
    }
  }
  const button = $("[data-tx-add]");
  button.disabled = true;
  try {
    await api("POST", "/pipeline-packages/" + enc(now.pipeline) + "/udfs:apply", body);
    dlg.close();
    document.dispatchEvent(new CustomEvent("ovid2:spec-saved", { detail: { type: "assignments", ref: { table: now.table } } }));
  } catch (err) {
    errors(String(err.message).split("; "));
  } finally { button.disabled = false; }
}

/* -------------------------------------------------------------- open */

function bind() {
  dlg = document.getElementById("transform-dialog");
  dlg.addEventListener("change", (e) => {
    if (e.target.name === "tx_kind" || e.target.id === "tx-save") relevant();
    if (e.target.id === "tx-chain") about();
  });
  $("#tx-expr").addEventListener("input", () => { suggest(); later(400); });
  $("form").addEventListener("submit", (e) => { e.preventDefault(); add(); });
}

export async function openUdfDialog({ pipeline, table, field, lineage }) {
  if (!dlg) bind();
  const [functions, ops, library, own] = await Promise.all([
    once("/expressions/functions"), once("/transforms"), api("GET", "/transform-library"),
    api("GET", "/pipeline-packages/" + enc(pipeline) + "/transforms").catch(() => []),
  ]);
  const columns = (lineage.fields || []).filter((f) => f.status !== "extra").map((f) => f.name);
  const chains = [...own.map((c) => ({ ...c, scope: "pipeline" })), ...library];
  now = { pipeline, table, field, functions, columns, chains, steps: [], valid: false };

  $("form").reset();
  $("[data-tx-for]").textContent = (field ? field + " in " : "") + table + ", " + pipeline;
  $("#tx-column").innerHTML = options(columns.map((c) => [c, c]), field);
  $("#tx-chain").innerHTML = options(chains.map((c) => [c.name, c.name + " (" + (WHOSE[c.scope] || c.scope) + ", " + words.plural(c.steps, "step") + ")"]));
  $("#tx-scope").options[0].textContent = "Only " + table;
  $("#tx-expr").value = field ? "coalesce(nullif(trim(" + field + "), ''), " + field + ")" : "";
  $("[data-tx-words]").replaceChildren();
  $('[data-tx-kind="steps"]').replaceChildren(stepsEditor([], ops.filter((o) => COLUMN_OPS.includes(o.name)),
    (steps) => { now.steps = steps; }, { table, start: (op) => startOf(op, field) }));
  errors([]);
  relevant();
  check();
  about();
  dlg.showModal();
  (field ? $("#tx-expr") : $("#tx-column")).focus();
}
