/* Agent Ovid and the form on the current page (window.Ovid2PageForm).
 *
 * ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
 * ("Editing the page in front of the user").
 *
 * Every editable page marks its form ``data-assistant-form``; forbidden
 * surfaces (secrets, users, install, approvals, members, sign-in) mark it
 * ``data-assistant-form="off"`` (pinned by test_assistant_form_coverage.py).
 *
 *   outline()        what the model may see: the form's action, the page
 *                    title and each *relevant* field (name, label, type,
 *                    value, options). Secrets (password / sec_* /
 *                    csrf_token), hidden inputs, files, buttons and fields
 *                    hidden by the U1 visibility rules are left out.
 *   check(fields)    re-validates a fill_form call against the live DOM:
 *                    the field is in the outline, a select / radio takes an
 *                    existing option (U2), a checkbox a boolean, text its
 *                    pattern / maxlength. Returns "" or the reason.
 *   apply(fields)    sets the fields, fires input / change, re-runs U1
 *                    visibility and highlights each changed field ("Changed
 *                    by Agent Ovid"). Returns the previous values (Undo).
 *   restore(before)  puts the previous values back and clears the marks.
 *   setField / isSecret / mark / rowOf   shared with assistant_draft.js.
 *
 * This file never submits a form, clicks a control or fetches anything:
 * only a person saves (test_assistant_never_submits.py).
 */
