/* Assistant draft mode — fill the page's form from the stored draft.
 *
 * ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
 *
 * base.html renders #assistant-draft-data (the caller's own open draft for
 * this page, validated server-side) when the URL carries
 * ?assistant_draft=<id>. This script:
 *   1. finds the page's form(s) posting to the draft's form_action;
 *   2. sets each pre-filled field (selects only to an existing option —
 *      U2; password / secret fields are never touched);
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

  function fire(el) {
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function isSecret(el, name) {
    return el.type === "password" || /^sec_/.test(name) || name === "csrf_token";
  }

  function setField(form, name, value) {
    var els = Array.prototype.filter.call(form.elements, function (e) { return e.name === name; });
    var applied = false;
    els.forEach(function (el) {
      if (isSecret(el, name)) return;
      var v = String(value);
      if (el.type === "radio") {
        if (el.value === v) { el.checked = true; applied = true; fire(el); }
        return;
      }
      if (el.type === "checkbox") {
        el.checked = ["1", "true", "yes", "on"].indexOf(v.toLowerCase()) >= 0;
        applied = true; fire(el);
        return;
      }
      if (el.tagName === "SELECT") {
        var opt = Array.prototype.find.call(el.options, function (o) { return o.value === v; });
        if (!opt) return;
        el.value = v; applied = true; fire(el);
        return;
      }
      el.value = v; applied = true; fire(el);
    });
    return applied;
  }

  function markMissing(form, name) {
    var hit = null;
    Array.prototype.forEach.call(form.elements, function (el) {
      if (el.name !== name) return;
      el.setAttribute("data-assistant-missing", "");
      var row = el.closest(".form-row, tr, label, .field");
      if (row) row.setAttribute("data-assistant-missing", "");
      if (!hit) hit = el;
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
      Object.keys(values).forEach(function (name) {
        if (!setField(form, name, values[name]) && missing.indexOf(name) < 0) missing.push(name);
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
