/*
 * card_tests.js — the one "Test" / "Test all" handler of the lists.
 *
 * Storage accounts, locations, engines and LLMs each mark their rows:
 *
 *   connections: button[data-test-connection], row[data-connection-row]
 *   engines:     button[data-test-engine],     row[data-engine-row]
 *   llms:        button[data-test-llm],        row[data-llm-row]
 *   addresses:   button[data-test-address],    row[data-address-row]
 *                (tested through the location's storage account, data-connection)
 *
 * The answer goes into the row's [data-test-cell] as one word (Works, Failed
 * or Not tested). What went wrong is written out below the row: a reason that
 * only shows on hover is one nobody reads.
 *
 * "Test all" buttons carry data-test-all="<kind>"; the line below the title
 * (Ovid2Say) shows the tally. At most MAX_PARALLEL tests run at once.
 */
(function () {
  "use strict";

  var MAX_PARALLEL = 4;
  var KINDS = {
    connections: { btn: "data-test-connection", row: "data-connection-row", api: "connections/", one: "storage account", many: "storage accounts" },
    engines:     { btn: "data-test-engine",     row: "data-engine-row",     api: "engines/",     one: "engine", many: "engines" },
    llms:        { btn: "data-test-llm",        row: "data-llm-row",        api: "llms/",        one: "LLM", many: "LLMs" },
    // A location is tested through its storage account (data-connection).
    addresses:   { btn: "data-test-address",    row: "data-address-row",    api: "connections/", one: "location", many: "locations", via: "data-connection" },
  };

  function rowFor(spec, name) {
    return document.querySelector("[" + spec.row + '="' + CSS.escape(name) + '"]');
  }

  function buttonFor(spec, name) {
    return document.querySelector("[" + spec.btn + '="' + CSS.escape(name) + '"]');
  }

  // One word in the row, and below it what the test said when it did not work.
  function answer(row, cls, word, reason) {
    var cell = row && row.querySelector("[data-test-cell]");
    if (!cell) return;
    var badge = document.createElement("span");
    badge.className = "badge " + cls;
    badge.textContent = word;
    cell.replaceChildren(badge);
    var note = row.querySelector(".pg-row-note");
    if (note) note.remove();
    if (!reason) return;
    note = document.createElement("p");
    note.className = "pg-row-note" + (cls === "severity-error" ? " is-error" : "");
    note.textContent = reason;
    row.appendChild(note);
  }

  // Mark the row's Test button busy (spinner via .is-busy) until the test is over.
  function setBusy(btn, busy) {
    if (!btn) return;
    btn.classList.toggle("is-busy", busy);
    btn.disabled = busy;
    if (busy) btn.setAttribute("aria-busy", "true"); else btn.removeAttribute("aria-busy");
  }

  // Tests that are not over yet, by row: pressing Test twice asks once.
  var running = {};

  // Resolves to "works", "failed" or "skipped".
  function runOne(spec, name, target) {
    var key = spec.row + " " + name;
    if (running[key]) return running[key];
    var row = rowFor(spec, name);
    var btn = buttonFor(spec, name);
    setBusy(btn, true);
    answer(row, "status-running", "Testing…");
    running[key] = fetch("/api/v1/" + spec.api + encodeURIComponent(target || name) + "/test", {
      method: "POST",
      headers: { Accept: "application/json" },
    })
      .then(function (r) { return r.json().then(function (b) { return { status: r.status, body: b || {} }; }); })
      .then(function (res) {
        var b = res.body;
        var said = b.message || (typeof b.detail === "string" ? b.detail : "") || "The server answered " + res.status + ".";
        if (res.status < 400 && b.ok) {
          answer(row, "severity-ok", "Works");
          return "works";
        }
        if (b.code === "not_implemented" || b.code === "skipped") {
          answer(row, "severity-warning", "Not tested", said);
          return "skipped";
        }
        answer(row, "severity-error", "Failed", said);
        return "failed";
      })
      .catch(function () {
        answer(row, "severity-error", "Failed", "The panel did not answer. Check that it is running, then try again.");
        return "failed";
      })
      .then(function (outcome) {
        delete running[key];
        setBusy(btn, false);
        return outcome;
      });
    return running[key];
  }

  function runAll(spec) {
    var rows = Array.prototype.filter.call(document.querySelectorAll("[" + spec.row + "]"), function (r) {
      return !spec.via || r.getAttribute(spec.via);
    });
    var names = rows.map(function (r) { return r.getAttribute(spec.row); });
    var targets = rows.map(function (r) { return spec.via ? r.getAttribute(spec.via) : r.getAttribute(spec.row); });
    if (!names.length) return;
    window.Ovid2Say("Testing " + names.length + " " + (names.length === 1 ? spec.one : spec.many) + "…");
    var idx = 0, over = 0;
    var tally = { works: 0, failed: 0, skipped: 0 };
    function done() {
      var said = [];
      if (tally.failed) said.push(tally.failed + " of " + names.length + " failed");
      if (tally.skipped) said.push(tally.skipped + " not tested");
      window.Ovid2Say(said.length ? said.join(", ") + ". Each row says why."
        : names.length === 1 ? "The " + spec.one + " works."
          : "All " + names.length + " " + spec.many + " work.", tally.failed ? "error" : "ok");
    }
    function next() {
      if (idx >= names.length) return;
      var i = idx++;
      runOne(spec, names[i], targets[i]).then(function (outcome) {
        tally[outcome]++;
        if (++over === names.length) done(); else next();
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
