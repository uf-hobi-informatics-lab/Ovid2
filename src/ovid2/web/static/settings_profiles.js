/*
 * Settings profiles: the list (/settings/profiles) and the form of one
 * profile (/settings/profiles?name=…).
 *
 * Both work through /api/v1/settings/profiles only. The list saves the
 * current settings as a new profile. The form edits a profile as fields or
 * as YAML, saves it, shows what applying it would change, and applies it.
 * Saving stores a document; nothing in the installation changes until Apply.
 */

import { mountSchemaForm } from "/static/schema_form.js";

const $ = (id) => document.getElementById(id);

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

function detailText(result) {
  const detail = result.data && result.data.detail;
  if (typeof detail === "string") return detail;
  if (detail && detail.error) return detail.error + (detail.rolled_back ? " The previous state was restored." : "");
  return "The request failed (" + result.status + ").";
}

const say = window.Ovid2Say;
const ok = (text) => say(text, "ok");
const fail = (text) => say(text, "error");

/* ------------------------------------------------------------- the list */

function bootList() {
  const names = JSON.parse($("sp-names").textContent);
  const form = document.querySelector("[data-capture-form]");
  const wrong = document.querySelector("[data-capture-error]");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = $("sp-capture-name").value.trim();
    if (names.includes(name) && !window.confirm("Replace the profile '" + name + "' with the current settings?")) return;
    const result = await api("POST", "/" + encodeURIComponent(name) + ":capture", { description: $("sp-capture-desc").value.trim() });
    if (result.ok) { window.location.assign("/settings/profiles?name=" + encodeURIComponent(name)); return; }
    wrong.textContent = detailText(result);
    wrong.hidden = false;
  });
}

/* -------------------------------------------------- the form of a profile */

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

const SEVERITY = { error: ["Error", "severity-error"], blocker: ["Blocker", "severity-error"], warning: ["Warning", "severity-warning"] };

