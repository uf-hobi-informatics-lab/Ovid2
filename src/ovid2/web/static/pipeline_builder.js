/*
 * The New pipeline form (/pipelines/new, templates/pipeline_new_config.html).
 *
 * One page: the flow boxes, Basics, Schedule, Tables, Names to match, and a
 * save bar that lists what is still missing. static/pipeline_form.js has what
 * every pipeline form shares; this script knows what a new pipeline needs.
 *
 * A type that copies a template has it read through
 * ``GET /api/v1/pipeline-templates/{id}?name=&engine=``, which returns:
 *
 *   tables    every table of the data model x {format, inputs, map, fix, transform}
 *   identity  the names the copy must match elsewhere (value in the template
 *             + default for the copy) — posted as ``identity__<KEY>``
 *   bindings  every other name the template depends on, already checked
 *
 * That fills the Tables and Names to match sections and, once an input is
 * chosen, the files the template expects there.
 *
 * Without JavaScript the page shows every part and posts the same fields.
 */

import { PipelineForm, onPage } from "/static/pipeline_form.js";

const esc = (s) => String(s == null ? "" : s).replace(/[<>&"']/g,
  (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[c]);

const tip = (text) => (window.Ovid2HelpTip ? window.Ovid2HelpTip.html(text) : "");

/* Glob → RegExp for the files the template expects (``*`` / ``?`` only). */
function globRe(glob) {
  const body = String(glob).replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp("^" + body + "$", "i");
}

function debounce(fn, ms) {
  let t = 0;
  return (...a) => { window.clearTimeout(t); t = window.setTimeout(() => fn(...a), ms); };
}

async function getJson(url) {
  const r = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

class NewPipeline extends PipelineForm {
  constructor(root) {
    super(root, document.getElementById("new-pipeline-form"));
    this.inspection = null;
    this.inspectKey = null;
    this.source = { conn: "", loc: "" };  // the folder the input is in
    this.listing = { key: "", names: null, dirs: 0 };
    try { this.prefill = JSON.parse(root.dataset.identityPrefill || "{}"); } catch (_e) { this.prefill = {}; }
    const table = this.form.querySelector("[data-provides-tables]");
    try { this.picked = new Set(JSON.parse(table.dataset.picked || "[]")); } catch (_e) { this.picked = new Set(); }
    if (!this.picked.size) this.picked = null;  // nothing picked yet: every table
    this.inspectSoon = debounce(() => this.inspect(), 350);
    this.bind();
    this.syncStarts();
    this.inspect();
    this.render();
  }

  isScaffold() { return this.spec().create_flow === "scaffold_package"; }

  /* ---------------- events ---------------- */

  bind() {
    this.form.addEventListener("input", (ev) => {
      if (ev.target.name === "name") this.inspectSoon();
      if (ev.target.dataset.identityKey) ev.target.dataset.dirty = "1";
    });
    this.form.addEventListener("change", (ev) => {
      const t = ev.target;
      if (["template", "kind", "engine", "cdm"].includes(t.name)) this.inspectSoon();
      if (t.name === "etl_tables_mode") {
        this.renderTables();
        if (this.value("etl_tables_mode") === "pick") this.form.querySelector("[data-provides-more]").open = true;
      }
      if (t.name === "etl_tables" || t.matches("[data-pick-all]")) this.pickTables(t);
      if (t.dataset.identityKey) t.dataset.dirty = "1";
      this.render();
    });
    document.addEventListener("ovid2:slot-change", (ev) => {
      if (ev.detail.role !== "input") return;
      this.source = { conn: ev.detail.connection || "", loc: ev.detail.location || "" };
      this.refreshFiles();
    });
  }

  /* ---------------- reading the template ---------------- */

  async inspect() {
    const template = this.isScaffold() ? this.value("template") : "";
    const name = this.value("name");
    const engine = this.value("engine");
    const key = [template, name, engine].join("|");
    if (key === this.inspectKey) return;
    this.inspectKey = key;
    let found = null;
    if (template) {
      const qs = new URLSearchParams();
      if (name) qs.set("name", name);
      if (engine) qs.set("engine", engine);
      try {
        found = await getJson("/api/v1/pipeline-templates/" + encodeURIComponent(template) + "?" + qs);
      } catch (err) {
        found = { error: String((err && err.message) || err) };
      }
      if (key !== this.inspectKey) return;  // a newer question was asked meanwhile
    }
    this.inspection = found;
    const auto = document.getElementById("cdm").options[0];
    auto.textContent = found && found.cdm ? "Auto (" + found.cdm + ")" : "Auto";
    this.renderTables();
    this.renderNames();
    this.refreshFiles();
    this.render();
  }

  /* ---------------- Tables ---------------- */

  picking() { return this.value("etl_tables_mode") === "pick"; }

  setUp() {
    const ins = this.inspection;
    return ins && ins.tables ? ins.tables.filter((t) => t.configured) : [];
  }

  pickedTables() { return this.setUp().filter((t) => !this.picked || this.picked.has(t.name)); }

  pickTables(box) {
    const boxes = Array.from(this.form.querySelectorAll('input[name="etl_tables"]'));
    if (box.matches("[data-pick-all]")) for (const b of boxes) b.checked = box.checked;
    this.picked = new Set(boxes.filter((b) => b.checked).map((b) => b.value));
    this.tablesSummary();
  }

  tablesSummary() {
    const out = this.form.querySelector("[data-provides-stats]");
    const ins = this.inspection;
    out.classList.toggle("is-error", !!(ins && ins.error));
    if (!ins) out.textContent = "Reading the template…";
    else if (ins.error) out.textContent = "The template could not be read (" + ins.error + ").";
    else {
      const ready = this.setUp().length;
      out.textContent = this.picking()
        ? this.pickedTables().length + " of " + ready + " tables picked."
        : "The template is set up for " + ready + " of the " + ins.tables.length + " tables.";
    }
    const all = this.form.querySelector("[data-pick-all]");
    if (all) {
      const n = this.pickedTables().length;
      all.checked = n > 0 && n === this.setUp().length;
      all.indeterminate = n > 0 && !all.checked;
    }
  }

  renderTables() {
    const table = this.form.querySelector("[data-provides-tables]");
    const ins = this.inspection;
    const pick = this.picking();
    this.form.querySelector("[data-provides-more]").hidden = !(ins && ins.tables);
    table.querySelector("th.nw-col-pick").innerHTML = pick
      ? '<input type="checkbox" data-pick-all data-assistant-control="pick-all-tables" aria-label="All tables">'
      : '<span class="sr-only">Runs</span>';
    const stage = (cls, text) => '<span class="nw-stage ' + cls + '">' + esc(text) + "</span>";
    const none = '<span class="nw-stage is-none">none</span>';
    const format = (t) => t.formatter === "yaml" ? stage("is-yaml", t.adapter || "settings")
      : t.formatter === "custom" || t.formatter === "python" ? stage("is-custom", "own code") : none;
    const map = (t) => t.mapper === "yaml" ? stage("is-yaml", (t.mapper_ops || []).join(", ") || "settings")
      : t.mapper === "cdm_default" || t.mapper === "legacy_class" ? stage("is-default", "default") : none;
    const chips = (items, cls) => items && items.length
      ? items.map((x) => '<span class="nw-chip ' + cls + '">' + esc(x) + "</span>").join("") : "";
    const checked = (t) => !this.picked || this.picked.has(t.name);
    table.querySelector("tbody").innerHTML = ((ins && ins.tables) || []).map((t) =>
      '<tr class="' + (t.configured ? "" : "is-unconfigured") + '"><td class="nw-col-pick">' +
      (pick && t.configured
        ? '<input type="checkbox" name="etl_tables" value="' + esc(t.name) + '"' + (checked(t) ? " checked" : "") + ' aria-label="Run ' + esc(t.name) + '">'
        : "") + "</td>" +
      "<td><strong>" + esc(t.name) + "</strong>" +
      (t.is_reference ? ' <span class="nw-chip is-ref" title="Other tables\' fixes read this table">reference</span>' : "") + "</td>" +
      "<td>" + format(t) + "</td>" +
      "<td>" + chips(t.inputs, "is-file") +
      (t.auxiliary_tables && t.auxiliary_tables.length ? '<div class="nw-aux">also ' + t.auxiliary_tables.map(esc).join(", ") + "</div>" : "") + "</td>" +
      "<td>" + map(t) +
      (t.dictionaries && t.dictionaries.length ? '<div class="nw-aux" title="' + esc(t.dictionaries.join(", ")) + '">' + t.dictionaries.length + " dictionaries</div>" : "") + "</td>" +
      "<td>" + chips(t.fixers, "is-fix") + "</td>" +
      "<td>" + chips(t.transforms, "is-tx") + "</td></tr>").join("");
    this.tablesSummary();
  }

  /* ---------------- Names to match ---------------- */

  renderNames() {
    const host = document.getElementById("identity-fields");
    const ins = this.inspection;
    // What was typed stays when the template is read again for a new name.
    const typed = {};
    for (const i of host.querySelectorAll("[data-identity-key]")) if (i.dataset.dirty === "1") typed[i.dataset.identityKey] = i.value;
    const active = document.activeElement && document.activeElement.dataset.identityKey;
    const rows = ((ins && ins.identity) || []).filter((row) => row.key !== "cdm");
    host.innerHTML = rows.map((row) => {
      const id = "identity-" + row.key;
      const value = [typed[row.key], this.prefill[row.key], row.default, ""].find((x) => x != null);
      const attrs = ' id="' + esc(id) + '" name="identity__' + esc(row.key) + '" data-identity-key="' + esc(row.key) + '"' +
        (typed[row.key] != null ? ' data-dirty="1"' : "");
      const about = row.must_match + "." + (row.current ? " The template has " + row.current + "." : "") + " Setting: " + row.key + ".";
      const control = row.choices && row.choices.length
        ? "<select" + attrs + ">" + row.choices.map((c) => '<option value="' + esc(c) + '"' + (String(value) === c ? " selected" : "") + ">" + esc(window.Ovid2Words.label(c)) + "</option>").join("") + "</select>"
        : '<input type="text"' + attrs + ' value="' + esc(value) + '" autocomplete="off">';
      return '<div class="pg-field"><div class="pg-field-label"><label for="' + esc(id) + '">' + esc(row.label) + "</label> " + tip(about) + "</div>" + control + "</div>";
    }).join("");
    if (active) {
      const again = host.querySelector('[data-identity-key="' + CSS.escape(active) + '"]');
      if (again) again.focus();
    }
    const others = ((ins && ins.bindings) || []).filter((b) => !b.id.startsWith("identity.") || b.status !== "ok");
    const problems = others.filter((b) => b.status === "error" || b.status === "warn");
    const count = (status) => others.filter((b) => b.status === status).length;
    document.getElementById("identity-problems").innerHTML = this.checksHtml(problems);
    document.getElementById("identity-bindings").innerHTML = this.checksHtml(others.filter((b) => !problems.includes(b)));
    const said = [[count("ok"), count("ok") === 1 ? "matches" : "match"], [count("info"), "cannot be checked from here"]].filter(([n]) => n);
    const more = this.form.querySelector("[data-bindings-count]");
    more.textContent = "Other names it uses: " + said.map(([n, words]) => n + " " + words).join(", ");
    more.closest("details").hidden = !said.length;
    const note = this.form.querySelector("[data-names-note]");
    note.textContent = !ins ? "Reading the template…" : ins.error ? "The template could not be read." : "Nothing to match.";
    note.hidden = !!(ins && !ins.error && (rows.length || others.length));
  }

  checksHtml(rows) {
    const order = { error: 0, warn: 1, info: 2, ok: 3 };
    const words = { error: "Problem", warn: "Check this", info: "Not checked", ok: "Matches" };
    return [...rows].sort((a, b) => (order[a.status] - order[b.status]) || a.category.localeCompare(b.category)).map((b) =>
      '<li class="nw-binding is-' + esc(b.status) + '">' +
      '<span class="nw-binding-dot" role="img" aria-label="' + (words[b.status] || "") + '"></span>' +
      '<span class="nw-binding-body"><span class="nw-binding-label">' + esc(b.label) + " <code>" + esc(b.value) + "</code></span>" +
      '<span class="nw-binding-meta">' + esc(b.must_match) + (b.detail ? ". " + esc(b.detail) : "") +
      (b.where ? " (" + esc(b.where) + ")" : "") + "</span></span></li>").join("");
  }

  /* ---------------- the files the template expects in the input ---------------- */

  async refreshFiles() {
    const box = document.getElementById("source-match");
    const tables = this.setUp().filter((t) => t.inputs && t.inputs.length);
    box.hidden = !tables.length;
    if (!tables.length) return;
    const { conn, loc } = this.source;
    const key = conn ? conn + "|" + loc : "";
    if (key !== this.listing.key) {
      this.listing = { key, names: null, dirs: 0 };
      this.renderFiles(box, tables);
      if (key) {
        let entries = [];
        try {
          const qs = loc ? "?prefix=" + encodeURIComponent(loc) : "";
          entries = (await getJson("/api/v1/storage/" + encodeURIComponent(conn) + "/browse" + qs)).entries || [];
        } catch (_e) { /* an account that cannot be listed: say so below */ }
        if (this.listing.key !== key) return;
        this.listing = { key, names: entries.map((e) => e.name), dirs: entries.filter((e) => e.kind === "dir").length };
      }
    }
    this.renderFiles(box, tables);
  }

  renderFiles(box, tables) {
    const { key, names, dirs } = this.listing;
    let found = 0;
    box.querySelector("[data-match-list]").innerHTML = tables.map((t) => {
      const hits = (names || []).filter((n) => t.inputs.some((p) => globRe(p).test(n)));
      if (hits.length) found += 1;
      const state = !names || (!hits.length && dirs) ? "info" : hits.length ? "ok" : "warn";
      const note = !names ? "" : hits.length ? hits.slice(0, 2).join(", ") + (hits.length > 2 ? " and " + (hits.length - 2) + " more" : "") : "Not in this folder";
      return '<li class="nw-binding is-' + state + '"><span class="nw-binding-dot"></span><span class="nw-binding-body">' +
        '<span class="nw-binding-label">' + esc(t.name) + " " + t.inputs.map((p) => "<code>" + esc(p) + "</code>").join(" ") + "</span>" +
        (note ? '<span class="nw-binding-meta">' + esc(note) + "</span>" : "") + "</span></li>";
    }).join("");
    box.querySelector("[data-match-count]").textContent = !key ? "Files the template reads"
      : !names ? "Looking in this folder…"
      : found || !dirs ? "Files for " + found + " of " + tables.length + " tables are in this folder"
      : "The files are not in this folder itself. It holds " + dirs + (dirs === 1 ? " folder." : " folders.");
  }

  /* ---------------- what is still missing ---------------- */

  /* The name of a new package is stricter than the name of a pipeline. */
  packageNameProblem() {
    return this.isScaffold() && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(this.value("name"))
      ? "Start with a letter and use only letters, digits and _." : "";
  }

  missing() {
    const spec = this.spec();
    return this.collect((add) => {
      this.needName(add, this.packageNameProblem());
      if (this.isScaffold()) {
        if (!this.value("template")) add("Template", "Choose a template.", "#template");
        if (this.picking() && !this.pickedTables().length) add("Tables", "Pick at least one table.", "#template-provides");
        for (const b of (this.inspection && this.inspection.bindings) || []) {
          if (b.status !== "error") continue;
          if (b.category === "engine") add("Engine", b.label + ": " + b.detail, "#engine");
          else if (!b.id.startsWith("identity.")) add(b.label, b.detail || b.must_match, "#identity-problems");
        }
        for (const i of this.form.querySelectorAll("[data-identity-key]")) {
          if (!String(i.value || "").trim()) add(i.labels[0] ? i.labels[0].textContent : i.dataset.identityKey, "Fill in this name.", i);
        }
      }
      if (spec.create_flow === "pick_package" && !this.value("package")) add("Package", "Choose a package.", "#package");
      if (spec.create_flow === "cycle_packages" && !this.value("packages")) {
        add("Report cycles", "Choose at least one report cycle.", "#cycle-block");
      }
      if (spec.tables_mode === "explicit" && this.value("tables_open") !== "1" && !this.value("tables")) {
        add("Tables", "Name the tables, or choose them at run time.", "#tables-block");
      }
      this.needSide(add, "input");
      this.needSide(add, "output");
      this.needStart(add);
    });
  }
}

onPage("pipeline-builder", (root) => new NewPipeline(root));
