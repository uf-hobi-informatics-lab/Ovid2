/*
 * location_picker.js — the ONE input / output chooser (rule U5).
 *
 * Every page that picks where a run reads from (Input) or writes to
 * (Output) mounts this picker: Run a pipeline, New pipeline, Edit pipeline,
 * the run window and the workflow step editor.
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
 *        data-slot="previous" data-label="Previous refresh"  // not a side of the run
 *        data-allow-open="true"                    // offer "Choose at run time"
 *        data-initial-connection / -location / -address>
 *   </div>
 *
 * Writes go into the named hidden inputs (inside the picker's form); each
 * write fires a bubbling ``change`` event, and the picker also dispatches
 * ``ovid2:slot-change`` ``{role, mode, address, connection, location,
 * type, label, batch}`` on ``document``: a form shows ``label`` in the box
 * of that side. A field that somebody else fills (a draft of Agent Ovid, a
 * refused save) is shown as chosen here too.
 * ``root.ovid2Picker.reset()`` clears it (the run window between opens).
 */

import { api, esc } from "/static/atlas/util.js";
import { DsPicker } from "/static/atlas/picker.js";

let optionsPromise = null;
function loadOptions() {
  if (!optionsPromise) optionsPromise = api("GET", "/addresses:options").catch((err) => { optionsPromise = null; throw err; });
  return optionsPromise;
}

const OPEN_LABEL = "Choose at run time";

/* What every page calls a location: its name, or its path. */
const place = (account, path, name) => window.Ovid2Words.place(account, path, name);

class LocationPicker {
  constructor(root) {
    this.root = root;
    this.role = (root.dataset.locationPicker || "input").replace(/^run-/, "");
    // A picker beside the two sides of a run (the previous refresh of a check
    // run) says so itself: its choice is not the input of the flow.
    this.slot = root.dataset.slot || this.role;
    this.label = root.dataset.label || (this.role === "output" ? "Output" : "Input");
    this.form = root.closest("form") || document;
    this.allowOpen = root.dataset.allowOpen === "true";
    this.resolve = root.dataset.resolve === "true";
    root.ovid2Picker = this;
    root.classList.add("loc-picker");
    root.innerHTML =
      '<div class="loc-current" data-loc-current></div>' +
      '<div class="loc-shortcuts" data-loc-shortcuts></div>' +
      '<div class="loc-tree" data-loc-tree><p class="pg-none">Reading the storage accounts…</p></div>' +
      '<p class="loc-status small" data-loc-status role="status"></p>';
    this.currentEl = root.querySelector("[data-loc-current]");
    this.statusEl = root.querySelector("[data-loc-status]");
    this.form.addEventListener("change", (ev) => {
      if (!this.tree || this.writing || !this.fields().includes(ev.target)) return;
      if (ev.target === this.field("addressField") && ev.target.value) {
        this.set("connectionField", "");  // the last choice counts
        this.set("locationField", "");
      }
      this.restore();
    });
    this.init();
  }

  fields() { return ["addressField", "connectionField", "locationField"].map((attr) => this.field(attr)).filter(Boolean); }

  field(attr) {
    const name = this.root.dataset[attr];
    if (!name) return null;
    return this.form.querySelector('[name="' + CSS.escape(name) + '"]');
  }

  set(attr, value) {
    const f = this.field(attr);
    if (!f || f.value === value) return;
    f.value = value;
    this.writing = true;
    f.dispatchEvent(new Event("change", { bubbles: true }));
    this.writing = false;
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
      html += '<label class="loc-saved"><span class="pg-quiet">Saved location</span> <select data-loc-saved>' +
        '<option value="">Choose one, or a folder below</option>' +
        this.saved.map((s) => {
          const path = place(s.connection, s.path);
          const name = place(s.connection, s.path, s.name);
          return '<option value="' + esc(s.name) + '">' + esc(name === path ? path : name + " (" + path + ")") + "</option>";
        }).join("") +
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
      this.say("Saving the location…");
      try {
        const r = await api("POST", "/addresses:resolve", { connection: p.connection, path: loc });
        this.set("addressField", r.name);
        this.show(Object.assign({ mode: "address", address: r.name }, detail));
        this.say("");
      } catch (err) { this.say(err.message, "is-err"); }
    }
  }

  /* A folder of the tree that is a saved location too goes by its name. */
  nameOf(d) {
    const same = (this.saved || []).filter((s) => s.connection === d.connection && (s.path || "") === (d.location || ""));
    return same.length === 1 ? same[0].name : "";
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
    const summary = !d ? "" : d.mode === "open" ? OPEN_LABEL : place(d.connection, d.location, d.address || this.nameOf(d));
    const path = d && d.connection ? place(d.connection, d.location) : "";
    this.currentEl.innerHTML = '<span class="loc-role">' + esc(this.label) + "</span> " +
      (summary ? '<span class="loc-chip' + (d.mode === "open" ? " is-open" : "") + '"><b>' + esc(summary) + "</b>" +
        (path && path !== summary ? ' <span class="pg-quiet">' + esc(path) + "</span>" : "") + "</span>"
        : '<span class="loc-empty">Not chosen</span>');
    if (this.tree) {
      this.tree.current = d && d.connection ? { connection: d.connection, path: d.location || "" } : null;
      this.tree.mark();
    }
    document.dispatchEvent(new CustomEvent("ovid2:slot-change", {
      detail: Object.assign({ role: this.slot, label: summary, batch: "" }, d || { mode: "" }, d && d.mode === "open" ? { mode: "" } : {}),
    }));
  }

  restore() {
    const ds = this.root.dataset;
    const addr = (this.field("addressField") || {}).value || ds.initialAddress || "";
    const conn = (this.field("connectionField") || {}).value || ds.initialConnection || "";
    const loc = (this.field("locationField") || {}).value || ds.initialLocation || "";
    if (conn) {
      this.set("modeField", "browse");
      this.set("connectionField", conn);
      this.set("locationField", loc);
      this.show({ mode: "browse", address: "", connection: conn, location: loc, type: this.types[conn] || "", batch: conn + (loc ? "/" + loc : "") });
      return;
    }
    if (addr) {
      const s = this.saved.find((x) => x.name === addr);
      this.set("modeField", "address");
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
