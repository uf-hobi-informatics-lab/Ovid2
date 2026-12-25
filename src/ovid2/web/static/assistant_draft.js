/* Assistant draft mode — fill the page's form from the stored draft.
 *
 * ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
 *
 * base.html renders #assistant-draft-data (the caller's own open draft for
 * this page, validated server-side) when the URL carries
 * ?assistant_draft=<id>. This script:
 *   1. finds the page's form(s) posting to the draft's form_action;
 *   2. sets each pre-filled field through Ovid2PageForm.setField (selects
 *      only to an existing option — U2; password / secret fields are never
 *      touched) and highlights it (Ovid2PageForm.mark);
 *   3. marks the still-missing fields (data-assistant-missing) and focuses
 *      the first one;
 *   4. adds a hidden assistant_draft input so the page's own POST records
 *      what was created (that is what a plan verifies);
 *   5. re-runs the U1 visibility rules (Ovid2Visibility.refresh).
 * Nothing is submitted: the human confirms.
 */
(function () {
  "use strict";

  function readDraft() {
    var el = document.getElementById("assistant-draft-data");
    if (!el) return null;
    try { return JSON.parse(el.textContent || "null"); } catch (e) { return null; }
  }

  function targetForms(draft) {
    var all = Array.prototype.slice.call(document.querySelectorAll("#main form"));
    var posts = all.filter(function (f) { return (f.getAttribute("method") || "").toLowerCase() === "post"; });
    var want = draft.form_action || "";
    if (!want) return [];
    return posts.filter(function (f) {
      try {
        return new URL(f.getAttribute("action") || window.location.pathname, window.location.href).pathname === want;
      } catch (e) { return false; }
    });
  }

  // Field setting and the "Changed by Agent Ovid" highlight are shared with
  // fill_form (static/assistant_form.js, loaded first), so a draft-opened
  // page and a live edit behave and look the same.
  function pageForm() { return window.Ovid2PageForm || null; }

  function markMissing(form, name) {
    var hit = null, pf = pageForm();
    Array.prototype.forEach.call(form.elements, function (el) {
      if (el.name !== name) return;
      el.setAttribute("data-assistant-missing", "");
      var row = (pf && pf.rowOf(el)) || el.closest("label");
      if (row) row.setAttribute("data-assistant-missing", "");
      // A location is a hidden input: its box in the flow is what to look at.
      if (!hit) hit = (el.type === "hidden" && row && row.querySelector("[data-flow-open]")) || el;
    });
    return hit;
  }

  function run() {
    var draft = readDraft();
    if (!draft || !/^[A-Za-z0-9]{1,64}$/.test(String(draft.draft_id || ""))) return;
    var forms = targetForms(draft);
    if (!forms.length) return;
    var values = draft.values || {};
    var missing = (draft.missing_fields || []).slice();
    forms.forEach(function (form) {
      var pf = pageForm();
      if (!pf) return;
      Object.keys(values).forEach(function (name) {
        if (pf.setField(form, name, values[name])) pf.mark(form, name);
        else if (missing.indexOf(name) < 0) missing.push(name);
      });
      if (!form.querySelector('input[name="assistant_draft"]')) {
        var hidden = document.createElement("input");
        hidden.type = "hidden";
        hidden.name = "assistant_draft";
        hidden.value = draft.draft_id;
        form.appendChild(hidden);
      }
    });
    if (window.Ovid2Visibility) {
      document.querySelectorAll("[data-visibility-root]").forEach(function (root) {
        try { window.Ovid2Visibility.refresh(root); } catch (e) { /* visibility is advisory */ }
      });
    }
    var first = null;
    forms.forEach(function (form) {
      missing.forEach(function (name) {
        var el = markMissing(form, name);
        if (el && !first && !el.hidden && el.type !== "hidden") first = el;
      });
    });
    if (first) {
      try { first.focus({ preventScroll: false }); } catch (e) { first.focus(); }
    }
  }

  // After the page's own scripts (builders, pickers) have initialised.
  if (document.readyState === "complete") {
    window.setTimeout(run, 50);
  } else {
    window.addEventListener("load", function () { window.setTimeout(run, 50); });
  }
})();
