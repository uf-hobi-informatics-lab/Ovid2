/*
 * Settings profiles page (/settings/profiles).
 *
 * Works through /api/v1/settings/profiles only: list, open, edit as a form or
 * as YAML, save, preview, apply. Saving stores a document; nothing in the
 * installation changes until Apply.
 */

import { mountSchemaForm } from "/static/schema_form.js";

const $ = (id) => document.getElementById(id);
const CHOICES = JSON.parse($("sp-choices").textContent);

/* Closed value lists by profile path (UI rule U2). `*` matches one segment. */
const CHOICE_PATHS = [
  ["workspaces.*.connections.*.type", "connection_types"],
  ["workspaces.*.engines.*.type", "engine_types"],
  ["workspaces.*.llms.*.provider", "llm_providers"],
  ["workspaces.*.connections.*.secret_ref", "secrets"],
  ["workspaces.*.engines.*.secret_ref", "secrets"],
  ["workspaces.*.llms.*.secret_ref", "secrets"],
  ["settings.notifications.smtp_secret_ref", "secrets"],
  ["settings.defaults.engine", "engines"],
  ["settings.ui.display_timezone", "timezones"],
  ["packs.enabled", "packs"],
];

function choicesFor(path) {
  const parts = path.split(".");
  for (const [pattern, key] of CHOICE_PATHS) {
    const want = pattern.split(".");
    if (want.length === parts.length && want.every((seg, i) => seg === "*" || seg === parts[i])) {
      return CHOICES[key] || [];
    }
  }
  return null;
}

async function api(method, path, body) {
  const options = { method, headers: { Accept: "application/json" }, credentials: "same-origin" };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/api/v1/settings/profiles" + path, options);
  let data = null;
  try { data = await response.json(); } catch (_error) { data = null; }
  return { status: response.status, ok: response.ok, data };
}

function show(id, text) {
  for (const other of ["sp-flash", "sp-error"]) $(other).hidden = true;
  if (text) { $(id).textContent = text; $(id).hidden = false; }
}
const ok = (text) => show("sp-flash", text);
const fail = (text) => show("sp-error", text);

function detailText(result) {
  const detail = result.data && result.data.detail;
  if (typeof detail === "string") return detail;
  if (detail && detail.error) return detail.error + (detail.rolled_back ? " The previous state was restored." : "");
  return "The request failed (" + result.status + ").";
}

function cell(text) {
  const node = document.createElement("td");
  node.textContent = text;
  return node;
}

const shown = (value) => (value === null || value === undefined ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value));

let schema = null;
let yamlLib = null;
let editor = null;
let form = null;
const state = { name: null, doc: {}, tab: "form", sha: null, authOff: false };

async function yaml() {
  if (!yamlLib) yamlLib = await import("/static/yaml_editor.js");
  return yamlLib;
}

async function refreshList() {
  const result = await api("GET", "");
  if (!result.ok) { fail(detailText(result)); return; }
  const data = result.data;
  const body = $("sp-list").querySelector("tbody");
  body.replaceChildren();
  for (const item of data.profiles) {
    const row = document.createElement("tr");
    const open = document.createElement("button");
    open.type = "button";
    open.setAttribute("data-assistant-control", "open-profile");
    open.setAttribute("data-assistant-item", item.name);
    open.textContent = item.name;
    open.addEventListener("click", () => openProfile(item.name));
    const first = document.createElement("td");
    first.append(open);
    const stateCell = document.createElement("td");
    for (const [flag, text] of [[item.active, "active"], [item.automatic, "automatic snapshot"]]) {
      if (!flag) continue;
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = text;
      stateCell.append(badge, " ");
    }
    const actions = document.createElement("td");
    if (!item.active) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.setAttribute("data-assistant-control", "off");
      remove.textContent = "Delete";
      remove.addEventListener("click", () => deleteProfile(item.name));
      actions.append(remove);
    }
    row.append(first, cell(item.description), stateCell, actions);
    body.append(row);
  }
  $("sp-empty").hidden = data.profiles.length > 0;
  $("sp-active").textContent = data.active
    ? "Active profile: " + data.active + (data.modified_since_applied ? " — the installation was modified since it was applied." : " — unchanged since it was applied.")
    : "No profile has been applied yet.";
}

