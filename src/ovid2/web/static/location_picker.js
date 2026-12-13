/*
 * location_picker.js — the ONE input / output chooser (rule U5).
 *
 * Every page that picks where a run reads from (Input) or writes to
 * (Output) mounts this picker: Submit, the new-pipeline wizard, the
 * pipeline Run dialog, the pipeline editor and the workflow step editor.
 * The navigator dock uses the same tree (``atlas/picker.js``).
 *
 * It shows the current choice, optional "Choose at run time", the saved
 * locations as shortcuts, and a lazy tree of storage accounts that only
 * lets you pick what is a valid exact location (server pick rules from
 * ``GET /api/v1/addresses:options``):
 *
 *   folder stores   any folder (root included)
 *   warehouses      exactly DATABASE/SCHEMA
 *   file stores     one database file (Access); never an output
 *
 * Markup (see ``templates/_io.html``)::
 *
 *   <div data-location-picker="input|output"
 *        data-connection-field="input_connection"  // browse mode: account
 *        data-location-field="input_location"      //              folder / DB/SCHEMA
 *        data-mode-field="input_mode"              // optional: "browse" | "address"
 *        data-address-field="input_address"        // address mode (or saved shortcut)
 *        data-resolve="true"                       // turn a tree pick into an address
 *        data-allow-open="true"                    // offer "Choose at run time"
 *        data-initial-connection / -location / -address>
 *   </div>
 *
 * Writes go into the named hidden inputs (inside the picker's form); each
 * write fires a bubbling ``change`` event, and the picker also dispatches
 * ``ovid2:slot-change`` ``{role, mode, address, connection, location,
 * type, label, batch}`` on ``document`` (Submit's job graph listens).
 * ``root.ovid2Picker.reset()`` clears it (Run dialog between opens).
 */

import { api, esc } from "/static/atlas/util.js";
import { DsPicker } from "/static/atlas/picker.js";

let optionsPromise = null;
function loadOptions() {
  if (!optionsPromise) optionsPromise = api("GET", "/addresses:options").catch((err) => { optionsPromise = null; throw err; });
  return optionsPromise;
}

const OPEN_LABEL = "Choose at run time";

class LocationPicker {
  constructor(root) {
    this.root = root;
    this.role = (root.dataset.locationPicker || "input").replace(/^run-/, "");
    this.form = root.closest("form") || document;
    this.allowOpen = root.dataset.allowOpen === "true";
    this.resolve = root.dataset.resolve === "true";
    root.ovid2Picker = this;
    root.classList.add("loc-picker");
    root.innerHTML =
      '<div class="loc-current" data-loc-current></div>' +
      '<div class="loc-shortcuts" data-loc-shortcuts></div>' +
      '<div class="loc-tree" data-loc-tree><p class="small muted">loading storage…</p></div>' +
      '<p class="loc-status small" data-loc-status role="status"></p>';
    this.currentEl = root.querySelector("[data-loc-current]");
    this.statusEl = root.querySelector("[data-loc-status]");
    this.init();
  }

  field(attr) {
    const name = this.root.dataset[attr];
    if (!name) return null;
    return this.form.querySelector('[name="' + CSS.escape(name) + '"]');
  }

  set(attr, value) {
    const f = this.field(attr);
    if (!f || f.value === value) return;
    f.value = value;
    f.dispatchEvent(new Event("change", { bubbles: true }));
  }

  say(text, cls) {
    this.statusEl.textContent = text || "";
    this.statusEl.className = "loc-status small" + (cls ? " " + cls : "");
  }

  async init() {
    let opts;
    try { opts = await loadOptions(); }
    catch (err) { this.root.querySelector("[data-loc-tree]").innerHTML = '<p class="flash error small">' + esc(err.message) + "</p>"; return; }
    this.accounts = opts.accounts || [];
    this.saved = (opts.saved || []).filter((s) => this.role !== "output" || !s.read_only);
    this.types = Object.fromEntries(this.accounts.map((a) => [a.name, a.meta.type]));
    this.renderShortcuts();
    this.tree = new DsPicker(this.root.querySelector("[data-loc-tree]"), {
      role: this.role,
      accounts: this.accounts,
      current: null,
      onPick: (p) => this.pickTree(p),
    });
    this.restore();
  }

  renderShortcuts() {
    const host = this.root.querySelector("[data-loc-shortcuts]");
    let html = "";
    if (this.allowOpen) {
      html += '<label class="loc-open"><input type="checkbox" data-loc-open> ' + OPEN_LABEL + "</label>";
    }
    if (this.saved.length && (this.root.dataset.addressField || this.resolve)) {
      html += '<label class="loc-saved"><span class="small muted">Saved locations</span> <select data-loc-saved aria-label="Saved ' + esc(this.role) + ' locations">' +
        '<option value="">(browse below)</option>' +
        this.saved.map((s) => '<option value="' + esc(s.name) + '">' + esc(s.name) + " — " + esc(s.connection + "/" + (s.path || "")) + "</option>").join("") +
        "</select></label>";
    }
    host.innerHTML = html;
    host.hidden = !html;
    const open = host.querySelector("[data-loc-open]");
    if (open) open.addEventListener("change", () => (open.checked ? this.chooseOpen() : this.clear()));
    const sel = host.querySelector("[data-loc-saved]");
    if (sel) sel.addEventListener("change", () => { if (sel.value) this.pickSaved(sel.value); });
  }

