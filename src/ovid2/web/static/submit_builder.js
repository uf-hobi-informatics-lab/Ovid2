/*
 * The Run a pipeline form (/submit, templates/submit.html): one run, now.
 *
 * static/pipeline_form.js has what every pipeline form shares. This script
 * knows the middle box (type, package and engine) and what a run may leave
 * out:
 *
 *   packages  the ones that have a pipeline of the chosen type (data-kinds)
 *   tables    of the package (GET /pipeline-packages/{name}/plan), or of the
 *             input of a copy (GET /sources/tables) when it can list them
 *   checks    GET /health/checks; ticked at first are those of the cycle
 *
 * The hidden fields ``tables`` and ``checks`` are what POST /submit reads.
 * The lists write into them, and follow when somebody else fills them (a
 * draft of Agent Ovid, a refused run).
 */

import { PipelineForm, onPage } from "/static/pipeline_form.js";
import { TickList } from "/static/tick_list.js";

const words = (text) => String(text || "").split(/\s+/).filter(Boolean);

async function getJson(path) {
  const r = await fetch("/api/v1" + path, { credentials: "same-origin", headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

class RunPipeline extends PipelineForm {
  constructor(root) {
    super(root, document.getElementById("submit-form"));
    const find = (selector) => this.form.querySelector(selector);
    this.package = find("#package");
    this.batch = find("#batch-field");
    // Taken out of the page and put back by type: browsers still offer a hidden option.
    this.packages = [...this.package.options].slice(1);

    this.tables = { field: find("#tables-field"), list: new TickList(find("#tables-list")), note: find("[data-tables-note]"),
                    named: find("#tables-named"), byName: find("[data-tables-by-name]"), fixes: find("[data-fixes]") };
    this.checks = { field: find("#checks-field"), list: new TickList(find("#checks-list")), note: find("[data-checks-note]") };
    this.found = { names: [], total: 0 };  // what the package or the input said, with {url, error, reading}
    this.wanted = this.value("tables_mode") === "pick" ? words(this.tables.field.value) : null;
    this.wantedChecks = words(this.checks.field.value);

    this.bind();
    this.syncType();
    if (!this.value("pipeline")) this.flow.open("pipeline", false);
  }

  /* ---------------- events ---------------- */

  bind() {
    this.form.addEventListener("change", (ev) => {
      const t = ev.target;
      if (t.name === "kind") this.syncType();
      else if (t.name === "pipeline" || t.name === "tables_mode") this.readTables();
      else if (t.name === "packages" || t.name === "checks_mode") { if (t.name === "packages") this.wantedChecks = []; this.readChecks(); }
      this.render();
    });
    // On the field itself: the form's own listeners write into it again.
    this.tables.field.addEventListener("input", () => this.takeTables());
    this.checks.field.addEventListener("input", () => this.takeChecks());
    document.addEventListener("ovid2:slot-change", (ev) => {
      const d = ev.detail;
      if (d.role !== "input") return;
      if (d.mode) this.batch.value = d.batch || d.address || "";
      if (this.spec().is_transfer) this.readTables();
    });
  }

  /* Only one answer of the choices below is ticked: set it without a change event. */
  choose(name, value) {
    for (const el of this.form.elements) if (el.name === name && el.type === "radio") el.checked = el.value === value;
  }

  picking(what) { return this.value(what + "_mode") === "pick"; }

  /* ---------------- type and package ---------------- */

  syncType() {
    if (window.Ovid2Visibility) window.Ovid2Visibility.refresh(this.root);
    const kind = this.value("kind");
    const chosen = this.package.value;
    const fitting = this.packages.filter((option) => words(option.dataset.kinds).includes(kind));
    this.package.replaceChildren(this.package.options[0], ...fitting);
    // One package or none of them: the chosen one stays only where it fits.
    this.package.value = fitting.some((option) => option.value === chosen) ? chosen : fitting.length === 1 ? fitting[0].value : "";
    this.noPackage = !this.spec().is_transfer && !fitting.length;
    this.form.querySelector("[data-no-package]").hidden = !this.noPackage;
    this.readTables();
    this.readChecks();
    this.render();
  }

  pipelineText() {
    const name = this.value("pipeline");
    const engine = this.form.querySelector("#engine").selectedOptions[0];
    if (!name || !engine) return name;
    return name + " on " + (engine.value === engine.dataset.type ? window.Ovid2Words.typeName(engine.value) : engine.value);
  }

  /* ---------------- tables ---------------- */

  /* Where the names of the tables come from, or "". */
  tablesUrl() {
    const spec = this.spec();
    if (spec.tables_mode === "all") {
      const name = this.value("pipeline");
      return name ? "/pipeline-packages/" + encodeURIComponent(name) + "/plan" : "";
    }
    if (!this.spec().is_transfer || !this.picking("tables")) return "";
    const account = this.value("input_connection");
    const saved = this.value("input_address");
    if (account) return "/sources/tables?" + new URLSearchParams({ connection: account, location: this.value("input_location") });
    return saved ? "/sources/tables?" + new URLSearchParams({ address: saved }) : "";
  }

  async readTables() {
    const url = this.tablesUrl();
    if (url !== this.found.url) {
      const found = this.found = { url, names: [], total: 0, reading: !!url };
      this.drawTables();
      if (url) {
        try {
          const said = await getJson(url);
          const all = said.supported === undefined ? said.tables : said.tables.map((name) => ({ name, has_formatter: true }));
          found.names = all.filter((t) => t.has_formatter).map((t) => t.name);
          found.total = all.length;
          found.fixers = said.fixers || {};
          found.together = said.multi_table_fixers || [];
        } catch (err) { found.error = String((err && err.message) || err); }
        found.reading = false;
        if (found !== this.found) return;  // something else was chosen meanwhile
      }
      this.drawTables();
      this.drawFixes();
    }
    this.render();
  }

  drawTables() {
    const all = !this.wanted;
    this.tables.list.draw(this.found.names.map((name) => ({ value: name, text: name, on: all || this.wanted.includes(name) })), "tables_pick");
  }

  /* Somebody else filled the field: the choice and the ticks follow. */
  takeTables() {
    const names = words(this.tables.field.value).filter((name) => name !== "all");
    // All tables the package is set up for: that is what "All of them" writes.
    const every = names.length === this.found.names.length && names.every((name) => this.found.names.includes(name));
    this.wanted = names.length && !every ? names : null;
    this.choose("tables_mode", this.wanted ? "pick" : "all");
    this.tables.named.value = names.join(" ");
    this.drawTables();
    this.readTables();
  }

  /* An input that cannot list its tables: they are named instead. */
  naming() { return !!this.spec().is_transfer && this.picking("tables") && !this.found.reading && !this.found.names.length; }

  syncTables() {
    const { field, list, note, named, byName } = this.tables;
    const { names, total, error, reading, url } = this.found;
    const pick = this.picking("tables");
    const naming = this.naming();
    list.show(pick && names.length > 0);
    byName.hidden = !naming;
    const ticked = list.values();
    if (naming) field.value = words(named.value).join(" ");
    else if (pick) field.value = ticked.join(" ");
    else field.value = names.length && names.length < total ? names.join(" ") : "all";

    const lost = pick && this.wanted && names.length ? this.wanted.filter((name) => !names.includes(name)) : [];
    note.classList.toggle("is-error", !!error);
    note.textContent = error ? "The tables cannot be read now (" + error + ")."
      : reading ? "Reading the tables…"
      : naming ? (url ? "Name the tables, with a space between them." : "")
      : pick && names.length ? ticked.length + " of " + names.length + " tables picked." + (lost.length ? " Not found: " + lost.join(", ") + "." : "")
      : this.spec().tables_mode === "all" && !url ? "Choose a package to see its tables."
      : names.length && !this.spec().is_transfer ? "The package is set up for " + names.length + " of " + total + " tables."
      : "";
    note.hidden = !note.textContent;
  }

  drawFixes() {
    const { fixes } = this.tables;
    const { fixers = {}, together = [] } = this.found;
    const text = (chain) => chain.map((f) => window.Ovid2Words.label(f.fix) + (f.detail ? " (" + f.detail + ")" : "")).join(", ");
    const rows = Object.keys(fixers).sort().filter((table) => fixers[table].length).map((table) => [table, text(fixers[table])]);
    if (together.length) rows.push(["All tables together", text(together)]);
    fixes.querySelector("tbody").replaceChildren(...rows.map((cells) => {
      const row = document.createElement("tr");
      for (const cell of cells) row.append(Object.assign(document.createElement("td"), { textContent: cell }));
      return row;
    }));
    fixes.hidden = !rows.length;
  }

  /* ---------------- checks ---------------- */

  cycle() {
    const option = this.form.querySelector("#health-package-select").selectedOptions[0];
    return words(option && option.dataset.checks);
  }

  async readChecks() {
    if (!this.spec().health_selection || !this.picking("checks")) return;
    if (!this.known) {
      this.known = getJson("/health/checks").catch(() => { this.known = null; return null; });
      this.checks.note.textContent = "Reading the checks…";
    }
    const rows = await this.known;
    const on = new Set(this.wantedChecks.length ? this.wantedChecks : this.cycle());
    this.checksError = !rows;
    this.checks.list.draw((rows || []).map((c) => ({ value: c.id, text: c.id, note: c.description, on: on.has(c.id) })), "checks_pick");
    this.render();
  }

  takeChecks() {
    this.wantedChecks = words(this.checks.field.value);
    this.choose("checks_mode", this.wantedChecks.length ? "pick" : "cycle");
    this.readChecks();
  }

  /* All checks of the cycle and no others is the whole cycle: an empty field. */
  syncChecks() {
    const { field, list, note } = this.checks;
    const pick = this.picking("checks");
    const ticked = list.values();
    const cycle = this.cycle();
    list.show(pick && list.boxes().length > 0);
    const same = ticked.length === cycle.length && cycle.every((id) => ticked.includes(id));
    if (!pick || same) field.value = "";
    else if (list.boxes().length) field.value = ticked.join(" ");
    if (pick && !list.boxes().length && !this.checksError) return;  // still reading
    note.textContent = !pick ? "" : this.checksError ? "The checks cannot be read now." : ticked.length + " of " + list.boxes().length + " checks picked.";
    note.classList.toggle("is-error", pick && !!this.checksError);
    note.hidden = !note.textContent;
  }

  /* ---------------- what is still missing ---------------- */

  missing() {
    const spec = this.spec();
    return this.collect((add) => {
      this.needSide(add, "input");
      if (spec.is_transfer && !this.value("pipeline")) add("Name", "Give the run a name.", "#pipeline-free");
      else if (!this.value("pipeline")) add("Pipeline", this.noPackage ? "No package has a pipeline of this type yet." : "Choose a package.", "#package");
      this.needSide(add, "output");
      if (spec.tables_mode !== "none" && this.picking("tables") && !this.tables.field.value && !this.found.reading) {
        add("Tables", this.naming() ? "Name at least one table." : "Pick at least one table.", "#tables-block");
      }
      if (spec.uses_transformations && !this.value("transformations")) add("Stages", "Keep at least one stage.", "#stages-block");
      if (spec.health_selection && this.picking("checks") && this.checks.list.boxes().length && !this.checks.list.values().length) {
        add("Checks", "Pick at least one check.", "#checks-block");
      }
    });
  }

  render() {
    if (!this.found) return;  // still being set up
    this.syncTables();
    this.syncChecks();
    this.places.pipeline = this.pipelineText();
    super.render();
  }
}

onPage("run-pipeline", (root) => new RunPipeline(root));