function renderIssues(issues) {
  const body = $("sp-issues").querySelector("tbody");
  body.replaceChildren();
  for (const issue of issues || []) {
    const row = document.createElement("tr");
    row.append(cell(issue.severity), cell(issue.path), cell(issue.message));
    body.append(row);
  }
  $("sp-issues").hidden = !(issues || []).length;
}

function resetPreview() {
  state.sha = null;
  $("sp-diff").hidden = true;
  $("sp-apply").disabled = true;
}

async function openProfile(name) {
  const result = await api("GET", "/" + encodeURIComponent(name));
  if (!result.ok) { fail(detailText(result)); return; }
  show("sp-flash", "");
  state.name = name;
  state.doc = result.data.doc || {};
  $("sp-name").textContent = name;
  $("sp-editor").hidden = false;
  $("sp-yaml-text").value = result.data.yaml;
  if (editor) editor.setValue(result.data.yaml);
  if (form) form.setValue(state.doc);
  else form = mountSchemaForm($("sp-form"), schema, state.doc, { choicesFor, onChange: (doc) => { state.doc = doc; resetPreview(); } });
  renderIssues(result.data.issues);
  resetPreview();
  selectTab(result.data.doc ? state.tab : "yaml");
}

async function selectTab(tab) {
  if (tab === "yaml") {
    const lib = await yaml();
    if (!editor) {
      editor = lib.mountYamlEditor($("sp-yaml-text"), {
        validate: async (text) => {
          const checked = await api("POST", ":validate", { yaml: text });
          return ((checked.data && checked.data.issues) || []).map((issue) => ({ path: issue.path, message: issue.message, severity: issue.severity === "warning" ? "warning" : "error" }));
        },
        onChange: () => resetPreview(),
      });
    }
    if (state.tab === "form" && form) {
      const current = editor.getValue();
      let parsed = null;
      try { parsed = lib.yamlParse(current); } catch (_error) { parsed = null; }
      if (JSON.stringify(parsed) !== JSON.stringify(form.getValue())) editor.setValue(lib.yamlStringify(form.getValue()));
    }
  } else if (state.tab === "yaml" && editor && form) {
    const lib = await yaml();
    try {
      const parsed = lib.yamlParse(editor.getValue());
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) { state.doc = parsed; form.setValue(parsed); }
    } catch (_error) {
      fail("The YAML has a syntax error; fix it before switching to the form.");
      return;
    }
  }
  state.tab = tab;
  for (const button of document.querySelectorAll("#sp-editor .pb-tab")) {
    button.setAttribute("aria-selected", String(button.dataset.tab === tab));
    button.classList.toggle("active", button.dataset.tab === tab);
  }
  for (const panel of document.querySelectorAll("#sp-editor [data-panel]")) panel.hidden = panel.dataset.panel !== tab;
}

async function saveProfile() {
  const body = state.tab === "yaml" && editor ? { yaml: editor.getValue() } : { doc: form.getValue() };
  const result = await api("PUT", "/" + encodeURIComponent(state.name), body);
  if (!result.ok) { fail(detailText(result)); return false; }
  $("sp-yaml-text").value = result.data.yaml;
  if (editor) editor.setValue(result.data.yaml);
  if (result.data.doc) { state.doc = result.data.doc; form.setValue(state.doc); }
  renderIssues(result.data.issues);
  ok("Saved '" + state.name + "'." + (result.data.comments_lost ? " Comments in the YAML were dropped." : ""));
  resetPreview();
  refreshList();
  return true;
}

