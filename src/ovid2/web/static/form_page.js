/*
 * What every plain form shares (rule U4; templates/_form.html, _field.html).
 * A form with rules of its own (New pipeline, Run a pipeline) has its own
 * script instead; both draw the save bar through static/flow_form.js.
 *
 *   the save bar      "Still needed: Name, Host path", from the fields that
 *                     are required and empty. Saving too early goes to the
 *                     first of them and says below each what it needs.
 *   a refused save    the page comes back with what was typed
 *                     (``data-keep-typed`` on the form; ``data-keep`` on a
 *                     hidden field that holds a choice, like a location). It
 *                     is kept in this tab only and never holds a secret.
 *   [data-reload]     a choice that decides which fields there are (the type
 *                     of a storage account): loads the page again with them.
 *   [data-load-file]  "Load from a file…" puts a text file into a field.
 *   [data-add-row]    one more line, a copy of the <template> in [data-rows].
 *   [data-browse-for] the folder window (templates/_fs_picker.html).
 *
 * Without JavaScript the browser checks the fields itself.
 */

import { FlowForm } from "/static/flow_form.js";

const NAME_RULE = "[A-Za-z0-9._\\-]+";  // form.name_rule
const TYPED = "ovid2:typed:";
const MAX_FILE = 256 * 1024;

const isBox = (el) => el.matches("[type=radio], [type=checkbox]");
const changed = (el) => {
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
};

/* ------------------------------------------------------- what is missing */

/* Why this control cannot be saved as it is, or "". */
function problem(el) {
  const state = el.validity;
  if (state.valid) return "";
  if (state.valueMissing) return el.matches("select, [type=radio], [type=checkbox]") ? "Choose one." : "Fill this in.";
  if (state.patternMismatch && el.title) return el.title;
  if (state.patternMismatch && el.pattern === NAME_RULE) return "Use only letters, digits, dots, _ and -.";
  return el.validationMessage;
}

function nameOf(el) {
  const field = el.closest(".pg-field");
  const label = field ? field.querySelector(".pg-field-label > :first-child") : el.labels && el.labels[0];
  return (label ? label.textContent : el.getAttribute("aria-label") || el.name).trim();
}

class PlainForm {
  constructor(form) {
    this.form = form;
    this.flow = new FlowForm(form);
    this.flow.guard(form);
    this.atFirst = this.values();
    form.addEventListener("input", () => this.render());
    form.addEventListener("change", () => this.render());
    // A part that shows or hides changes what is needed (field_visibility.js).
    (form.closest("[data-visibility-root]") || form).addEventListener("ovid2:visibility-change", () => this.render());
    this.render();
  }

  /* What stands in the form, also the choice that belongs to a form of its own ([data-reload]). */
  controls() { return [...this.form.querySelectorAll("input, select, textarea")]; }

  values() { return JSON.stringify(this.controls().map((el) => (isBox(el) ? el.checked : el.value))); }

  missing() {
    const out = [];
    for (const el of this.controls()) {
      if (!el.willValidate || el.closest("[hidden]")) continue;
      const text = problem(el);
      if (!text) continue;
      const label = nameOf(el);
      if (!out.some((item) => item.label === label)) out.push({ label, text, at: el, now: !el.validity.valueMissing });
    }
    return out;
  }

  render() {
    const missing = this.missing();
    this.needed = this.needed || missing.length > 0;
    // Nothing was ever missing on a page that edits something: say what is new.
    const done = this.needed ? undefined : this.values() === this.atFirst ? "" : "Not saved yet";
    this.flow.missing(missing, done);
  }
}

/* --------------------------------------------- what was typed, once more */

const keyOf = (form) => TYPED + new URL(form.action, window.location.href).pathname;

/* Never a password, a key or a token, and nothing the page itself put there. */
function keepable(el) {
  if (!el.name || el.disabled || el.matches("fieldset, button, [type=hidden]:not([data-keep]), [type=file], [type=submit]")) return false;
  const shared = window.Ovid2PageForm;
  return !!shared && !shared.isSecret(el);
}

function remember(form, why) {
  const typed = [...form.elements].filter(keepable).map((el) => [el.name, isBox(el) ? el.checked : el.value]);
  try { window.sessionStorage.setItem(keyOf(form), JSON.stringify({ why, typed })); } catch (_e) { /* a full or closed store keeps nothing */ }
}