(function () {
  "use strict";

  var MAX_FIELDS = 60, MAX_OPTIONS = 50, MAX_VALUE = 200;
  var SKIP_TYPES = ["hidden", "submit", "button", "reset", "image", "file", "password"];
  var NAME = /^[A-Za-z0-9_.:\[\]-]{1,80}$/;
  var CHANGED = "assistant-changed";
  // What holds one field: its name, its "?" and its control.
  var ROW = ".form-row, .pg-field, .pg-box--field, .field";

  function clean(text, max) {
    return String(text == null ? "" : text).replace(/[<>]/g, " ").replace(/\s+/g, " ").trim().slice(0, max);
  }

  function fire(el) {
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function isSecret(el, name) {
    name = name || el.name || "";
    return el.type === "password" || /^sec_/.test(name) || name === "csrf_token" ||
      el.getAttribute("autocomplete") === "current-password" || el.getAttribute("autocomplete") === "new-password";
  }

  function form() {
    var forms = document.querySelectorAll('#main form[data-assistant-form]');
    for (var i = 0; i < forms.length; i++) {
      var f = forms[i];
      if (f.getAttribute("data-assistant-form") === "off") return null;
      if ((f.getAttribute("method") || "").toLowerCase() !== "post") continue;
      if (f.closest("[hidden]")) continue;
      return f;
    }
    return null;
  }

  function relevant(el) {
    if (!el.name || !NAME.test(el.name) || el.disabled) return false;
    if (SKIP_TYPES.indexOf(el.type) !== -1 || isSecret(el)) return false;
    if (el.tagName === "BUTTON" || el.tagName === "FIELDSET" || el.tagName === "OUTPUT") return false;
    if (el.closest("[hidden]")) return false;
    if (el.closest('[data-assistant-form="off"]')) return false;
    return true;
  }

  function labelOf(el) {
    var lab = null;
    if (el.id) {
      try { lab = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); } catch (e) { lab = null; }
    }
    if (!lab) lab = el.closest("label");
    if (!lab) {
      var row = el.closest(ROW);
      lab = row ? row.querySelector("label") : null;
    }
    var text = "";
    if (lab) {
      var copy = lab.cloneNode(true);
      Array.prototype.forEach.call(copy.querySelectorAll("button, details, .help-tip, [role=tooltip], input, select, textarea, ." + CHANGED + "-tag"),
        function (n) { n.remove(); });
      text = copy.textContent;
    }
    return clean(text || el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.name, 80);
  }

  // The field's name: the group's own for several radios or boxes (each of
  // those is an option), else the control's.
  function nameOf(els, kind) {
    var group = els.length > 1 && (kind === "radio" || kind === "multi")
      ? els[0].closest("[role=radiogroup][aria-label], [role=group][aria-label]") : null;
    return group ? clean(group.getAttribute("aria-label"), 80) : labelOf(els[0]);
  }

  // Group the relevant controls by name: one entry per field.
  function groups(f) {
    var byName = {}, order = [];
    Array.prototype.forEach.call(f.elements, function (el) {
      if (!relevant(el)) return;
      if (!byName[el.name]) { byName[el.name] = []; order.push(el.name); }
      byName[el.name].push(el);
    });
    return { byName: byName, order: order };
  }

  function kindOf(els) {
    var el = els[0];
    if (el.type === "radio") return "radio";
    if (el.type === "checkbox") return els.length > 1 ? "multi" : "checkbox";
    if (el.tagName === "SELECT") return el.multiple ? "multi" : "select";
    if (el.tagName === "TEXTAREA") return "textarea";
    return el.type || "text";
  }

  function optionsOf(els, kind) {
    var opts = [];
    if (els[0].tagName === "SELECT") {
      Array.prototype.forEach.call(els[0].options, function (o) {
        if (!o.disabled) opts.push({ value: o.value, label: clean(o.textContent, 80) });
      });
    } else if (kind === "radio" || kind === "multi") {
      els.forEach(function (e) { opts.push({ value: e.value, label: labelOf(e) }); });
    }
    return opts;
  }

  function valueOf(els, kind) {
    var el = els[0];
    if (kind === "radio") {
      var on = els.filter(function (e) { return e.checked; })[0];
      return on ? on.value : "";
    }
    if (kind === "checkbox") return !!el.checked;
    if (kind === "multi") {
      if (el.tagName === "SELECT") {
        return Array.prototype.filter.call(el.options, function (o) { return o.selected; }).map(function (o) { return o.value; });
      }
      return els.filter(function (e) { return e.checked; }).map(function (e) { return e.value; });
    }
    return el.value;
  }

  function outline() {
    var f = form();
    if (!f) return null;
    var g = groups(f);
    var fields = [];
    g.order.slice(0, MAX_FIELDS).forEach(function (name) {
      var els = g.byName[name], kind = kindOf(els), v = valueOf(els, kind);
      var entry = { name: name, label: nameOf(els, kind), type: kind };
      if (Array.isArray(v)) entry.value = v.slice(0, MAX_OPTIONS).map(function (x) { return clean(x, MAX_VALUE); });
      else if (typeof v === "boolean") entry.value = v;
      else entry.value = clean(v, MAX_VALUE);
      if (els.some(function (e) { return e.required; })) entry.required = true;
      if (els[0].readOnly) entry.readonly = true;
      var opts = optionsOf(els, kind);
      if (opts.length) {
        entry.options = opts.slice(0, MAX_OPTIONS).map(function (o) {
          return { value: clean(o.value, MAX_VALUE), label: o.label };
        });
      }
      fields.push(entry);
    });
    var h1 = document.querySelector("#main h1");
    var action;
    try { action = new URL(f.getAttribute("action") || window.location.pathname, window.location.href).pathname; }
    catch (e) { action = window.location.pathname; }
    return { action: clean(action, 200), title: clean(h1 ? labelText(h1) : document.title, 120), fields: fields };
  }

  function labelText(node) {
    var copy = node.cloneNode(true);
    Array.prototype.forEach.call(copy.querySelectorAll("button, details, .help-tip, [role=tooltip]"), function (n) { n.remove(); });
    return copy.textContent;
  }

  function truthy(v) {
    return v === true || ["1", "true", "yes", "on"].indexOf(String(v).toLowerCase()) >= 0;
  }

  function patternOk(el, v) {
    var p = el.getAttribute("pattern");
    if (!p || v === "") return true;
    try { return new RegExp("^(?:" + p + ")$", "u").test(v); } catch (e) { return true; }
  }

  // "" when ``fields`` ({name: value}) may be applied to the live form.
  function check(fields) {
    var f = form();
    if (!f) return "this page has no form Agent Ovid may fill";
    if (!fields || typeof fields !== "object" || Array.isArray(fields)) return "fields must be an object";
    var names = Object.keys(fields);
    if (!names.length) return "nothing to change";
    if (names.length > 30) return "too many fields at once";
    var g = groups(f);
    for (var i = 0; i < names.length; i++) {
      var name = names[i], v = fields[name], els = g.byName[name];
      if (!els) return "there is no field \u201c" + clean(name, 80) + "\u201d you can change on this page";
      var kind = kindOf(els), el = els[0];
      if (el.readOnly) return labelOf(el) + " is read-only";
      if (kind === "checkbox") {
        if (typeof v !== "boolean") return labelOf(el) + " takes true or false";
        continue;
      }
      if (kind === "multi") {
        if (!Array.isArray(v) || v.length > MAX_OPTIONS) return labelOf(el) + " takes a list of options";
        var allowed = optionsOf(els, kind).map(function (o) { return o.value; });
        for (var j = 0; j < v.length; j++) {
          if (allowed.indexOf(String(v[j])) === -1) return "\u201c" + clean(v[j], 80) + "\u201d is not an option of " + labelOf(el);
        }
        continue;
      }
      if (typeof v !== "string" && typeof v !== "number") return labelOf(el) + " takes text";
      var s = String(v);
      if (kind === "select" || kind === "radio") {
        var opts = optionsOf(els, kind).map(function (o) { return o.value; });
        if (opts.indexOf(s) === -1) return "\u201c" + clean(s, 80) + "\u201d is not an option of " + labelOf(el);
        continue;
      }
      if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(s)) return labelOf(el) + ": control characters are not allowed";
      var max = el.maxLength > 0 ? el.maxLength : 10000;
      if (s.length > max) return labelOf(el) + " is at most " + max + " characters";
      if (!patternOk(el, s)) return "\u201c" + clean(s, 80) + "\u201d is not a valid " + labelOf(el);
    }
    return "";
  }

  function setField(f, name, value) {
    var els = Array.prototype.filter.call(f.elements, function (e) { return e.name === name; });
    var applied = false;
    var list = Array.isArray(value) ? value.map(String) : null;
    els.forEach(function (el) {
      if (isSecret(el, name)) return;
      if (el.type === "radio") {
        if (el.value === String(value)) { el.checked = true; applied = true; fire(el); }
        return;
      }
      if (el.type === "checkbox") {
        el.checked = list ? list.indexOf(el.value) >= 0 : truthy(value);
        applied = true; fire(el);
        return;
      }
      if (el.tagName === "SELECT") {
        if (el.multiple && list) {
          Array.prototype.forEach.call(el.options, function (o) { o.selected = list.indexOf(o.value) >= 0; });
          applied = true; fire(el);
          return;
        }
        var v = String(value);
        var opt = Array.prototype.find.call(el.options, function (o) { return o.value === v; });
        if (!opt) return;
        el.value = v; applied = true; fire(el);
        return;
      }
      el.value = String(value); applied = true; fire(el);
    });
    return applied;
  }

  // The part of the page that shows a field. What the panel of a flow's side
  // holds shows in the side's box (static/flow_form.js).
  function rowOf(el) {
    var panel = el.closest("[data-flow-panel]");
    if (panel) return document.querySelector('[data-flow-box="' + CSS.escape(panel.dataset.flowPanel) + '"]');
    return el.closest(ROW + ", tr") || null;
  }

  function mark(f, name) {
    Array.prototype.forEach.call(f.elements, function (el) {
      if (el.name !== name || isSecret(el, name)) return;
      el.classList.add(CHANGED);
      var row = rowOf(el);
      if (!row) return;
      row.classList.add(CHANGED);
      if (row.querySelector("." + CHANGED + "-tag")) return;
      var tag = document.createElement("span");
      tag.className = CHANGED + "-tag";
      tag.textContent = "Changed by Agent Ovid";
      (row.querySelector(".pg-field-label, .pg-box-label") || row.querySelector("label") || row).appendChild(tag);
    });
  }

  function unmark(f, name) {
    Array.prototype.forEach.call(f.elements, function (el) {
      if (el.name !== name) return;
      el.classList.remove(CHANGED);
      var row = rowOf(el);
      if (!row) return;
      row.classList.remove(CHANGED);
      var tag = row.querySelector("." + CHANGED + "-tag");
      if (tag) tag.remove();
    });
  }

  function refreshVisibility() {
    if (!window.Ovid2Visibility) return;
    document.querySelectorAll("[data-visibility-root]").forEach(function (root) {
      try { window.Ovid2Visibility.refresh(root); } catch (e) { /* visibility is advisory */ }
    });
  }

  function snapshotOf(f, name) {
    var g = groups(f), els = g.byName[name];
    if (!els) return { name: name, value: "", marked: false };
    return { name: name, value: valueOf(els, kindOf(els)), marked: els[0].classList.contains(CHANGED) };
  }

  function actionOf(f) {
    try { return new URL(f.getAttribute("action") || window.location.pathname, window.location.href).pathname; }
    catch (e) { return window.location.pathname; }
  }

  // Apply a checked fill; returns {action, fields: [snapshot…]} for Undo.
  function apply(fields) {
    var f = form();
    var before = { action: actionOf(f), path: window.location.pathname, fields: [] };
    Object.keys(fields).forEach(function (name) { before.fields.push(snapshotOf(f, name)); });
    Object.keys(fields).forEach(function (name) {
      if (setField(f, name, fields[name])) mark(f, name);
    });
    refreshVisibility();
    var first = Array.prototype.find.call(f.elements, function (el) { return el.classList.contains(CHANGED); });
    first = (first && rowOf(first)) || first;
    if (first && first.scrollIntoView) {
      try { first.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (e) { /* ignore */ }
    }
    return before;
  }

  // Undo: "" when restored, else the reason (the page changed since).
  function restore(before) {
    var f = form();
    if (!f || !before || actionOf(f) !== before.action || window.location.pathname !== before.path) {
      return "that form is no longer open";
    }
    (before.fields || []).forEach(function (s) {
      setField(f, s.name, s.value);
      if (!s.marked) unmark(f, s.name);
    });
    refreshVisibility();
    return "";
  }

  window.Ovid2PageForm = {
    form: form,
    outline: outline,
    check: check,
    apply: apply,
    restore: restore,
    setField: setField,
    isSecret: isSecret,
    mark: mark,
    rowOf: rowOf,
    labelOf: labelOf
  };
})();
