/* Agent Ovid and the controls on the current page (window.Ovid2PageControls).
 *
 * ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
 * (Amendment 2026-12-20b, "Pressing page controls").
 *
 * A control is offered to the assistant only when its markup says so:
 *
 *   data-assistant-control="<name>"   kebab-case, unique on the page (or
 *                                     "off": never offered)
 *   data-assistant-item="<id>"        one of several controls sharing a
 *                                     name (a lane's fold, a card's Test)
 *   data-assistant-control-kind="probe"   a Test / Refresh / Count button:
 *                                     reads, writes nothing
 *   data-assistant-undo="<name>"      the control that reverses this one
 *
 * Every button / summary / tab / view checkbox in a template declares the
 * marker, on or off (test_assistant_control_coverage.py). Save, Run, Delete,
 * Cancel, approvals and every submit are "off": only a person presses them.
 *
 *   outline()                  what the model may see: each live control's
 *                              name, label, kind, state, items and options.
 *                              Labels are the control's own text — never
 *                              table cells or sample rows.
 *   check(args)                re-validates a press_control call against the
 *                              live DOM. Returns "" or the reason.
 *   press(args)                applies it; returns {before, outcome}.
 *   restore(before)            Undo. Returns "" or why it can't.
 *
 * Kinds are inferred from the element, never taken from the model:
 * checkbox / radio / aria-pressed -> toggle, details / summary ->
 * disclosure, role=tab -> tab, select -> choice, else press (or probe).
 *
 * The one place assistant code activates a control is activate() below:
 * it dispatches a click on a type="button" button, a checkbox / radio or a
 * tab. It never submits a form (test_assistant_never_submits.py).
 */
