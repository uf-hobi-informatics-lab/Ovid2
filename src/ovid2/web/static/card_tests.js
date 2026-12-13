/*
 * card_tests.js — the one "Test" / "Test all" handler for index cards.
 *
 * Replaces the near-identical inline scripts that lived in storage.html,
 * warehouses.html and llms.html. Each resource kind keeps its historical
 * hooks (tests and templates rely on them):
 *
 *   connections: button[data-test-connection], row[data-connection-row], cell[data-test-cell]
 *   engines:     button[data-test-engine],     row[data-engine-row],     cell[data-test-cell]
 *   llms:        button[data-test-llm],        row[data-llm-row],        cell[data-llm-cell]
 *   addresses:   button[data-test-address],    row[data-address-row],    cell[data-test-cell]
 *                (probes the location's storage account, from data-connection)
 *
 * "Test all" buttons carry data-test-all="<kind>"; a #test-all-summary flash
 * shows the tally. At most MAX_PARALLEL probes run at once.
 */
(function () {
  "use strict";

  var MAX_PARALLEL = 4;
  var KINDS = {
    connections: { btn: "data-test-connection", row: "data-connection-row", cell: "data-test-cell", api: "connections/", noun: "storage accounts" },
    engines:     { btn: "data-test-engine",     row: "data-engine-row",     cell: "data-test-cell", api: "engines/",     noun: "engines" },
    llms:        { btn: "data-test-llm",        row: "data-llm-row",        cell: "data-llm-cell",  api: "llms/",        noun: "LLM connections" },
    // A location is tested through its storage account (data-connection).
    addresses:   { btn: "data-test-address",    row: "data-address-row",    cell: "data-test-cell", api: "connections/", noun: "locations", via: "data-connection" },
  };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[<>&"']/g, function (c) {
      return { "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function badge(cls, code, msg) {
    return '<span class="badge ' + cls + '" title="' + esc(msg) + '">' + esc(code) + "</span>";
  }
  function cellFor(spec, name) {
    return document.querySelector("[" + spec.cell + '="' + CSS.escape(name) + '"]');
  }

  function buttonFor(spec, name) {
    return document.querySelector("[" + spec.btn + '="' + CSS.escape(name) + '"]');
  }
  // Mark the card's Test button busy (spinner via .is-busy) until the probe settles.
  function setBusy(btn, busy) {
    if (!btn) return;
    btn.classList.toggle("is-busy", busy);
    btn.disabled = busy;
    if (busy) btn.setAttribute("aria-busy", "true"); else btn.removeAttribute("aria-busy");
  }

  function runOne(spec, name, target) {
    var cell = cellFor(spec, name);
    var btn = buttonFor(spec, name);
    target = target || name;
    if (btn && btn.disabled) return Promise.resolve(false);
    setBusy(btn, true);
    if (cell) cell.innerHTML = '<span class="badge status-processing is-testing" title="Testing…">'
      + '<span class="busy-spinner" aria-hidden="true"></span>testing…</span>';
    return fetch("/api/v1/" + spec.api + encodeURIComponent(target) + "/test", {
      method: "POST",
      headers: { Accept: "application/json" },
    })
      .then(function (r) { return r.json().then(function (b) { return { status: r.status, body: b || {} }; }); })
      .then(function (res) {
        var b = res.body;
        if (res.status >= 400) {
          if (cell) cell.innerHTML = badge("severity-error", "error", b.detail || b.message || "HTTP " + res.status);
          return false;
        }
        var ok = !!b.ok;
        var cls = ok ? "severity-ok"
          : (b.code === "not_implemented" || b.code === "skipped") ? "severity-warning" : "severity-error";
        if (cell) cell.innerHTML = badge(cls, b.code || (ok ? "ok" : "error"), b.message || "");
        return ok;
      })
      .catch(function (err) {
        if (cell) cell.innerHTML = badge("severity-error", "error", (err && err.message) || "Network error");
        return false;
      })
      .then(function (ok) { setBusy(btn, false); return ok; });
  }

  function runAll(spec) {
    var rows = Array.prototype.filter.call(document.querySelectorAll("[" + spec.row + "]"), function (r) {
      return !spec.via || r.getAttribute(spec.via);
    });
    var names = rows.map(function (r) { return r.getAttribute(spec.row); });
    var targets = rows.map(function (r) { return spec.via ? r.getAttribute(spec.via) : r.getAttribute(spec.row); });
    if (!names.length) return;
    var summary = document.getElementById("test-all-summary");
    if (summary) {
      summary.className = "flash";
      summary.hidden = false;
      summary.textContent = "Testing " + names.length + " " + spec.noun + "…";
    }
    var idx = 0, oks = 0, fails = 0;
    function done() {
      if (summary) {
        summary.className = fails === 0 ? "flash ok" : "flash error";
        summary.textContent = oks + " ok, " + fails + " failed";
      }
    }
    function next() {
      if (idx >= names.length) return;
      var i = idx++;
      runOne(spec, names[i], targets[i]).then(function (ok) {
        if (ok) oks++; else fails++;
        if (oks + fails === names.length) done(); else next();
      });
    }
    for (var i = 0; i < Math.min(MAX_PARALLEL, names.length); i++) next();
  }

  document.addEventListener("click", function (evt) {
    // closest(): clicks usually land on the inline SVG inside the button.
    var t = evt.target instanceof Element ? evt.target : null;
    if (!t) return;
    var all = t.closest("[data-test-all]");
    if (all && KINDS[all.getAttribute("data-test-all")]) {
      evt.preventDefault();
      runAll(KINDS[all.getAttribute("data-test-all")]);
      return;
    }
    for (var kind in KINDS) {
      var spec = KINDS[kind];
      var btn = t.closest("[" + spec.btn + "]");
      if (btn) {
        evt.preventDefault();
        runOne(spec, btn.getAttribute(spec.btn), spec.via ? btn.getAttribute(spec.via) : null);
        return;
      }
    }
  });
})();
