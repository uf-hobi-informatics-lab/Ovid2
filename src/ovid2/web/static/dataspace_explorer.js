/*
 * Ovid2 Data Space explorer (templates/dataspace.html).
 *
 * Left pane: a lazy, collapsible tree of every storage account the user
 * may see, grouped by storage type (collapsible groups) or flat, sorted
 * by name A→Z / Z→A. Accounts, folders, databases and schemas expand on
 * demand via GET /api/v1/dataspace?path=…  Icons are the submit page's
 * storage-type marks (logos.js) so a type reads the same everywhere.
 *
 * Right pane: the selected node —
 *   - root            → the storage accounts as rows
 *   - account/folder  → facts and a sortable list (name / kind / size / rows / modified)
 *   - table / file    → numbers (rows, fields, size) and facts, the tabs
 *                       Fields / Sample / Definition, and the Export window
 *                       (CSV, Excel, PDF, Word; a whole table as a run).
 *
 * The parts are those of every page (rule U4): the page's title row names
 * what is open and holds Refresh and Export; facts, number boxes, rows and
 * tabs use the classes of templates/_page.html and _cards.html.
 *
 * The URL tracks the selection (/dataspace/<account>/<path…>) with
 * history.pushState, so every view is deep-linkable and Back works.
 * Grouping / sort / open groups persist in localStorage.
 *
 * Dependency-free ES module.
 */

import { logoSvg, logoForType } from "/static/logos.js";

const WAREHOUSE_TYPES = new Set(["snowflake", "databricks", "postgres", "mssql"]);
const DATA_DIR_RE = /\.(csv|tsv|txt|parquet|json|jsonl)(\.gz)?$/i;
const PREFS_KEY = "ovid2.dataspace.prefs";
// Table detail tabs a deep link (?tab=) or Agent Ovid may open.
const TABLE_TABS = ["fields", "sample", "ddl"];

// ------------------------------------------------------------------ utils