function restore(form) {
  let kept = null;
  try {
    kept = JSON.parse(window.sessionStorage.getItem(keyOf(form)) || "null");
    for (const key of Object.keys(window.sessionStorage)) if (key.startsWith(TYPED)) window.sessionStorage.removeItem(key);
  } catch (_e) { return; }
  const refused = document.querySelector('[data-action-said][role="alert"]');
  // A page Agent Ovid opened is filled from its draft (assistant_draft.js).
  if (!kept || document.getElementById("assistant-draft-data") || !(refused || kept.why === "reload")) return;
  const seen = {};
  for (const [name, value] of kept.typed) {
    seen[name] = (seen[name] || 0) + 1;
    const el = [...form.elements].filter((other) => other.name === name && keepable(other))[seen[name] - 1];
    if (!el) continue;
    if (isBox(el)) { if (el.checked === value) continue; el.checked = value; }
    else if (el.value === value) continue;
    else if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === value)) continue;
    else el.value = value;
    changed(el);
    form.dataset.unsaved = "";
  }
}

/* ------------------------------------------------------ the small helpers */

function loadFile(field) {
  const input = document.createElement("input");
  input.type = "file";
  input.addEventListener("change", async () => {
    const file = input.files[0];
    if (!file) return;
    if (file.size > MAX_FILE) { window.Ovid2Say(file.name + " is too large for this field.", "error"); return; }
    field.value = await file.text();
    changed(field);
    field.focus();
  });
  input.click();
}

function addRow(button) {
  const rows = document.getElementById(button.dataset.addRow);
  const template = rows.querySelector("template");
  const row = template.content.firstElementChild.cloneNode(true);
  const next = rows.querySelectorAll("[data-row]").length;  // the names end in the line's number
  for (const el of row.querySelectorAll("[name]")) el.name += next;
  template.before(row);
  const first = row.querySelector("input");
  if (first) first.focus();
}

/* "Browse…": one folder at a time, from GET /fs/picker. */
class FolderWindow {
  constructor(dialog) {
    this.dialog = dialog;
    this.body = dialog.querySelector("[data-folder-body]");
    dialog.addEventListener("click", (ev) => {
      const go = ev.target.closest("[data-folder-go]");
      const choose = ev.target.closest("[data-folder-choose]");
      if (go) this.load(go.dataset.folderGo);
      if (choose) this.choose(choose.dataset.folderChoose);
    });
    dialog.addEventListener("submit", (ev) => {
      ev.preventDefault();
      this.load(dialog.querySelector("[data-folder-path]").value.trim());
    });
    dialog.addEventListener("change", (ev) => { if (ev.target.matches("[data-folder-jump]")) this.load(ev.target.value); });
  }

  async open(field) {
    this.field = field;
    this.body.textContent = "Reading the folder…";
    window.Ovid2Dialog.open(this.dialog.id);
    await this.load(field.value.trim());
    const path = this.body.querySelector("[data-folder-path]");
    if (path) path.focus();
  }

  async load(path) {
    const query = new URLSearchParams({ target: this.field.id });
    if (path) query.set("path", path);
    try {
      const r = await fetch("/fs/picker?" + query, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      if (!r.ok) throw new Error(String(r.status));
      this.body.innerHTML = await r.text();
    } catch (_e) {
      const line = document.createElement("p");
      line.className = "flash error";
      line.textContent = "The folders cannot be read now. Type the path instead.";
      this.body.replaceChildren(line);
    }
    const next = this.body.querySelector("[data-folder-go]") || this.body.querySelector("[data-folder-path]");
    if (next) next.focus({ preventScroll: true });
  }

  choose(path) {
    this.field.value = path;
    changed(this.field);
    this.dialog.close();
    this.field.focus();
  }
}

/* ----------------------------------------------------------------- start */

function boot() {
  for (const todo of document.querySelectorAll('[data-form-todo="auto"]')) new PlainForm(todo.closest("form"));
  for (const form of document.querySelectorAll("form[data-keep-typed]")) {
    restore(form);
    form.addEventListener("submit", (ev) => { if (!ev.defaultPrevented) remember(form, "saved"); });
  }

  const dialog = document.getElementById("folder-window");
  const folders = dialog && new FolderWindow(dialog);
  document.addEventListener("click", (ev) => {
    const on = ev.target.closest ? ev.target : null;
    const load = on && on.closest("[data-load-file]");
    const add = on && on.closest("[data-add-row]");
    const browse = on && on.closest("[data-browse-for]");
    if (load) loadFile(document.getElementById(load.dataset.loadFile));
    if (add) addRow(add);
    if (browse && folders) folders.open(document.getElementById(browse.dataset.browseFor));
  });
  document.addEventListener("change", (ev) => {
    if (!ev.target.matches || !ev.target.matches("[data-reload]") || !ev.target.value) return;
    const form = document.querySelector("form[data-keep-typed]");
    if (form) remember(form, "reload");
    ev.target.form.submit();
  });
}

// After every script of the page: what is a secret comes from assistant_form.js.
document.addEventListener("DOMContentLoaded", boot);
