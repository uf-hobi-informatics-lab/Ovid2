/*
 * What the three forms with a flow share: New pipeline, Edit pipeline and
 * Run a pipeline (rule U4; templates/_run_fields.html has their fields).
 *
 * static/flow_form.js runs the boxes and the save bar,
 * static/location_picker.js the choice of a location,
 * static/field_visibility.js what a type of pipeline uses. A page's own
 * script extends PipelineForm: it says in ``missing()`` what the form still
 * needs, with the parts below for what all three ask.
 */

import { FlowForm } from "/static/flow_form.js";

export class PipelineForm {
  constructor(root, form) {
    this.root = root;
    this.form = form;
    this.flow = new FlowForm(root);
    this.flow.guard(form);
    this.starts = form.querySelector("#trigger_type");
    // What the boxes say: the server wrote it, the picker's choice replaces it.
    this.places = {};
    for (const [role, side] of this.flow.sides) {
      this.places[role] = side.value.classList.contains("is-empty") || this.flow.atRunTime(role) ? "" : side.value.textContent.trim();
    }
    document.addEventListener("ovid2:slot-change", (ev) => {
      if (!(ev.detail.role in this.places)) return;
      this.places[ev.detail.role] = ev.detail.label || "";
      this.render();
    });
    form.addEventListener("input", () => this.render());
    form.addEventListener("change", (ev) => {
      if (ev.target.dataset.flowWhen) this.syncStarts();
      if (ev.target === this.starts) this.watchDropped = false;
      this.render();
    });
    root.addEventListener("ovid2:visibility-change", () => this.render());
  }

  /* ---------------- field access ---------------- */

  /* The value of a field that shows; of several boxes, the first ticked. */
  value(name) {
    for (const el of this.form.elements) {
      if (el.name !== name || el.disabled) continue;
      if (el.matches("[type=radio], [type=checkbox]") && !el.checked) continue;
      return String(el.value || "").trim();
    }
    return "";
  }

  /* The type's registry flags (rule U1 — never type-name literals). */
  spec() { return (window.Ovid2Visibility && window.Ovid2Visibility.kindSpec(this.value("kind"))) || {}; }

  chosen(role) { return !!(this.value(role + "_address") || this.value(role + "_connection")); }

  /* ---------------- the start ---------------- */

  /* A pipeline that starts when new data arrives has to know where to look.
   * With an input chosen at run time that start is taken away, and it comes
   * back with the input. */
  syncStarts() {
    if (!this.starts) return;
    const open = this.flow.atRunTime("input");
    const watch = this.starts.querySelector('option[value="watch"]');
    watch.hidden = open;
    watch.disabled = open;
    if (open && this.starts.value === "watch") {
      this.starts.value = "manual";
      this.watchDropped = true;
    } else if (!open && this.watchDropped) {
      this.starts.value = "watch";
      this.watchDropped = false;
    }
    this.form.querySelector("[data-watch-note]").hidden = !open;
    if (window.Ovid2Visibility) window.Ovid2Visibility.refresh(this.root);
  }

  /* ---------------- what is still missing ---------------- */

  /* Every item once, in the order the page asks. */
  collect(ask) {
    const out = [];
    ask((label, text, at, now) => { if (!out.some((item) => item.label === label)) out.push({ label, text, at, now }); });
    return out;
  }

  needName(add, problem) {
    const name = this.value("name");
    if (!name) add("Name", "Give the pipeline a name.", "#name");
    else if (!/^[A-Za-z0-9._-]+$/.test(name)) add("Name", "Use only letters, digits, dots, _ and -.", "#name", true);
    else if (problem) add("Name", problem, "#name", true);
  }

  needSide(add, role) {
    if (this.flow.atRunTime(role) || this.chosen(role)) return;
    const word = role === "input" ? "Input" : "Output";
    const open = !!this.flow.sides.get(role).panel.querySelector("[data-flow-when]");
    add(word, "Choose the " + role + (open ? ", now or at run time." : "."), role);
  }

  needStart(add) {
    if (!this.starts) return;
    if (this.starts.value === "cron" && !this.value("cron")) add("Time", "Say when the pipeline starts.", "#cron");
    if (this.starts.value === "interval" && !this.value("interval_minutes")) {
      add("Minutes between starts", "Say how often the pipeline starts.", "#interval_minutes");
    }
  }

  missing() { return []; }
  done() { return undefined; }

  render() {
    for (const role of this.flow.sides.keys()) this.flow.show(role, this.places[role]);
    const missing = this.missing();
    this.flow.missing(missing, this.done(missing));
  }
}

/* Run ``start(node)`` once the page is there, for the form with this id. */
export function onPage(id, start) {
  const run = () => { const node = document.getElementById(id); if (node) start(node); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run);
  else run();
}