function esc(v) {
  return String(v == null ? "" : v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function typeLabel(t) {
  return window.Ovid2Words.typeName(t) || "Unknown";
}

function fmtBytes(n) {
  if (n == null || n === "") return "";
  const v = Number(n);
  if (!isFinite(v)) return "";
  if (v < 1024) return v + " B";
  const units = ["KB", "MB", "GB", "TB", "PB"];
  let x = v / 1024, i = 0;
  while (x >= 1024 && i < units.length - 1) { x /= 1024; i++; }
  return x.toFixed(x < 10 ? 1 : 0) + " " + units[i];
}

function fmtInt(n) {
  if (n == null || n === "") return "";
  return Number(n).toLocaleString();
}

const when = (value) => window.Ovid2Words.when(value);

function timeHtml(iso) {
  return iso ? '<time datetime="' + esc(iso) + '">' + esc(when(iso)) + "</time>" : "";
}

/* The parts of templates/_page.html: facts, a number box, a section. */
function factsHtml(items) {
  return '<dl class="pg-facts">' + items.filter((f) => f[1]).map(([label, html, title]) =>
    '<div class="card card--lite pg-fact"' + (title ? ' title="' + esc(title) + '"' : "") + "><dt>" + esc(label) + "</dt><dd>" + html + "</dd></div>"
  ).join("") + "</dl>";
}

function numberHtml(label, value, extra = "") {
  return '<div class="kpi pg-number"><span class="kpi-value">' + esc(value) + '</span><span class="kpi-label">' + esc(label) + "</span>" + extra + "</div>";
}

function sectionHtml(inner) {
  return '<section class="card pg-section">' + inner + "</section>";
}

function noneHtml(text) {
  return '<p class="pg-none pg-wrap">' + esc(text) + "</p>";
}

function errorHtml(text) {
  return '<p class="flash error pg-wrap" role="alert">' + esc(text) + "</p>";
}

/* What an entry is, in a word. */
function kindWord(entry, type) {
  if (isTableEntry(entry)) return entry.kind === "table" ? "Table" : "Data file";
  return WAREHOUSE_TYPES.has(type) ? "Schema" : "Folder";
}

function template(name) {
  const el = document.querySelector("template[" + name + "]");
  return el ? el.innerHTML : "";
}

function parentPath(p) {
  const parts = p.split("/").filter(Boolean);
  parts.pop();
  return "/" + parts.join("/");
}

function depthOf(p) { return p.split("/").filter(Boolean).length; }

async function getJson(url) {
  const r = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
  let body = null;
  try { body = await r.json(); } catch (_e) { body = null; }
  if (!r.ok) {
    const d = body && body.detail;
    throw new Error(typeof d === "string" ? d : (d && d.message) || "HTTP " + r.status);
  }
  return body;
}

function nodeLogo(entry, type) {
  const t = String(type || "").toLowerCase();
  if (entry.kind === "account") return logoForType(t);
  if (isTableEntry(entry)) return "table";
  if (entry.kind === "dir") {
    if (t === "access" && /\.(accdb|mdb)$/i.test(entry.name)) return "access";
    return WAREHOUSE_TYPES.has(t) ? "schema" : "folder";
  }
  return "file";
}

/* A leaf the detail page can open as a table. */
function isTableEntry(e) {
  if (e.kind === "table" || e.kind === "file") return true;
  return e.kind === "dir" && DATA_DIR_RE.test(e.name || "");
}

// ------------------------------------------------------------- explorer

class DataSpaceExplorer {
  constructor(boot) {
    this.boot = boot;
    this.accounts = boot.accounts || [];
    this.limits = boot.export_limits || {};
    this.canSubmit = !!boot.can_submit;
    this.tree = document.querySelector("[data-ds-tree]");
    this.main = document.querySelector("[data-ds-main]");
    this.crumbs = document.querySelector("[data-role=ds-crumbs]");
    this.header = document.querySelector(".ds-page > .page-header");
    this.listings = new Map(); // path -> listing body
    this.entries = new Map();  // path -> entry (from a parent listing)
    this.current = null;
    this.detail = null;
    this.listSort = { key: "name", dir: 1 };
    this.prefs = this.loadPrefs();
    for (const a of this.accounts) this.entries.set(a.path.toLowerCase(), { ...a, kind: "account" });
  }

  // ---------------------------------------------------------- prefs

  loadPrefs() {
    const d = { group: "type", sort: "asc", open: [] };
    try {
      const raw = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
      return { ...d, ...raw, open: Array.isArray(raw.open) ? raw.open : [] };
    } catch (_e) { return d; }
  }

  savePrefs() {
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(this.prefs)); } catch (_e) { /* private mode */ }
  }

  // ----------------------------------------------------------- init

  init() {
    this.bindToolbar();
    this.renderTree();
    this.tree.addEventListener("click", (ev) => this.onTreeClick(ev));
    this.tree.addEventListener("keydown", (ev) => this.onTreeKey(ev));
    this.main.addEventListener("click", (ev) => this.onMainClick(ev));
    this.header.addEventListener("click", (ev) => this.onMainClick(ev));
    document.addEventListener("click", (ev) => {
      const a = ev.target.closest("a[data-ds-nav]");
      if (!a || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button !== 0) return;
      ev.preventDefault();
      this.navigate(a.getAttribute("data-ds-nav"));
    });
    window.addEventListener("popstate", (ev) => {
      const p = (ev.state && ev.state.dsPath) || this.pathFromLocation();
      this.navigate(p, { push: false });
    });
    this.initExportModal();
    const q = new URLSearchParams(location.search).get("tab");
    this.navigate(this.boot.path || "/", { push: false, replace: true, tab: q });
  }

  // What Agent Ovid may know about this page (window.Ovid2DataSpace):
  // paths, names and the open tab only - never a table's rows.
  assistantContext() {
    const depth = this.current === "/" ? 0 : depthOf(this.current);
    const ctx = {
      page: "dataspace",
      path: this.current || "/",
      accounts: this.sortedAccounts().slice(0, 60).map((a) => ({ name: a.name, type: String(a.type || "") })),
    };
    if (this.detail && this.detail.path === this.current) {
      ctx.view = "table";
      ctx.tab = this.detail.tab;
      ctx.tabs = [...this.main.querySelectorAll("[data-ds-tab]")].map((b) => b.dataset.dsTab);
    } else if (depth === 0) {
      ctx.view = "root";
    } else {
      ctx.view = depth === 1 ? "account" : "folder";
      const body = this.folderBody && this.folderBody.path === this.current ? this.folderBody : null;
      if (body) {
        ctx.type = String(body.type || "");
        ctx.children = (body.entries || []).slice(0, 60).map((e) => ({ name: e.name, kind: isTableEntry(e) ? "table" : "folder" }));
        ctx.more = (body.entries || []).length > 60;
      }
    }
    return ctx;
  }

  pathFromLocation() {
    const rest = decodeURIComponent(location.pathname.replace(/^\/dataspace/, ""));
    return rest && rest !== "/" ? rest.replace(/\/+$/, "") : "/";
  }

  bindToolbar() {
    for (const b of document.querySelectorAll("[data-ds-group]")) {
      b.setAttribute("aria-pressed", String(b.dataset.dsGroup === this.prefs.group));
      b.addEventListener("click", () => {
        this.prefs.group = b.dataset.dsGroup;
        this.savePrefs();
        for (const o of document.querySelectorAll("[data-ds-group]")) {
          o.setAttribute("aria-pressed", String(o === b));
        }
        this.renderTree();
        if (this.current === "/") this.renderRoot();
      });
    }
    const sortBtn = document.querySelector("[data-ds-sort]");
    const paintSort = () => {
      const asc = this.prefs.sort === "asc";
      for (const i of sortBtn.querySelectorAll("[data-ds-sort-icon]")) i.hidden = i.dataset.dsSortIcon !== (asc ? "asc" : "desc");
      sortBtn.title = asc ? "Sorted A to Z" : "Sorted Z to A";
      sortBtn.setAttribute("aria-label", sortBtn.title + ". Turn around");
    };
    paintSort();
    sortBtn.addEventListener("click", () => {
      this.prefs.sort = this.prefs.sort === "asc" ? "desc" : "asc";
      this.savePrefs();
      paintSort();
      this.renderTree();
      if (this.current === "/") this.renderRoot();
    });
    document.querySelector("[data-ds-expand-all]").addEventListener("click", () => {
      for (const li of this.tree.querySelectorAll(":scope > li.tree-group-node")) this.setOpen(li, true);
    });
    document.querySelector("[data-ds-collapse-all]").addEventListener("click", () => {
      for (const li of this.tree.querySelectorAll("li[aria-expanded=true]")) this.setOpen(li, false);
    });
    const filter = document.querySelector("[data-ds-filter]");
    filter.addEventListener("input", () => this.applyFilter(filter.value));
  }

  sortedAccounts() {
    const dir = this.prefs.sort === "asc" ? 1 : -1;
    return [...this.accounts].sort((a, b) => dir * a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
  }

  groupedAccounts() {
    const groups = new Map();
    for (const a of this.sortedAccounts()) {
      const t = String(a.type || "unknown").toLowerCase();
      if (!groups.has(t)) groups.set(t, []);
      groups.get(t).push(a);
    }
    const dir = this.prefs.sort === "asc" ? 1 : -1;
    return [...groups.entries()].sort((x, y) => dir * typeLabel(x[0]).localeCompare(typeLabel(y[0])));
  }

  // ----------------------------------------------------------- tree

  itemHtml(n) {
    const expandable = !!n.expandable;
    return (
      '<li role="treeitem" class="tree-item ds-item tree-' + esc(n.kind) +
      (n.extraClass ? " " + n.extraClass : "") + '"' +
      ' data-kind="' + esc(n.kind) + '"' +
      ' data-path="' + esc(n.path || "") + '"' +
      ' data-type="' + esc(n.type || "") + '"' +
      ' data-name="' + esc(n.name) + '"' +
      (expandable ? ' aria-expanded="false"' : "") +
      ' aria-selected="false" tabindex="-1">' +
      '<div class="tree-row">' +
      (expandable
        ? '<span class="tree-chevron" data-ds-toggle aria-hidden="true">' + logoSvg("chevron", 14) + "</span>"
        : '<span class="tree-chevron tree-chevron-spacer" aria-hidden="true"></span>') +
      '<span class="ds-node-icon" aria-hidden="true">' + logoSvg(n.logo, 18) + "</span>" +
      '<button type="button" class="tree-label" data-ds-open title="' + esc(n.title || n.name) + '"' +
      ' data-assistant-control="tree-open" data-assistant-label="Open in the tree"' +
      ' data-assistant-item="' + esc(n.path || "") + '">' +
      esc(n.name) + "</button>" +
      (n.count != null ? '<span class="tree-count">' + esc(n.count) + "</span>" : "") +
      (n.badge ? '<span class="tree-type">' + esc(n.badge) + "</span>" : "") +
      "</div>" +
      (expandable ? '<ul class="tree-group" role="group" hidden></ul>' : "") +
      "</li>"
    );
  }

  accountItem(a, showType) {
    return this.itemHtml({
      kind: "account", path: a.path, type: a.type, name: a.name,
      logo: logoForType(a.type), expandable: true,
      badge: showType ? typeLabel(a.type) : "",
      title: a.name + " — " + typeLabel(a.type),
    });
  }

  renderTree() {
    const html = [];
    if (!this.accounts.length) {
      html.push('<li class="tree-msg">No storage accounts yet</li>');
    } else if (this.prefs.group === "type") {
      for (const [t, list] of this.groupedAccounts()) {
        html.push(
          '<li role="treeitem" class="tree-item tree-group-node" data-kind="group" data-group="' + esc(t) +
          '" aria-expanded="false" tabindex="-1">' +
          '<div class="tree-row ds-group-row">' +
          '<span class="tree-chevron" data-ds-toggle aria-hidden="true">' + logoSvg("chevron", 14) + "</span>" +
          '<span class="ds-node-icon" aria-hidden="true">' + logoSvg(logoForType(t), 18) + "</span>" +
          '<button type="button" class="tree-label ds-group-label" data-ds-toggle' +
          ' data-assistant-control="tree-group" data-assistant-label="Storage type group" data-assistant-item="' + esc(t) + '">' +
          esc(typeLabel(t)) + "</button>" +
          '<span class="tree-count">' + list.length + "</span>" +
          "</div>" +
          '<ul class="tree-group" role="group" hidden>' +
          list.map((a) => this.accountItem(a, false)).join("") +
          "</ul></li>"
        );
      }
    } else {
      for (const a of this.sortedAccounts()) html.push(this.accountItem(a, true));
    }
    this.tree.innerHTML = html.join("");
    if (this.prefs.group === "type") {
      const open = new Set(this.prefs.open);
      const first = !localStorage.getItem(PREFS_KEY);
      for (const li of this.tree.querySelectorAll(":scope > li.tree-group-node")) {
        if (first || open.has(li.dataset.group)) this.setOpen(li, true, { persist: false });
      }
    }
    const filter = document.querySelector("[data-ds-filter]");
    if (filter && filter.value) this.applyFilter(filter.value);
    if (this.current) this.revealPath(this.current, { load: false });
  }

  childGroup(li) { return li.querySelector(":scope > ul.tree-group"); }

  async setOpen(li, open, opts = {}) {
    const group = this.childGroup(li);
    if (!group) return;
    li.setAttribute("aria-expanded", String(open));
    group.hidden = !open;
    if (li.dataset.kind === "group" && opts.persist !== false) {
      const set = new Set(this.prefs.open);
      if (open) set.add(li.dataset.group); else set.delete(li.dataset.group);
      this.prefs.open = [...set];
      this.savePrefs();
    }
    if (open && li.dataset.kind !== "group" && li.dataset.loaded !== "1") {
      await this.loadChildren(li);
    }
  }

  async loadChildren(li) {
    if (li.dataset.loaded === "loading") return li._loading;
    const group = this.childGroup(li);
    li.dataset.loaded = "loading";
    group.innerHTML = '<li class="tree-msg">Loading…</li>';
    li._loading = (async () => {
      try {
        const body = await this.listing(li.dataset.path);
        group.innerHTML = this.childrenHtml(body);
        li.dataset.loaded = "1";
      } catch (err) {
        li.dataset.loaded = "0";
        group.innerHTML = '<li class="tree-msg tree-err">' + esc(err.message) + "</li>";
      }
    })();
    return li._loading;
  }

  childrenHtml(body) {
    if (body.supported === false) {
      return '<li class="tree-msg">' + esc(body.message || "Browsing is not available for this storage type.") + "</li>";
    }
    const entries = body.entries || [];
    if (!entries.length) return '<li class="tree-msg">' + esc(body.message || "Nothing in here") + "</li>";
    const type = body.type;
    const sorted = [...entries].sort((a, b) => {
      const ka = isTableEntry(a) ? 1 : 0, kb = isTableEntry(b) ? 1 : 0;
      return ka - kb || a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true });
    });
    return sorted.map((e) => this.itemHtml({
      kind: isTableEntry(e) ? "table" : "dir",
      path: e.path, type, name: e.name,
      logo: nodeLogo(e, type),
      expandable: !isTableEntry(e),
      title: e.name,
    })).join("");
  }

  async listing(path, { refresh = false } = {}) {
    const key = path.toLowerCase();
    if (!refresh && this.listings.has(key)) return this.listings.get(key);
    const body = await getJson("/api/v1/dataspace?path=" + encodeURIComponent(path));
    this.listings.set(key, body);
    for (const e of body.entries || []) this.entries.set(e.path.toLowerCase(), e);
    return body;
  }

  findItem(path) {
    const want = path.toLowerCase();
    for (const li of this.tree.querySelectorAll("li[data-path]")) {
      if ((li.dataset.path || "").toLowerCase() === want) return li;
    }
    return null;
  }

  /* Expand the tree down to ``path`` (lazy-loading each level) and mark it. */
  async revealPath(path, { load = true } = {}) {
    const parts = path.split("/").filter(Boolean);
    if (parts.length) {
      const acct = this.accounts.find((a) => a.name.toLowerCase() === parts[0].toLowerCase());
      if (acct && this.prefs.group === "type") {
        const g = this.tree.querySelector('li.tree-group-node[data-group="' + CSS.escape(String(acct.type || "unknown").toLowerCase()) + '"]');
        if (g && g.getAttribute("aria-expanded") !== "true") await this.setOpen(g, true);
      }
      let acc = "";
      for (let i = 0; i < parts.length - 1; i++) {
        acc += "/" + parts[i];
        const li = this.findItem(acc);
        if (!li) break;
        if (li.getAttribute("aria-expanded") !== "true") {
          if (!load && li.dataset.loaded !== "1") break;
          await this.setOpen(li, true);
        }
      }
    }
    this.markSelected(path);
  }

  markSelected(path) {
    const want = (path || "").toLowerCase();
    let hit = null;
    for (const li of this.tree.querySelectorAll("li[data-path]")) {
      const on = (li.dataset.path || "").toLowerCase() === want;
      li.classList.toggle("is-selected", on);
      li.setAttribute("aria-selected", String(on));
      if (on) hit = li;
    }
    if (hit) {
      hit.tabIndex = 0;
      const row = hit.querySelector(":scope > .tree-row");
      if (row && row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
    }
  }

  onTreeClick(ev) {
    const li = ev.target.closest("li.tree-item");
    if (!li || !this.tree.contains(li)) return;
    if (ev.target.closest("[data-ds-toggle]")) {
      this.setOpen(li, li.getAttribute("aria-expanded") !== "true");
      return;
    }
    if (ev.target.closest("[data-ds-open]")) {
      if (li.dataset.kind !== "table" && li.getAttribute("aria-expanded") !== "true") this.setOpen(li, true);
      this.navigate(li.dataset.path);
    }
  }

  onTreeKey(ev) {
    const li = ev.target.closest("li.tree-item");
    if (!li) return;
    const visible = [...this.tree.querySelectorAll("li.tree-item")].filter((x) => x.offsetParent !== null);
    const i = visible.indexOf(li);
    const focus = (x) => { if (x) { const b = x.querySelector(":scope > .tree-row .tree-label"); (b || x).focus(); } };
    if (ev.key === "ArrowDown") { ev.preventDefault(); focus(visible[i + 1]); }
    else if (ev.key === "ArrowUp") { ev.preventDefault(); focus(visible[i - 1]); }
    else if (ev.key === "ArrowRight" && li.hasAttribute("aria-expanded")) {
      ev.preventDefault();
      if (li.getAttribute("aria-expanded") !== "true") this.setOpen(li, true); else focus(visible[i + 1]);
    } else if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      if (li.getAttribute("aria-expanded") === "true") this.setOpen(li, false);
      else focus(li.parentElement.closest("li.tree-item"));
    }
  }

  applyFilter(text) {
    const q = String(text || "").trim().toLowerCase();
    const items = [...this.tree.querySelectorAll("li.tree-item")].reverse();
    for (const li of items) {
      if (!q) { li.hidden = false; continue; }
      const own = (li.dataset.name || li.textContent || "").toLowerCase().includes(q) ||
        (li.dataset.kind === "group" && typeLabel(li.dataset.group).toLowerCase().includes(q));
      const kids = [...li.querySelectorAll(":scope > ul > li.tree-item")].some((c) => !c.hidden);
      li.hidden = !(own || kids);
      if (q && kids && li.dataset.kind === "group") {
        li.setAttribute("aria-expanded", "true");
        this.childGroup(li).hidden = false;
      }
    }
  }

  // ----------------------------------------------------- navigation

  async navigate(path, { push = true, replace = false, tab = null } = {}) {
    path = path && path !== "" ? path : "/";
    this.current = path;
    if (tab && TABLE_TABS.includes(tab)) this.wantTab = { path, tab };
    const url = "/dataspace" + (path === "/" ? "" : path.split("/").map(encodeURIComponent).join("/"));
    if (replace) history.replaceState({ dsPath: path }, "", url);
    else if (push && location.pathname !== url) history.pushState({ dsPath: path }, "", url);
    this.renderCrumbs(path);
    this.renderTitle(path);
    this.revealPath(path);
    if (path === "/") return this.renderRoot();
    const entry = await this.entryFor(path);
    if (this.current !== path) return undefined;
    if (entry && isTableEntry(entry)) return this.renderTable(path, entry);
    return this.renderFolder(path);
  }

  async entryFor(path) {
    const key = path.toLowerCase();
    if (this.entries.has(key)) return this.entries.get(key);
    if (depthOf(path) < 2) return null;
    try {
      await this.listing(parentPath(path));
    } catch (_e) {
      return null;
    }
    return this.entries.get(key) || null;
  }

  // The path below the title, once it is longer than the title itself.
  renderCrumbs(path) {
    const parts = path.split("/").filter(Boolean);
    let acc = "";
    this.crumbs.innerHTML = parts.map((p) => {
      acc += "/" + p;
      return '<span aria-hidden="true">/</span><a href="/dataspace' + esc(acc) + '" data-ds-nav="' + esc(acc) + '">' + esc(p) + "</a>";
    }).join("");
    this.crumbs.hidden = parts.length < 2;
  }

  // The page's title row, as page.header draws it: "Data Space", or
  // "Data Space / <what is open>".
  renderTitle(path) {
    const name = path.split("/").filter(Boolean).pop() || "";
    this.header.querySelector("h1").innerHTML = name
      ? '<a class="page-crumb" href="/dataspace" data-ds-nav="/">Data Space</a> <span class="page-crumb-sep" aria-hidden="true">/</span> ' +
        '<span class="page-name is-item">' + esc(name) + "</span>"
      : '<span class="page-name">Data Space</span> ' + template("data-ds-help");
    document.title = (name || "Data Space") + " — Ovid2";
    this.showButtons();
  }

  // Which buttons of the title row what is open has.
  showButtons(...names) {
    for (const n of ["refresh-list", "refresh-table", "export"]) {
      this.header.querySelector("[data-ds-" + n + "]").hidden = !names.includes(n);
    }
  }

  // ----------------------------------------------------- root view

  renderRoot() {
    if (!this.accounts.length) { this.main.innerHTML = template("data-ds-none"); return; }
    const accounts = this.prefs.group === "type" ? this.groupedAccounts().flatMap(([, list]) => list) : this.sortedAccounts();
    this.main.innerHTML = '<ul class="pg-rows" aria-label="Storage accounts">' + accounts.map((a) =>
      '<li class="card card--lite pg-row"><div class="pg-row-main">' +
      '<a class="pg-row-name" href="/dataspace' + esc(a.path) + '" data-ds-nav="' + esc(a.path) + '">' + esc(a.name) + "</a>" +
      '<div class="pg-row-sub">' + esc(typeLabel(a.type)) + "</div></div>" +
      '<div class="pg-row-meta"></div><div class="pg-row-status"></div><div class="pg-row-actions"></div></li>'
    ).join("") + "</ul>";
  }

  // --------------------------------------------------- folder view

  async renderFolder(path) {
    this.main.innerHTML = noneHtml("Loading…");
    let body;
    try {
      body = await this.listing(path);
    } catch (err) {
      if (this.current !== path) return;
      this.main.innerHTML = errorHtml(err.message);
      this.showButtons("refresh-list");
      return;
    }
    if (this.current !== path) return;
    this.folderBody = body;
    this.paintFolder();
  }

  paintFolder() {
    const body = this.folderBody;
    const type = String(body.type || "").toLowerCase();
    const n = (body.entries || []).length;
    const facts = [
      ["Storage account", esc(body.connection || "") + ' <span class="pg-quiet">' + esc(typeLabel(type)) + "</span>"],
      ["Inside the account", esc(body.location), "The place in the storage account itself"],
      ["Batch id", esc(body.batch_id), "The batch id of a run that reads this place"],
    ];
    if (body.address_name) {
      facts.push(["Saved location", '<a href="/addresses/' + encodeURIComponent(body.address_name) + '">' +
        esc(window.Ovid2Words.place(body.connection, body.location, body.address_name)) + "</a>"]);
    }

    let content;
    if (body.supported === false) {
      content = noneHtml(body.message || "Folders of this storage type cannot be listed.");
    } else if (!n) {
      content = noneHtml(body.message || "Nothing in here.");
    } else {
      const { key, dir } = this.listSort;
      const val = (e) => key === "size" ? (e.size_bytes ?? -1)
        : key === "rows" ? (e.row_count ?? -1)
        : key === "modified" ? (e.modified_at || "")
        : key === "kind" ? (isTableEntry(e) ? "table" : e.kind) : e.name.toLowerCase();
      const rows = [...body.entries].sort((a, b) => {
        const va = val(a), vb = val(b);
        if (key === "name") {
          const da = isTableEntry(a) ? 1 : 0, db = isTableEntry(b) ? 1 : 0;
          if (da !== db) return da - db;
          return dir * a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true });
        }
        return dir * (va < vb ? -1 : va > vb ? 1 : 0);
      });
      const anyRows = rows.some((e) => e.row_count != null);
      const th = (k, label, cls = "") => {
        const on = key === k;
        return '<th class="' + cls + '" aria-sort="' + (on ? (dir > 0 ? "ascending" : "descending") : "none") +
          '"><button type="button" class="ds-sort-btn" data-ds-sort-col="' + k + '"' +
          ' data-assistant-control="list-sort" data-assistant-label="Sort this folder by" data-assistant-item="' + k + '">' + label +
          (on ? (dir > 0 ? " ▲" : " ▼") : "") + "</button></th>";
      };
      content =
        template("data-ds-bar") +
        '<div class="table-wrap"><table class="data-table ds-list"><thead><tr>' +
        th("name", "Name") + th("kind", "Kind") + th("size", "Size", "num") +
        (anyRows ? th("rows", "Rows", "num") : "") + th("modified", "Last changed") +
        "</tr></thead><tbody>" +
        rows.map((e) => {
          return '<tr data-ds-row data-name="' + esc(e.name.toLowerCase()) + '">' +
            '<td><a class="ds-row-link" href="/dataspace' + esc(e.path) + '" data-ds-nav="' + esc(e.path) + '">' +
            logoSvg(nodeLogo(e, type), 16) + " <span>" + esc(e.name) + "</span></a></td>" +
            "<td>" + kindWord(e, type) + "</td>" +
            '<td class="num">' + esc(fmtBytes(e.size_bytes)) + "</td>" +
            (anyRows ? '<td class="num">' + esc(fmtInt(e.row_count)) + "</td>" : "") +
            "<td>" + timeHtml(e.modified_at) + "</td></tr>";
        }).join("") +
        "</tbody></table></div>";
    }
    this.main.innerHTML = factsHtml(facts) + sectionHtml(content);
    this.countRowsShown();
    this.showButtons("refresh-list");
  }

  // "12 items", or "3 of 12 items" while the search hides some.
  countRowsShown() {
    const out = this.main.querySelector("[data-list-count]");
    if (!out) return;
    const rows = [...this.main.querySelectorAll("[data-ds-row]")];
    const shown = rows.filter((r) => !r.hidden).length;
    const all = window.Ovid2Words.plural(rows.length, "item");
    out.textContent = shown === rows.length ? all : shown + " of " + all;
  }

  // ---------------------------------------------------- table view

  async renderTable(path, entry) {
    const wanted = this.wantTab && this.wantTab.path === path ? this.wantTab.tab : null;
    this.wantTab = null;
    this.detail = { path, entry, info: null, sample: null, sampleLimit: 100, tab: wanted || "fields" };
    this.main.innerHTML = noneHtml("Reading the table…");
    await this.loadTableInfo(false);
  }

  async loadTableInfo(refresh) {
    const d = this.detail;
    if (!d) return;
    const path = d.path;
    try {
      d.info = await getJson("/api/v1/dataspace/table?path=" + encodeURIComponent(path) + (refresh ? "&refresh=true" : ""));
    } catch (err) {
      if (this.current !== path) return;
      this.main.innerHTML = errorHtml(err.message);
      this.showButtons("refresh-table");
      return;
    }
    if (this.current !== path) return;
    if (refresh) d.sample = null;
    this.paintTable();
  }

  paintTable() {
    const d = this.detail;
    const t = d.info;
    const type = String(t.type || "").toLowerCase();
    const isDb = !!t.ddl || WAREHOUSE_TYPES.has(type) || type === "access";
    const facts = [
      ["Storage account", esc(d.path.split("/").filter(Boolean)[0]) + ' <span class="pg-quiet">' + esc(typeLabel(type)) + "</span>"],
      ["Kind", esc(t.kind === "view" ? "View" : window.Ovid2Words.label(t.format))],
      ["Last changed", timeHtml(t.modified_at)],
      ["Created", timeHtml(t.created_at)],
      ["Between the values", esc({ "\t": "Tab", ",": "Comma", ";": "Semicolon", "|": "Pipe" }[t.delimiter] || t.delimiter)],
    ];
    if (!t.supported) {
      this.main.innerHTML = factsHtml(facts) + sectionHtml(noneHtml(t.message || "Tables of this storage type cannot be described."));
      this.showButtons("refresh-table");
      return;
    }
    const estimate = t.row_count != null && !t.row_count_exact;
    const countBtn = (!t.row_count_exact || t.row_count == null) && t.previewable
      ? '<button type="button" class="button small" data-ds-count data-assistant-control="count-rows"' +
        ' data-assistant-control-kind="probe">Count rows</button>' : "";
    const numbers = [
      numberHtml(estimate ? "Rows, estimated" : "Rows", t.row_count == null ? "—" : fmtInt(t.row_count), countBtn),
      numberHtml("Fields", fmtInt(t.columns.length)),
      numberHtml("Size", fmtBytes(t.size_bytes) || "—"),
    ];
    if (t.parts != null) numbers.push(numberHtml("Part files", fmtInt(t.parts)));

    const tabs = [["fields", "Fields"]];
    if (t.previewable) tabs.push(["sample", "Sample"]);
    if (isDb || t.ddl) tabs.push(["ddl", "Definition"]);
    if (!tabs.some(([k]) => k === d.tab)) d.tab = "fields";

    this.main.innerHTML =
      '<div class="pg-numbers" role="group" aria-label="Numbers">' + numbers.join("") + "</div>" + factsHtml(facts) +
      (t.message ? '<p class="pg-note ds-note pg-wrap">' + esc(t.message) + "</p>" : "") +
      '<div class="page-tabs" role="tablist" aria-label="Parts of the table">' +
      tabs.map(([k, label]) => '<button type="button" role="tab" class="page-tab" data-ds-tab="' + k +
        '" data-assistant-control="table-tab" data-assistant-label="Table tab" data-assistant-item="' + k +
        '" aria-selected="' + (k === d.tab) + '">' + esc(label) + "</button>").join("") +
      '</div><section class="card pg-section" data-ds-tab-body role="tabpanel"></section>';
    this.showButtons(...(t.previewable ? ["refresh-table", "export"] : ["refresh-table"]));
    this.paintTab();
  }

  paintTab() {
    const d = this.detail;
    const t = d.info;
    const bodyEl = this.main.querySelector("[data-ds-tab-body]");
    if (!bodyEl) return;
    for (const b of this.main.querySelectorAll("[data-ds-tab]")) b.setAttribute("aria-selected", String(b.dataset.dsTab === d.tab));
    if (d.tab === "fields") {
      if (!t.columns.length) { bodyEl.innerHTML = noneHtml("The storage account names no fields."); return; }
      const anyNull = t.columns.some((c) => c.nullable != null);
      bodyEl.innerHTML =
        '<div class="table-wrap"><table class="data-table"><thead><tr><th class="num">No.</th><th>Field</th><th>Type</th>' +
        (anyNull ? "<th>May be empty</th>" : "") + "</tr></thead><tbody>" +
        t.columns.map((c, i) => '<tr><td class="num pg-quiet">' + (i + 1) + "</td><td>" + esc(c.name) +
          "</td><td>" + esc(c.type) + "</td>" +
          (anyNull ? "<td>" + (c.nullable == null ? "" : c.nullable ? "Yes" : "No") + "</td>" : "") + "</tr>").join("") +
        "</tbody></table></div>";
      return;
    }
    if (d.tab === "ddl") {
      bodyEl.innerHTML = t.ddl
        ? '<div class="ds-sample-bar"><button type="button" class="button small" data-ds-copy-ddl data-assistant-control="off">Copy</button></div>' +
          '<pre class="code-preview"><code>' + esc(t.ddl) + "</code></pre>"
        : noneHtml("The storage account gives no definition of this table.");
      return;
    }
    // sample
    const limitSel =
      '<label class="ds-rows">Rows <select data-ds-sample-limit data-assistant-control="sample-rows" aria-label="Sample rows">' +
      [25, 100, 500].map((n) => '<option value="' + n + '"' + (n === d.sampleLimit ? " selected" : "") + ">" + n + "</option>").join("") +
      '</select></label><button type="button" class="button small" data-ds-sample-reload data-assistant-control="reload-sample"' +
      ' data-assistant-control-kind="probe">Reload</button>';
    if (!d.sample) {
      bodyEl.innerHTML = '<div class="ds-sample-bar">' + limitSel + "</div>" + noneHtml("Reading a sample…");
      this.loadSample();
      return;
    }
    const s = d.sample;
    if (s.supported === false) {
      bodyEl.innerHTML = noneHtml(s.message || "This storage type gives no sample.");
      return;
    }
    if (s.error) {
      bodyEl.innerHTML = '<div class="ds-sample-bar">' + limitSel + "</div>" + errorHtml(s.error);
      return;
    }
    const cell = (v) => v == null ? '<td class="ds-null">NULL</td>' : "<td>" + esc(typeof v === "object" ? JSON.stringify(v) : v) + "</td>";
    bodyEl.innerHTML =
      '<div class="ds-sample-bar">' + limitSel +
      '<span class="pg-count">' + (s.truncated ? "The first " : "") + window.Ovid2Words.plural(s.rows.length, "row") + "</span></div>" +
      '<div class="table-wrap is-tall" tabindex="0" role="region" aria-label="Sample"><table class="data-table ds-sample"><thead><tr><th class="num">No.</th>' +
      s.columns.map((c) => "<th>" + esc(c) + "</th>").join("") + "</tr></thead><tbody>" +
      s.rows.map((r, i) => '<tr><td class="num pg-quiet">' + (i + 1) + "</td>" + r.map(cell).join("") + "</tr>").join("") +
      "</tbody></table></div>";
  }

  async loadSample() {
    const d = this.detail;
    const path = d.path;
    const limit = d.sampleLimit;
    if (d._sampleInflight === path + "#" + limit) return;
    d._sampleInflight = path + "#" + limit;
    try {
      d.sample = await getJson("/api/v1/dataspace/table/sample?path=" + encodeURIComponent(path) + "&limit=" + limit);
    } catch (err) {
      d.sample = { error: err.message };
    }
    d._sampleInflight = null;
    if (this.current === path && this.detail === d && d.tab === "sample") this.paintTab();
  }

  async countRows(btn) {
    const d = this.detail;
    const path = d.path;
    btn.disabled = true;
    btn.textContent = "Counting…";
    try {
      const r = await getJson("/api/v1/dataspace/table/count?path=" + encodeURIComponent(path));
      if (r.supported === false) throw new Error(r.message || "Counting is not available here.");
      if (this.detail !== d) return;
      d.info.row_count = r.row_count;
      d.info.row_count_exact = true;
      d.info.message = null;
      this.paintTable();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Count rows";
      window.Ovid2Say(err.message, "error");
    }
  }

  // ------------------------------------------------ main-pane events

  onMainClick(ev) {
    const t = ev.target;
    const sortCol = t.closest("[data-ds-sort-col]");
    if (sortCol) {
      const k = sortCol.dataset.dsSortCol;
      this.listSort = { key: k, dir: this.listSort.key === k ? -this.listSort.dir : 1 };
      this.paintFolder();
      return;
    }
    if (t.closest("[data-ds-refresh-list]")) {
      this.listings.delete(this.current.toLowerCase());
      const li = this.findItem(this.current);
      if (li) { li.dataset.loaded = "0"; if (li.getAttribute("aria-expanded") === "true") this.loadChildren(li); }
      this.renderFolder(this.current);
      return;
    }
    if (t.closest("[data-ds-refresh-table]")) { this.loadTableInfo(true); return; }
    const tab = t.closest("[data-ds-tab]");
    if (tab) { this.detail.tab = tab.dataset.dsTab; this.paintTab(); return; }
    if (t.closest("[data-ds-sample-reload]")) { this.detail.sample = null; this.paintTab(); return; }
    const countBtn = t.closest("[data-ds-count]");
    if (countBtn) { this.countRows(countBtn); return; }
    if (t.closest("[data-ds-export]")) { this.openExport(); return; }
    const copy = t.closest("[data-ds-copy-ddl]");
    if (copy) {
      navigator.clipboard.writeText(this.detail.info.ddl || "").then(
        () => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1500); },
        () => { copy.textContent = "Copy failed"; },
      );
    }
  }

  // ---------------------------------------------------------- export

  initExportModal() {
    this.modal = document.querySelector("[data-ds-export-modal]");
    this.form = document.querySelector("[data-ds-export-form]");
    this.main.addEventListener("change", (ev) => {
      if (ev.target.matches("[data-ds-sample-limit]")) {
        this.detail.sampleLimit = Number(ev.target.value);
        this.detail.sample = null;
        this.paintTab();
      }
    });
    this.main.addEventListener("input", (ev) => {
      if (!ev.target.matches("[data-ds-list-filter]")) return;
      const q = ev.target.value.trim().toLowerCase();
      for (const tr of this.main.querySelectorAll("[data-ds-row]")) tr.hidden = !!q && !tr.dataset.name.includes(q);
      this.countRowsShown();
    });
    this.form.addEventListener("change", () => this.syncExportForm());
    this.form.addEventListener("submit", (ev) => { ev.preventDefault(); this.runExport(); });
  }

  openExport() {
    const t = this.detail.info;
    this.modal.querySelector("[data-role=ds-export-name]").textContent = t.name;
    this.form.reset();
    this.hideExportMessages();
    this.syncExportForm(true);
    window.Ovid2Dialog.open("ds-export");
    this.form.querySelector("input[name=format]").focus();
  }

  hideExportMessages() {
    for (const r of ["ds-export-error", "ds-export-ok"]) {
      const el = this.modal.querySelector("[data-role=" + r + "]");
      el.hidden = true;
      el.innerHTML = "";
    }
  }

  syncExportForm(reset = false) {
    const f = this.form;
    const fmt = f.elements.format.value;
    const t = this.detail.info;
    const cap = (t.export_limits && t.export_limits[fmt]) || this.limits[fmt] || 100000;
    const asJobBox = f.querySelector("[data-ds-as-job]");
    const jobRow = f.querySelector("[data-ds-job-row]");
    const jobOk = fmt === "csv" || fmt === "xlsx";
    if (jobRow) {
      jobRow.hidden = !jobOk;
      if (!jobOk && asJobBox) asJobBox.checked = false;
    }
    const asJob = !!(asJobBox && asJobBox.checked);
    f.querySelector("[data-ds-csv-only]").hidden = fmt !== "csv";
    const custom = f.elements.delimiter_custom;
    custom.hidden = f.elements.delimiter.value !== "custom";
    const limit = f.querySelector("[data-ds-limit]");
    limit.max = String(cap);
    limit.disabled = asJob;
    const known = t.row_count != null ? Number(t.row_count) : null;
    if (reset || !limit.value || Number(limit.value) > cap) limit.value = String(known != null ? Math.max(1, Math.min(known, cap)) : cap);
    const note = f.querySelector("[data-role=ds-limit-note]");
    note.textContent = asJob ? "Every row"
      : "At most " + fmtInt(cap) + (known != null && known > cap ? " of " + fmtInt(known) : "");
  }

  exportOptions() {
    const f = this.form;
    let delimiter = f.elements.delimiter.value;
    if (delimiter === "custom") delimiter = f.elements.delimiter_custom.value;
    return {
      format: f.elements.format.value,
      delimiter,
      header_case: f.elements.header_case.value,
      limit: Number(f.querySelector("[data-ds-limit]").value) || null,
      asJob: !!(f.querySelector("[data-ds-as-job]") && f.querySelector("[data-ds-as-job]").checked),
    };
  }

  async runExport() {
    const o = this.exportOptions();
    const path = this.detail.path;
    const errEl = this.modal.querySelector("[data-role=ds-export-error]");
    const okEl = this.modal.querySelector("[data-role=ds-export-ok]");
    this.hideExportMessages();
    if (o.format === "csv" && (!o.delimiter || o.delimiter.length !== 1) && o.delimiter !== "tab") {
      errEl.textContent = "Type the one character that goes between the values.";
      errEl.hidden = false;
      return;
    }
    const go = this.form.querySelector("[data-ds-export-go]");
    go.disabled = true;
    const label = go.textContent;
    go.textContent = o.asJob ? "Starting…" : "Exporting…";
    try {
      if (o.asJob) {
        const r = await fetch("/api/v1/dataspace/table/export-jobs", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ path, format: o.format, delimiter: o.delimiter, header_case: o.header_case }),
        });
        const body = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error((body && body.detail) || "HTTP " + r.status);
        okEl.innerHTML = "The export has started. The file will be on <a href=\"/runs/" + encodeURIComponent(body.instance_id) +
          '">the page of its run</a>.';
        okEl.hidden = false;
      } else {
        const q = new URLSearchParams({ path, format: o.format, delimiter: o.delimiter, header_case: o.header_case });
        if (o.limit) q.set("limit", String(o.limit));
        const r = await fetch("/api/v1/dataspace/table/export?" + q.toString(), { credentials: "same-origin" });
        if (!r.ok) {
          const body = await r.json().catch(() => ({}));
          throw new Error((body && body.detail) || "HTTP " + r.status);
        }
        const blob = await r.blob();
        const cd = r.headers.get("Content-Disposition") || "";
        const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
        const name = m ? decodeURIComponent(m[1]) : "export." + o.format;
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = name;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
        const n = r.headers.get("X-Ovid2-Export-Rows");
        okEl.textContent = "Downloaded " + name + (n ? " (" + fmtInt(n) + " rows)" : "") + ".";
        okEl.hidden = false;
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      go.disabled = false;
      go.textContent = label;
    }
  }
}

// ------------------------------------------------------------------ boot

function boot() {
  const el = document.getElementById("ds-boot");
  if (!el) return;
  let data = {};
  try { data = JSON.parse(el.textContent || "{}"); } catch (_e) { data = {}; }
  const explorer = new DataSpaceExplorer(data);
  explorer.init();
  window.ovid2DataSpace = explorer;
  // Agent Ovid (llm_panel.js open_page / ui_context): navigate in place and
  // read the page's paths and names - never row values.
  window.Ovid2DataSpace = {
    navigate: (path, opts) => explorer.navigate(path, { tab: (opts && opts.tab) || null }),
    current: () => explorer.current || "/",
    accounts: () => explorer.accounts.map((a) => a.name),
    context: () => explorer.assistantContext(),
  };
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
else boot();