(function () {
  "use strict";

  var MAX_CONTROLS = 80, MAX_ITEMS = 40, MAX_OPTIONS = 40;
  var NAME = /^[a-z][a-z0-9-]{1,63}$/;
  var ITEM = /^[A-Za-z0-9_.:\/$ -]{1,128}$/;
  var STATES = ["on", "off", "open", "closed"];
  var SEL = "[data-assistant-control]";
  // The only buttons that may be "probe": they read and write nothing.
  // Pinned by test_assistant_control_coverage.py (PROBE_ATTRS there).
  var PROBE_ATTRS = /^data-(test-[a-z-]+|ds-refresh-list|ds-refresh-table|ds-count|ds-sample-reload)$/;

  function clean(text, max) {
    return String(text == null ? "" : text).replace(/[<>]/g, " ").replace(/\s+/g, " ").trim().slice(0, max);
  }

  function nameOf(el) { return el.getAttribute("data-assistant-control") || ""; }
  function itemOf(el) { return el.getAttribute("data-assistant-item"); }
  function isProbe(el) { return el.getAttribute("data-assistant-control-kind") === "probe"; }

  function probeAllowed(el) {
    for (var i = 0; i < el.attributes.length; i++) {
      var n = el.attributes[i].name;
      if (PROBE_ATTRS.test(n)) return true;
    }
    return false;
  }

  // A form field of an editing form belongs to fill_form, not here.
  function inEditForm(el) {
    var f = el.closest("form");
    if (!f) return false;
    if ((f.getAttribute("method") || "").toLowerCase() !== "post") return false;
    return el.tagName === "SELECT" || (el.tagName === "INPUT" && !!el.name);
  }

  function kindOf(el) {
    if (isProbe(el)) return "probe";
    if (el.tagName === "DETAILS" || el.tagName === "SUMMARY") return "disclosure";
    if (el.tagName === "INPUT" && (el.type === "checkbox" || el.type === "radio")) return "toggle";
    if (el.tagName === "SELECT") return "choice";
    if (el.getAttribute("role") === "tab") return "tab";
    if (el.hasAttribute("aria-pressed")) return "toggle";
    return "press";
  }

  function detailsOf(el) { return el.tagName === "DETAILS" ? el : el.closest("details"); }

  function stateOf(el) {
    var k = kindOf(el);
    if (k === "disclosure") { var d = detailsOf(el); return d && d.open ? "open" : "closed"; }
    if (k === "toggle") {
      if (el.tagName === "INPUT") return el.checked ? "on" : "off";
      return el.getAttribute("aria-pressed") === "true" ? "on" : "off";
    }
    if (k === "tab") return el.getAttribute("aria-selected") === "true" ? "on" : "off";
    if (k === "choice") return clean(el.value, 128);
    if (el.hasAttribute("aria-expanded")) return el.getAttribute("aria-expanded") === "true" ? "open" : "closed";
    // A tree label: the state of its own tree item (folders, not tables).
    var host = el.closest('[role="treeitem"]');
    if (host && host.hasAttribute("aria-expanded")) {
      return host.getAttribute("aria-expanded") === "true" ? "open" : "closed";
    }
    return null;
  }

  function labelOf(el) {
    var text = el.getAttribute("aria-label") || "";
    if (!text) {
      var target = el.tagName === "DETAILS" ? el.querySelector("summary") : el;
      if (target && el.tagName === "INPUT") {
        var lab = el.closest("label");
        text = lab ? lab.textContent : "";
      } else if (target && el.tagName !== "SELECT") {
        var copy = target.cloneNode(true);
        Array.prototype.forEach.call(copy.querySelectorAll(".help-tip, [role=tooltip], svg, script, style"),
          function (n) { n.remove(); });
        text = copy.textContent;
      }
    }
    if (!clean(text, 80)) text = el.getAttribute("title") || "";
    return clean(text, 80);
  }

  // Reachable: not hidden / inert / disabled. A control inside a closed
  // <details> menu still counts (press opens the menu first).
  function reachable(el) {
    if (el.disabled || el.closest("[hidden], [inert], [aria-hidden=true]")) return false;
    var off = el.parentElement && el.parentElement.closest('[data-assistant-control="off"]');
    if (off) return false;
    if (el.getClientRects().length) return true;
    var d = el.parentElement && el.parentElement.closest("details:not([open])");
    return !!(d && d.getClientRects().length);
  }

  function live(el) {
    var name = nameOf(el);
    if (name === "off" || !NAME.test(name)) return false;
    if (el.tagName === "BUTTON" && (el.type || "submit") !== "button") return false;
    if (el.tagName === "INPUT" && el.type !== "checkbox" && el.type !== "radio") return false;
    if (inEditForm(el)) return false;
    if (isProbe(el) && !probeAllowed(el)) return false;
    var item = itemOf(el);
    if (item !== null && !ITEM.test(item)) return false;
    return reachable(el);
  }

  function all() {
    return Array.prototype.filter.call(document.querySelectorAll(SEL), live);
  }

  function optionsOf(el) {
    var out = [];
    Array.prototype.forEach.call(el.options || [], function (o) {
      if (!o.disabled && out.length < MAX_OPTIONS) out.push({ value: clean(o.value, 128), label: clean(o.textContent, 60) });
    });
    return out;
  }

  function outline() {
    var byName = {}, order = [];
    all().forEach(function (el) {
      var name = nameOf(el);
      var entry = byName[name];
      if (!entry) {
        if (order.length >= MAX_CONTROLS) return;
        entry = byName[name] = { name: name, kind: kindOf(el), label: labelOf(el) };
        order.push(name);
        var item0 = itemOf(el);
        if (item0 === null) {
          var s = stateOf(el);
          if (s !== null) entry.state = s;
          if (entry.kind === "choice") entry.options = optionsOf(el);
          return;
        }
        entry.items = [];
        entry.label = clean(el.getAttribute("data-assistant-label") || entry.label, 80);
      }
      if (!entry.items) return;   // a second unmarked twin: keep the first
      if (entry.items.length >= MAX_ITEMS) { entry.more = true; return; }
      var it = { id: itemOf(el), label: labelOf(el) };
      var st = stateOf(el);
      if (st !== null) it.state = st;
      entry.items.push(it);
    });
    // A group label for itemised controls is the shared marker label.
    return order.map(function (n) {
      var e = byName[n];
      if (e.items) {
        var first = document.querySelector('[data-assistant-control="' + n + '"][data-assistant-label]');
        if (first) e.label = clean(first.getAttribute("data-assistant-label"), 80);
      }
      return e;
    });
  }

  function find(name, item) {
    var els = all().filter(function (el) { return nameOf(el) === name; });
    if (item !== undefined) els = els.filter(function (el) { return itemOf(el) === item; });
    return els;
  }

  function check(args) {
    if (!args || typeof args !== "object" || Array.isArray(args)) return "arguments must be an object";
    var keys = Object.keys(args);
    for (var i = 0; i < keys.length; i++) {
      if (["control", "item", "state", "value", "note"].indexOf(keys[i]) === -1) return "unknown argument " + keys[i];
    }
    if (typeof args.control !== "string" || !NAME.test(args.control) || args.control === "off") return "bad control name";
    if (args.item !== undefined && (typeof args.item !== "string" || !ITEM.test(args.item))) return "bad item";
    if (args.state !== undefined && STATES.indexOf(args.state) === -1) return "bad state";
    if (args.value !== undefined && (typeof args.value !== "string" || args.value.length > 128 || /[<>]/.test(args.value))) return "bad value";
    if (args.note !== undefined && (typeof args.note !== "string" || args.note.length > 200 || /[<>]/.test(args.note))) return "bad note";
    var els = find(args.control, args.item);
    if (!els.length) {
      var named = find(args.control);
      if (!named.length) return "there is no \u201c" + args.control + "\u201d control on this page";
      return "\u201c" + args.control + "\u201d has no item \u201c" + args.item + "\u201d";
    }
    if (els.length > 1 && args.item === undefined && itemOf(els[0]) !== null) {
      return "say which \u201c" + args.control + "\u201d (item): " +
        els.slice(0, 10).map(function (e) { return itemOf(e); }).join(", ");
    }
    var el = els[0], k = kindOf(el);
    if (k === "choice") {
      if (args.value === undefined) return "choose a value";
      if (!optionsOf(el).some(function (o) { return o.value === args.value; })) return "\u201c" + args.value + "\u201d is not one of its options";
    } else if (args.value !== undefined) {
      return "only a list control takes a value";
    }
    if (args.state !== undefined && (k === "probe" || k === "choice")) return "that control has no on / off state";
    return "";
  }

  // The single activation point. Never a submit button, never a form.
  function activate(el) {
    var ok = (el.tagName === "BUTTON" && el.type === "button") ||
      (el.tagName === "INPUT" && (el.type === "checkbox" || el.type === "radio")) ||
      (el.getAttribute("role") === "tab" && el.tagName !== "A" && !(el.tagName === "BUTTON" && el.type !== "button"));
    if (!ok) throw new Error("not a button");
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
  }

  function openMenus(el) {
    var opened = [];
    var d = el.parentElement && el.parentElement.closest("details:not([open])");
    while (d) {
      d.open = true;
      opened.push(d);
      d = d.parentElement && d.parentElement.closest("details:not([open])");
    }
    return opened;
  }

  function snapshotGroup(name) {
    var snap = [];
    document.querySelectorAll('[data-assistant-control="' + name + '"]').forEach(function (e) {
      snap.push({ item: itemOf(e), state: stateOf(e) });
    });
    return snap;
  }

  function want(stateNow, target) {
    if (target === undefined) return true;
    var on = target === "on" || target === "open";
    var isOn = stateNow === "on" || stateNow === "open";
    return on !== isOn;
  }

  function label(args, el) {
    var l = labelOf(el) || args.control;
    return args.item !== undefined ? l + " (" + clean(args.item, 80) + ")" : l;
  }

  function press(args) {
    var el = find(args.control, args.item)[0];
    var k = kindOf(el);
    var before = { control: args.control, item: args.item, kind: k, state: stateOf(el),
                   group: snapshotGroup(args.control), menus: [] };
    var what = label(args, el);
    if (k === "choice") {
      if (el.value === args.value) return { before: null, outcome: what + " is already \u201c" + args.value + "\u201d" };
      before.menus = openMenus(el);
      el.value = args.value;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return { before: before, outcome: what + " \u2192 \u201c" + args.value + "\u201d" };
    }
    if (k === "disclosure") {
      var d = detailsOf(el);
      if (!want(stateOf(el), args.state || (d.open ? "closed" : "open"))) {
        return { before: null, outcome: what + " is already " + stateOf(el) };
      }
      d.open = !d.open;
      return { before: before, outcome: (d.open ? "Opened " : "Closed ") + what };
    }
    if (args.state !== undefined && !want(stateOf(el), args.state)) {
      return { before: null, outcome: what + " is already " + stateOf(el) };
    }
    if (k === "tab" && stateOf(el) === "on") return { before: null, outcome: what + " is already showing" };
    before.menus = openMenus(el);
    activate(el);
    if (k === "probe") return { before: null, outcome: "Pressed " + what + " (it only reads; nothing is changed)" };
    var after = stateOf(el);
    var undoable = (before.state !== null && after !== before.state) || k === "tab" ||
      !!el.getAttribute("data-assistant-undo");
    var verb = after === "on" ? "Turned on " : after === "off" ? "Turned off " :
      after === "open" ? "Expanded " : after === "closed" ? "Collapsed " : "Pressed ";
    if (k === "tab") verb = "Showing ";
    return { before: undoable ? before : null, outcome: verb + what };
  }

  function byItem(name, item) { return find(name, item === null ? undefined : item)[0] || null; }

  function restore(before) {
    if (!before) return "nothing to undo";
    try {
      var el = byItem(before.control, before.item === undefined ? null : before.item);
      if (!el) return "that control is no longer on the page";
      var wasOn = before.group.filter(function (g) { return g.state === "on" && g.item !== (before.item === undefined ? null : before.item); })[0];
      if (before.kind === "choice") {
        el.value = before.state;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      } else if (before.kind === "disclosure") {
        detailsOf(el).open = before.state === "open";
      } else if (before.kind === "tab") {
        var prevTab = wasOn ? byItem(before.control, wasOn.item) : null;
        if (!prevTab) return "the tab shown before is no longer on the page";
        activate(prevTab);
      } else if (before.state !== null) {
        if (stateOf(el) !== before.state) activate(el);
        // A segmented group (one pressed at a time): press the one that was on.
        if (stateOf(el) !== before.state && wasOn) {
          var other = byItem(before.control, wasOn.item);
          if (other) activate(other);
        }
        if (stateOf(el) !== before.state) return "it did not go back";
      } else {
        var inverse = el.getAttribute("data-assistant-undo");
        var inv = inverse ? find(inverse)[0] : null;
        if (!inv) return "that press can't be undone";
        activate(inv);
      }
      before.menus.forEach(function (m) { m.open = false; });
      return "";
    } catch (e) {
      return (e && e.message) || "error";
    }
  }

  window.Ovid2PageControls = { outline: outline, check: check, press: press, restore: restore };
})();