function fillChanges(table, changes) {
  const body = table.querySelector("tbody");
  body.replaceChildren();
  for (const change of changes) {
    const row = document.createElement("tr");
    row.append(cell(change.section), cell(change.path), cell(shown(change.before)), cell(shown(change.after)));
    body.append(row);
  }
}

async function previewProfile() {
  if (!(await saveProfile())) return;
  const result = await api("POST", "/" + encodeURIComponent(state.name) + ":preview", {});
  if (!result.ok) { fail(detailText(result)); return; }
  const data = result.data;
  state.sha = data.sha;
  state.authOff = data.requires_auth_confirm;
  renderIssues(data.issues);
  fillChanges($("sp-changes"), data.changes);
  fillChanges($("sp-runtime-changes"), data.runtime_pending);
  $("sp-changes").hidden = data.changes.length === 0;
  $("sp-nochange").hidden = data.changes.length > 0 || data.runtime_pending.length > 0;
  $("sp-runtime").hidden = data.runtime_pending.length === 0;
  $("sp-runtime-cmd").textContent = "ovid2 profile apply " + state.name;
  $("sp-auth-off").hidden = !data.requires_auth_confirm;
  $("sp-auth-confirm").checked = false;
  $("sp-diff").hidden = false;
  $("sp-apply").disabled = data.blocked || data.changes.length === 0 || data.requires_auth_confirm;
  if (data.blocked) fail("This profile cannot be applied until the findings marked error or blocker are fixed.");
}

async function applyProfile() {
  const result = await api("POST", "/" + encodeURIComponent(state.name) + ":apply",
    { sha: state.sha, confirm_auth_off: state.authOff && $("sp-auth-confirm").checked });
  const detail = result.data && result.data.detail;
  if (result.status === 202) {
    ok("Waiting for approval: open the Approvals page, approve this request, then apply again.");
    return;
  }
  if (result.status === 409) { fail("The installation changed since this preview. Preview again."); resetPreview(); return; }
  if (!result.ok) {
    if (detail && detail.issues) renderIssues(detail.issues);
    fail(detailText(result));
    return;
  }
  const restart = result.data.restart.length ? " Restart: " + result.data.restart.join(", ") + "." : "";
  ok("Applied '" + state.name + "'. The previous state was saved as '" + result.data.snapshot + "'." + restart);
  resetPreview();
  refreshList();
}

async function deleteProfile(name) {
  if (!window.confirm("Delete the stored profile '" + name + "'? The installation itself is not changed.")) return;
  const result = await api("DELETE", "/" + encodeURIComponent(name));
  if (result.status === 202) { ok("Waiting for approval: approve the deletion on the Approvals page, then delete again."); return; }
  if (!result.ok) { fail(detailText(result)); return; }
  if (state.name === name) { $("sp-editor").hidden = true; state.name = null; }
  ok("Deleted '" + name + "'.");
  refreshList();
}

$("sp-capture").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = $("sp-capture-name").value.trim();
  const result = await api("POST", "/" + encodeURIComponent(name) + ":capture", { description: $("sp-capture-desc").value.trim() });
  if (!result.ok) { fail(detailText(result)); return; }
  $("sp-capture-name").value = "";
  $("sp-capture-desc").value = "";
  ok("Saved the current settings as '" + name + "'.");
  await refreshList();
  openProfile(name);
});
for (const button of document.querySelectorAll("#sp-editor .pb-tab")) button.addEventListener("click", () => selectTab(button.dataset.tab));
$("sp-save").addEventListener("click", saveProfile);
$("sp-preview").addEventListener("click", previewProfile);
$("sp-apply").addEventListener("click", applyProfile);
$("sp-auth-confirm").addEventListener("change", () => { $("sp-apply").disabled = !$("sp-auth-confirm").checked; });

(async () => {
  const result = await api("GET", "/schema");
  if (!result.ok) { fail(detailText(result)); return; }
  schema = result.data;
  refreshList();
})();
