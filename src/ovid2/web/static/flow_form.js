/*
 * The parts of a form with a flow (rule U4; templates/_form.html:
 * flow_side, flow_panel, todo).
 *
 *   the boxes     Input and Output are buttons that show the choice (and so
 *                 is Pipeline, between them, on Run a pipeline). Each opens
 *                 its panel right below the boxes, one at a time; "Done",
 *                 Esc or the button itself closes it. "Choose at run time"
 *                 in a panel puts its picker away.
 *   the save bar  what is still missing, as buttons that go there, or
 *                 "Nothing left to fill in". Saving too early goes to the
 *                 first missing part; below a field stands what it needs.
 *
 * The page's own script decides what a side shows and what is missing:
 *
 *   const flow = new FlowForm(root);
 *   flow.show("input", "clinic-raw");   the choice, in the box
 *   flow.missing([{ label: "Name", text: "Give the pipeline a name.", at: "#name" },
 *                 { label: "Input", text: "Choose the input.", at: "input" }]);
 *   flow.guard(form);                   no saving while something is missing
 *
 * ``at`` is a side of the flow or a selector / element inside the form;
 * ``now: true`` marks a wrong value, which is explained at once. A field that
 * is only empty is explained after saving was tried.
 * Without JavaScript both panels show and the save bar only has its buttons.
 */

const AT_RUN_TIME = "Choose at run time";
const EMPTY = "Choose\u2026";
const CONTROLS = 'input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]):not(.help-tip-btn)';

