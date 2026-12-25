/*
 * Pipeline navigator — graphical Data Space picker (input / output).
 *
 * A lazy tree of the workspace's storage accounts, browsed through
 * ``GET /api/v1/dataspace?path=/<account>/<…>`` (the same listing as the
 * Data Space page). What can be chosen depends on the account's *pick
 * rule* (``account.meta.pick``, set server-side from the storage type):
 *
 *   schema   warehouses (snowflake / postgres / mssql / databricks): only a
 *            ``DATABASE/SCHEMA`` can be chosen — a database only opens, a
 *            schema is a leaf, tables are not listed;
 *   folder   folder stores (disc / s3 / azure_blob / gcs): any folder,
 *            the account root included; files are not listed;
 *   file     file stores (Access): a database file; folders only open.
 *
 * Read-only accounts are hidden from an output picker (UI rule U1). The
 * choice is reported to ``onPick({connection, path, label, type})``; the
 * caller turns it into an address (``POST /addresses:resolve``).
 */

import { api, esc, enc } from "/static/atlas/util.js";
import { logoSvg, logoForType } from "/static/logos.js";

/* ``rule`` × depth (levels below the account) → what an entry may do. */
export function entryRole(rule, entry, depth) {
  if (entry.kind === "table") return "hide";
  if (rule === "schema") {
    if (entry.kind !== "dir") return "hide";
    return depth === 1 ? "pick" : depth === 0 ? "open" : "hide";
  }
  if (rule === "file") return entry.kind === "file" ? "pick" : entry.kind === "dir" ? "open" : "hide";
  return entry.kind === "dir" ? "open+pick" : "hide";
}

/* Can the account root itself be chosen? */
export function rootPickable(rule) {
  return rule === "folder";
}

export class DsPicker {
  /**
   * @param {HTMLElement} host
   * @param {{role: string, accounts: Array<object>, current?: {connection: string, path: string}, onPick: Function}} opts
   */
  constructor(host, { role, accounts, current, onPick }) {
    this.host = host;
    this.role = role;
    this.onPick = onPick;
    this.current = current || null;
    this.accounts = accounts.filter((a) => role !== "output" || !a.meta.read_only);
    this.render();
  }

  render() {
    if (!this.accounts.length) {
      this.host.innerHTML = '<p class="pg-none">No storage account' + (this.role === "output" ? " you can write to" : "") + ".</p>";
      return;
    }
    this.host.innerHTML = '<ul class="atl-tree" role="tree" aria-label="' + esc(this.role + " location") + '">' +
      this.accounts.map((a) => this.nodeHtml({
        conn: a.name, type: a.meta.type, rule: a.meta.pick || "folder", path: "", name: a.name, depth: -1,
        role: rootPickable(a.meta.pick || "folder") ? "open+pick" : "open", logo: logoForType(a.meta.type),
      })).join("") + "</ul>";
    this.host.onclick = (e) => this.onClick(e);
    this.mark();
  }

  nodeHtml(n) {
    const open = n.role.includes("open");
    const pick = n.role.includes("pick");
    return '<li role="treeitem" class="atl-tnode" data-conn="' + esc(n.conn) + '" data-type="' + esc(n.type) + '" data-rule="' + esc(n.rule) +
      '" data-path="' + esc(n.path) + '" data-depth="' + n.depth + '"' + (open ? ' aria-expanded="false"' : "") + ">" +
      '<div class="atl-trow">' +
      (open ? '<button type="button" class="atl-tchev" data-assistant-control="off" data-t-open aria-label="Open ' + esc(n.name) + '">' + logoSvg("chevron", 12) + "</button>" : '<span class="atl-tchev is-leaf"></span>') +
      '<span class="atl-tlogo" aria-hidden="true">' + logoSvg(n.logo, 15) + "</span>" +
      '<button type="button" class="atl-tname" data-assistant-control="off" ' + (pick ? "data-t-pick" : "data-t-open") + ">" + esc(n.name) + "</button>" +
      (pick ? '<button type="button" class="atl-tpick" data-assistant-control="off" data-t-pick title="' + esc("Use as " + this.role) + '">Use</button>' : "") +
      '</div><ul role="group" class="atl-tkids" hidden></ul></li>';
  }

  async onClick(e) {
    const li = e.target.closest(".atl-tnode");
    if (!li || !this.host.contains(li)) return;
    if (e.target.closest("[data-t-pick]")) { this.pick(li); return; }
    if (e.target.closest("[data-t-open]")) await this.toggle(li);
  }

  pick(li) {
    const conn = li.dataset.conn, path = li.dataset.path;
    this.current = { connection: conn, path };
    this.mark();
    this.onPick({ connection: conn, path, type: li.dataset.type, label: conn + ":" + (path || "/") });
  }

  async toggle(li) {
    const kids = li.querySelector(":scope > .atl-tkids");
    const open = li.getAttribute("aria-expanded") === "true";
    if (open) { li.setAttribute("aria-expanded", "false"); kids.hidden = true; return; }
    li.setAttribute("aria-expanded", "true");
    kids.hidden = false;
    if (li.dataset.loaded) return;
    kids.innerHTML = '<li class="atl-tmsg small">Loading…</li>';
    const conn = li.dataset.conn, rule = li.dataset.rule, depth = Number(li.dataset.depth) + 1;
    let L;
    try { L = await api("GET", "/dataspace?path=" + enc("/" + conn + (li.dataset.path ? "/" + li.dataset.path : ""))); }
    catch (err) { kids.innerHTML = '<li class="atl-tmsg is-err small">' + esc(err.message) + "</li>"; return; }
    li.dataset.loaded = "1";
    if (L.supported === false) { kids.innerHTML = '<li class="atl-tmsg small">' + esc(L.message || "Browsing is not supported here.") + "</li>"; return; }
    const prefix = "/" + conn + "/";
    const rows = (L.entries || []).map((en) => {
      const role = entryRole(rule, en, depth);
      if (role === "hide") return "";
      const rel = en.path.startsWith(prefix) ? en.path.slice(prefix.length) : en.path.replace(/^\/+/, "");
      const logo = en.kind === "file" ? "file" : rule === "schema" ? (depth === 1 ? "schema" : "postgres") : "folder";
      return this.nodeHtml({ conn, type: li.dataset.type, rule, path: rel, name: en.name, depth, role, logo });
    }).join("");
    kids.innerHTML = rows || '<li class="atl-tmsg small">' + (rule === "schema" && depth === 1 ? "No schemas here." : "Nothing to choose here.") + "</li>";
    this.mark();
  }

  mark() {
    const c = this.current;
    for (const li of this.host.querySelectorAll(".atl-tnode")) {
      const on = !!c && li.dataset.conn === c.connection && li.dataset.path === (c.path || "") && !!li.querySelector(":scope > .atl-trow [data-t-pick]");
      li.classList.toggle("is-picked", on);
      li.setAttribute("aria-selected", String(on));
    }
  }
}