async function bootEditor() {
  const profile = $("profile-editor").dataset.name;
  const { choices, labels } = JSON.parse($("sp-choices").textContent);
  const labelFor = (key) => labels[key] || key;
  const state = { doc: {}, tab: "form", sha: null, authOff: false };
  let yamlLib = null;
  let editor = null;
  let form = null;

  function choicesFor(path) {
    const parts = path.split(".");
    for (const [pattern, key] of CHOICE_PATHS) {
      const want = pattern.split(".");
      if (want.length === parts.length && want.every((seg, i) => seg === "*" || seg === parts[i])) {
        return choices[key] || [];
      }
    }
    return null;
  }

  async function yaml() {
    if (!yamlLib) yamlLib = await import("/static/yaml_editor.js");
    return yamlLib;
  }

  function cell(text, cls) {
    const node = document.createElement("td");
    node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function row(...cells) {
    const node = document.createElement("tr");
    node.append(...cells);
    return node;
  }
  const place = (path) => path.split(".").filter(Boolean).map(labelFor).join(" / ") || "The profile";

  function shown(value) {
    if (value === null || value === undefined || value === "") return "Not set";
    if (typeof value === "boolean") return value ? "Yes" : "No";
    return typeof value === "object" ? JSON.stringify(value) : String(value);
  }

  function renderIssues(issues) {
    $("sp-issues").querySelector("tbody").replaceChildren(...(issues || []).map((issue) => {
      const [word, cls] = SEVERITY[issue.severity] || [issue.severity, ""];
      const badge = document.createElement("span");
      badge.className = "badge " + cls;
      badge.textContent = word;
      const first = cell("");
      first.append(badge);
      return row(first, cell(place(issue.path)), cell(issue.message));
    }));
    $("sp-issues").hidden = !(issues || []).length;
  }

  function renderChanges(section, changes) {
    section.querySelector("tbody").replaceChildren(...changes.map((change) => (
      row(cell(place(change.path)), cell(shown(change.before), "pg-wrap"), cell(shown(change.after), "pg-wrap"))
    )));
    section.querySelector(".table-wrap").hidden = !changes.length;
  }

  function resetPreview() {
    state.sha = null;
    $("sp-status").textContent = "";
    for (const id of ["sp-diff", "sp-runtime"]) $(id).hidden = true;
    $("sp-apply").disabled = true;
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
        fail("The YAML has a syntax error. Fix it before you switch to the form.");
        return;
      }
    }
    state.tab = tab;
    for (const button of document.querySelectorAll("#profile-editor .page-tab")) {
      button.setAttribute("aria-selected", String(button.dataset.tab === tab));
    }
    for (const panel of document.querySelectorAll("#profile-editor [data-panel]")) panel.hidden = panel.dataset.panel !== tab;
  }

  async function saveProfile() {
    const body = state.tab === "yaml" && editor ? { yaml: editor.getValue() } : { doc: form.getValue() };
    const result = await api("PUT", "/" + encodeURIComponent(profile), body);
    if (!result.ok) { fail(detailText(result)); return false; }
    $("sp-yaml-text").value = result.data.yaml;
    if (editor) editor.setValue(result.data.yaml);
    if (result.data.doc) { state.doc = result.data.doc; form.setValue(state.doc); }
    renderIssues(result.data.issues);
    say("");
    resetPreview();
    $("sp-status").textContent = "Saved." + (result.data.comments_lost ? " Comments in the YAML were dropped." : "");
    return true;
  }

  async function previewProfile() {
    if (!(await saveProfile())) return;
    const result = await api("POST", "/" + encodeURIComponent(profile) + ":preview", {});
    if (!result.ok) { fail(detailText(result)); return; }
    const data = result.data;
    state.sha = data.sha;
    state.authOff = data.requires_auth_confirm;
    renderIssues(data.issues);
    renderChanges($("sp-diff"), data.changes);
    renderChanges($("sp-runtime"), data.runtime_pending);
    $("sp-nochange").hidden = data.changes.length > 0;
    $("sp-runtime").hidden = data.runtime_pending.length === 0;
    $("sp-auth-off").hidden = !data.requires_auth_confirm;
    $("sp-auth-confirm").checked = false;
    $("sp-diff").hidden = false;
    $("sp-apply").disabled = data.blocked || data.changes.length === 0 || data.requires_auth_confirm;
    if (data.blocked) fail("This profile cannot be applied until its errors and blockers are fixed.");
    $(data.blocked ? "sp-issues" : "sp-diff").scrollIntoView({ block: "start" });
  }

  async function applyProfile() {
    const result = await api("POST", "/" + encodeURIComponent(profile) + ":apply",
      { sha: state.sha, confirm_auth_off: state.authOff && $("sp-auth-confirm").checked });
    if (result.status === 202) {
      say(window.Ovid2Words.waiting(result.data.detail.approval_id));
      return;
    }
    if (result.status === 409) { resetPreview(); fail("The settings changed since this preview. Preview the changes again."); return; }
    if (!result.ok) {
      const detail = result.data && result.data.detail;
      if (detail && detail.issues) renderIssues(detail.issues);
      fail(detailText(result));
      return;
    }
    const restart = result.data.restart.length ? " Restart: " + result.data.restart.join(", ") + "." : "";
    $("sp-active").hidden = false;
    resetPreview();
    ok("Applied. The settings from before were saved as '" + result.data.snapshot + "'." + restart);
  }

  const [schema, stored] = await Promise.all([api("GET", "/schema"), api("GET", "/" + encodeURIComponent(profile))]);
  for (const result of [schema, stored]) if (!result.ok) { fail(detailText(result)); return; }
  state.doc = stored.data.doc || {};
  $("sp-yaml-text").value = stored.data.yaml;
  // The document's own name follows its file, so it is not a field.
  form = mountSchemaForm($("sp-form"), schema.data, state.doc, {
    choicesFor, labelFor, skip: ["name"], onChange: (doc) => { state.doc = doc; resetPreview(); },
  });
  renderIssues(stored.data.issues);
  if (!stored.data.doc) selectTab("yaml");

  for (const button of document.querySelectorAll("#profile-editor .page-tab")) button.addEventListener("click", () => selectTab(button.dataset.tab));
  $("sp-edit").addEventListener("submit", (event) => { event.preventDefault(); saveProfile(); });
  $("sp-preview").addEventListener("click", previewProfile);
  $("sp-apply").addEventListener("click", applyProfile);
  $("sp-auth-confirm").addEventListener("change", () => { $("sp-apply").disabled = !$("sp-auth-confirm").checked; });
}

if ($("profile-editor")) bootEditor();
else if ($("profiles-page")) bootList();
