/* Runs list: keep the rows of unfinished runs up to date.
 *
 * Every few seconds the states of the runs that are still a draft, queued or
 * running are read from /partials/runs/list-status. When one has changed, the
 * shown rows are read again and each changed row is replaced, so its state,
 * its length and its report link all move on together; a run started since
 * then appears at the top. Nothing is requested while every shown run is
 * over, or while the tab is hidden.
 *
 * It serves the Runs page and the list beside an open run (run.html). There
 * ``data-open-run`` names the open run: its row is marked, also after live.js
 * opened another one (``ovid2:run-opened``).
 */
(function () {
  "use strict";

  var POLL_MS = 4000;
  var UNFINISHED = { draft: 1, new: 1, queued: 1, processing: 1, running: 1 };
  var busy = false;

  function rows() {
    return Array.prototype.slice.call(document.querySelectorAll("#runs-list [data-run-row]"));
  }

  function badge(row) {
    return row.querySelector(".badge[data-status]");
  }

  function state(row) {
    var b = badge(row);
    return b ? b.getAttribute("data-status") : "";
  }

  function getText(url) {
    return fetch(url, { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error(String(r.status));
      return r.text();
    });
  }

  function id(row) {
    return row.getAttribute("data-run-row");
  }

  // Swap in the server's copy of the rows in ``moved`` and add newer runs.
  // A few rows more than the list shows are asked for: runs started since
  // then push the last ones down.
  function refresh(moved) {
    var shown = rows();
    var form = document.querySelector("[data-runs-filter]");
    var query = new URLSearchParams(form ? new FormData(form) : undefined);
    query.set("offset", "0");
    query.set("limit", String(Math.min(500, shown.length + 20)));
    return getText("/partials/runs/list?" + query.toString()).then(function (html) {
      var fresh = new DOMParser().parseFromString("<ul>" + html + "</ul>", "text/html");
      var byId = {};
      shown.forEach(function (row) { byId[id(row)] = row; });
      var list = document.getElementById("runs-list");
      if (!list) return;
      var first = list.firstElementChild;
      var known = false;
      Array.prototype.slice.call(fresh.querySelectorAll("[data-run-row]")).forEach(function (row) {
        var old = byId[id(row)];
        if (!old) {
          // Rows are newest first: whatever comes before the first known
          // row was started since.
          if (!known) list.insertBefore(document.importNode(row, true), first);
          return;
        }
        known = true;
        if (moved.indexOf(old) === -1) return;
        var focused = old.contains(document.activeElement);
        var copy = document.importNode(row, true);
        old.replaceWith(copy);
        if (focused) copy.querySelector("a").focus();
      });
      var none = list.querySelector(".run-list-none");
      if (none && rows().length) none.remove();
      mark();
    });
  }

  function mark() {
    var list = document.getElementById("runs-list");
    var open = list && list.getAttribute("data-open-run");
    if (!open) return;
    rows().forEach(function (row) {
      var link = row.querySelector(".run-list-link");
      if (id(row) === open) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    });
  }

  window.addEventListener("ovid2:run-opened", function (event) {
    var list = document.getElementById("runs-list");
    if (!list) return;
    var open = event.detail.instanceId;
    list.setAttribute("data-open-run", open);
    mark();
    // Rerun opens a run the list does not have yet.
    var known = rows().some(function (row) { return id(row) === open; });
    if (known) tick();
    else refresh([]).catch(function () { /* the next tick tries again */ });
  });

  function tick() {
    if (busy || document.visibilityState === "hidden") return;
    var waiting = rows().filter(function (row) { return UNFINISHED[state(row)] === 1; });
    if (!waiting.length) return;
    busy = true;
    getText("/partials/runs/list-status?ids=" + encodeURIComponent(waiting.map(id).join(",")))
      .then(function (body) {
        var now = JSON.parse(body);
        var moved = waiting.filter(function (row) {
          return now[id(row)] && String(now[id(row)]).toLowerCase() !== state(row);
        });
        // A filtered list may no longer hold the run, so its badge is
        // corrected here as well.
        moved.forEach(function (row) {
          window.Ovid2Words.paintStatus(badge(row), now[id(row)]);
        });
        return moved.length ? refresh(moved) : null;
      })
      .catch(function () { /* the next tick tries again */ })
      .then(function () { busy = false; });
  }

  // The next page of older runs is counted from the newest run. When a run was
  // added at the top since, that page starts with a row the list already has.
  document.addEventListener("htmx:load", function (event) {
    var row = event.detail && event.detail.elt;
    if (!row || !row.matches || !row.matches("#runs-list > [data-run-row]")) return;
    var same = rows().filter(function (other) { return id(other) === id(row); });
    if (same.length > 1) row.remove();
    else mark();
  });

  window.setInterval(tick, POLL_MS);
})();