export class FlowForm {
  constructor(root) {
    this.root = root;
    this.todoEl = root.querySelector("[data-form-todo]");
    this.items = [];
    this.lines = new Map();  // field → what is wrong, below it
    this.tried = false;
    this.sides = new Map();
    for (const button of root.querySelectorAll("[data-flow-open]")) {
      const role = button.dataset.flowOpen;
      this.sides.set(role, {
        button,
        box: button.closest("[data-flow-box]"),
        value: button.querySelector("[data-flow-value]"),
        panel: root.querySelector('[data-flow-panel="' + role + '"]'),
      });
      this.settle(role);
    }
    root.addEventListener("change", (ev) => {
      const role = ev.target.dataset && ev.target.dataset.flowWhen;
      if (role) this.settle(role);
    });
    root.addEventListener("click", (ev) => {
      const open = ev.target.closest("[data-flow-open]");
      if (open) { this.toggle(open.dataset.flowOpen); return; }
      if (ev.target.closest("[data-flow-close]")) this.close();
    });
    root.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape" || !this.current || document.querySelector(".help-tip.is-open")) return;
      const side = this.sides.get(this.current);
      if (side.panel.contains(ev.target) || side.button === ev.target) this.close();
    });
  }

  /* ------------------------------------------------------- the boxes */

  toggle(role) { if (this.current === role) this.close(); else this.open(role); }

  /* ``go`` brings the panel into view and the keyboard into it. */
  open(role, go = true) {
    if (!this.sides.has(role)) return;
    this.current = role;
    this.sync();
    const { panel, box } = this.sides.get(role);
    if (go) {
      box.parentElement.scrollIntoView({ block: "nearest" });
      const first = panel.querySelector("[data-flow-when]:checked, [data-flow-now] button:not(.help-tip-btn), [data-flow-now] select");
      if (first) first.focus({ preventScroll: true });
    }
    panel.dispatchEvent(new CustomEvent("ovid2:flow-open", { bubbles: true, detail: { role } }));
  }

  /* Closing gives the keyboard back to the box the panel belongs to. */
  close() {
    const side = this.sides.get(this.current);
    this.current = null;
    this.sync();
    if (side) side.button.focus({ preventScroll: true });
  }

  sync() {
    for (const [role, side] of this.sides) {
      const on = role === this.current;
      side.button.setAttribute("aria-expanded", String(on));
      side.panel.classList.toggle("is-open", on);
    }
  }

  atRunTime(role) {
    const when = this.sides.get(role).panel.querySelector("[data-flow-when]:checked");
    return !!when && when.value === "1";
  }

  settle(role) {
    const now = this.sides.get(role).panel.querySelector("[data-flow-now]");
    if (now) now.hidden = this.atRunTime(role);
  }

  show(role, text) {
    const atRunTime = this.atRunTime(role);
    const side = this.sides.get(role);
    const words = atRunTime ? AT_RUN_TIME : text;
    side.value.textContent = words || EMPTY;
    side.value.classList.toggle("is-empty", !words);
    side.box.classList.toggle("is-open", atRunTime);
  }

  /* ----------------------------------------------------- the save bar */

  /* ``done`` is what the bar says when nothing is missing. */
  missing(items, done = "Nothing left to fill in") {
    this.items = items;
    if (!items.length) this.tried = false;
    this.explain();
    if (!this.todoEl) return;
    const key = JSON.stringify([done, ...items.map((i) => [i.label, i.text])]);
    if (key === this.todoKey) return;
    this.todoKey = key;
    this.todoEl.replaceChildren();
    const lead = document.createElement("span");
    lead.textContent = items.length ? "Still needed:" : done;
    this.todoEl.append(lead);
    for (const item of items) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "pg-todo-item";
      button.dataset.assistantControl = "requirement";
      button.dataset.assistantItem = item.label;
      button.textContent = item.label;
      button.title = item.text;
      button.addEventListener("click", () => this.reach(item.at));
      this.todoEl.append(button);
    }
  }

  /* The page's own checks replace the browser's: those cannot reach a field
     in a closed part of the page, and look different in every browser. */
  guard(form) {
    form.noValidate = true;
    form.addEventListener("submit", (ev) => {
      if (!this.items.length) return;
      ev.preventDefault();
      this.tried = true;
      this.explain();
      this.reach(this.items[0].at);
    });
  }

  explain() {
    const wrong = new Map();
    for (const item of this.items) {
      if (!(item.now || this.tried) || this.sides.has(item.at)) continue;
      const node = this.find(item.at);
      const field = node && (node.closest(".pg-field") || node.closest(".form-section"));
      if (field && !wrong.has(field)) wrong.set(field, { text: item.text, control: node.matches(CONTROLS) ? node : field.querySelector(CONTROLS) });
    }
    for (const [field, { line, control }] of this.lines) {
      if (wrong.has(field)) continue;
      line.remove();
      field.classList.remove("is-invalid");
      if (control) { control.removeAttribute("aria-invalid"); control.removeAttribute("aria-describedby"); }
      this.lines.delete(field);
    }
    for (const [field, { text, control }] of wrong) {
      let known = this.lines.get(field);
      if (!known) {
        const line = document.createElement("p");
        line.className = "pg-field-error";
        line.id = "wrong-" + ((control && control.id) || this.lines.size);
        field.append(line);
        field.classList.add("is-invalid");
        if (control) { control.setAttribute("aria-invalid", "true"); control.setAttribute("aria-describedby", line.id); }
        known = { line, control };
        this.lines.set(field, known);
      }
      if (known.line.textContent !== text) known.line.textContent = text;
    }
  }

  find(at) { return typeof at === "string" ? this.root.querySelector(at) : at; }

  /* Go to a missing part: open what hides it, bring it into view, focus it. */
  reach(at) {
    if (this.sides.has(at)) { this.open(at); return; }
    const node = this.find(at);
    if (!node) return;
    const panel = node.closest("[data-flow-panel]");
    if (panel && panel.dataset.flowPanel !== this.current) this.open(panel.dataset.flowPanel);
    for (let d = node.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" });
    const control = node.matches(CONTROLS) ? node : node.querySelector(CONTROLS);
    if (control) control.focus({ preventScroll: true });
  }
}