  /* ---------------------------------------------------------- choices */

  pickSaved(name) {
    const s = this.saved.find((x) => x.name === name);
    if (!s) return;
    this.set("modeField", "address");
    this.set("addressField", s.name);
    this.set("connectionField", "");
    this.set("locationField", "");
    this.show({ mode: "address", address: s.name, connection: s.connection, location: s.path, type: s.type, batch: s.batch });
  }

  async pickTree(p) {
    const loc = String(p.path || "").replace(/^\/+|\/+$/g, "");
    const detail = { connection: p.connection, location: loc, type: p.type || this.types[p.connection] || "", batch: p.connection + (loc ? "/" + loc : "") };
    if (this.root.dataset.connectionField) {
      // Browse mode: the server turns account + location into a location.
      this.set("modeField", "browse");
      this.set("addressField", "");
      this.set("connectionField", p.connection);
      this.set("locationField", loc);
      this.show(Object.assign({ mode: "browse", address: "" }, detail));
      return;
    }
    if (this.resolve && this.root.dataset.addressField) {
      this.say("saving location…");
      try {
        const r = await api("POST", "/addresses:resolve", { connection: p.connection, path: loc });
        this.set("addressField", r.name);
        this.show(Object.assign({ mode: "address", address: r.name }, detail));
        this.say("");
      } catch (err) { this.say(err.message, "is-err"); }
    }
  }

  chooseOpen() {
    this.set("modeField", "address");
    this.set("addressField", "");
    this.set("connectionField", "");
    this.set("locationField", "");
    this.show({ mode: "open" });
  }

  clear() {
    this.set("modeField", "address");
    this.set("addressField", "");
    this.set("connectionField", "");
    this.set("locationField", "");
    this.show(null);
  }

  reset() { this.clear(); this.say(""); }

  /* ------------------------------------------------------------ view */

  show(d) {
    this.selected = d;
    const tree = this.root.querySelector("[data-loc-tree]");
    const open = this.root.querySelector("[data-loc-open]");
    const saved = this.root.querySelector("[data-loc-saved]");
    if (open) open.checked = !!d && d.mode === "open";
    if (saved) saved.value = d && d.mode === "address" ? d.address || "" : "";
    tree.hidden = !!d && d.mode === "open";
    this.root.dataset.pickedType = (d && d.type) || "";
    let label;
    if (!d) label = '<span class="loc-empty">not chosen</span>';
    else if (d.mode === "open") label = '<span class="loc-chip is-open">' + OPEN_LABEL + "</span>";
    else {
      const where = d.connection ? d.connection + " / " + (d.location || "(root)") : d.address;
      label = '<span class="loc-chip"><b>' + esc(where) + "</b>" + (d.address ? ' <span class="small muted mono">' + esc(d.address) + "</span>" : "") + "</span>";
    }
    this.currentEl.innerHTML = '<span class="loc-role">' + (this.role === "output" ? "Output" : "Input") + "</span> " + label;
    if (this.tree) {
      this.tree.current = d && d.connection ? { connection: d.connection, path: d.location || "" } : null;
      this.tree.mark();
    }
    const summary = d ? (d.mode === "open" ? OPEN_LABEL : d.connection ? d.connection + (d.location ? " / " + d.location : "") : d.address) : "";
    document.dispatchEvent(new CustomEvent("ovid2:slot-change", {
      detail: Object.assign({ role: this.role, label: summary, batch: "" }, d || { mode: "" }, d && d.mode === "open" ? { mode: "" } : {}),
    }));
  }

  restore() {
    const ds = this.root.dataset;
    const addr = (this.field("addressField") || {}).value || ds.initialAddress || "";
    const conn = (this.field("connectionField") || {}).value || ds.initialConnection || "";
    const loc = (this.field("locationField") || {}).value || ds.initialLocation || "";
    if (conn) {
      this.set("connectionField", conn);
      this.set("locationField", loc);
      this.show({ mode: "browse", address: "", connection: conn, location: loc, type: this.types[conn] || "", batch: conn + (loc ? "/" + loc : "") });
      return;
    }
    if (addr) {
      const s = this.saved.find((x) => x.name === addr);
      this.set("addressField", addr);
      if (s) this.show({ mode: "address", address: s.name, connection: s.connection, location: s.path, type: s.type, batch: s.batch });
      else this.show({ mode: "address", address: addr, connection: "", location: "", type: "", batch: "" });
      return;
    }
    if (this.allowOpen && ds.initialOpen === "true") { this.show({ mode: "open" }); return; }
    this.show(null);
  }
}

function mountAll(scope) {
  for (const root of (scope || document).querySelectorAll("[data-location-picker]")) {
    if (!root.ovid2Picker) new LocationPicker(root);
  }
}

window.Ovid2LocationPicker = { mount: mountAll, LocationPicker };
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => mountAll());
else mountAll();

export { LocationPicker, mountAll };
