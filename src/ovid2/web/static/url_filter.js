/* Index-page name filters that follow the URL.
 *
 * ``?q=<text>`` fills every ``[data-url-filter]`` search box on the page
 * before the page's own filter script runs (this file loads ``defer`` from
 * ``base.html``, ahead of the page modules), and typing in the box keeps
 * ``?q=`` in step (``history.replaceState``), so a filtered list is a link.
 * Agent Ovid's ``open_page {filter}`` opens ``<page>?q=<filter>``.
 *
 * Boxes that also carry ``[data-card-filter]`` (``cards.bar()`` in
 * ``_cards.html``) are filtered here: a row under ``#main`` stays while
 * every word typed is somewhere in it (its name, the line below, its facts
 * or its state), the count beside the box says how many are left ("2 of 6
 * shown"), and a group with no row left is hidden too. Pages with their own
 * filter (pipelines, runs, workflows, reports) only use the URL part.
 * Same-origin only, no fetches.
 */
(function () {
  "use strict";

  var Q = /^[A-Za-z0-9 _.:-]{0,64}$/;

  function fromUrl() {
    try {
      var q = new URLSearchParams(window.location.search).get("q");
      return q && Q.test(q) ? q : "";
    } catch (e) {
      return "";
    }
  }

  function toUrl(value) {
    try {
      var u = new URL(window.location.href);
      if (value) u.searchParams.set("q", value);
      else u.searchParams.delete("q");
      window.history.replaceState(window.history.state, "", u.pathname + u.search + u.hash);
    } catch (e) { /* ignore */ }
  }

  // A row of a list (``cards.row``), or a card of a page not yet on rows.
  var ITEM = ".pg-row";

  // What a row says, without its buttons and menus.
  function textOf(item) {
    var parts = item.querySelectorAll(".pg-row-main, .pg-row-meta, .pg-row-status");
    var text = "";
    for (var i = 0; i < parts.length; i++) text += " " + parts[i].textContent;
    return text.toLowerCase();
  }

  function filterItems(input) {
    var root = document.getElementById("main") || document.body;
    var text = String(input.value || "").trim().toLowerCase();
    var words = text.split(/\s+/);
    var items = root.querySelectorAll(ITEM);
    var shown = 0;
    for (var i = 0; i < items.length; i++) {
      var row = text && textOf(items[i]);
      var ok = !text || words.every(function (w) { return row.indexOf(w) !== -1; });
      items[i].hidden = !ok;
      if (ok) shown++;
    }
    var groups = root.querySelectorAll("[data-list-group]");
    for (var g = 0; g < groups.length; g++) {
      groups[g].hidden = !!text && !Array.prototype.some.call(groups[g].querySelectorAll(ITEM), function (item) { return !item.hidden; });
    }
    var count = root.querySelector("[data-list-count]");
    if (count) {
      if (!count.hasAttribute("data-all-text")) count.setAttribute("data-all-text", count.textContent);
      count.textContent = shown === items.length ? count.getAttribute("data-all-text") : shown + " of " + items.length + " shown";
    }
    var none = root.querySelector("[data-card-filter-none]");
    if (none) none.hidden = !(text && items.length && shown === 0);
  }

  var boxes = document.querySelectorAll("[data-url-filter]");
  var q = fromUrl();
  for (var i = 0; i < boxes.length; i++) {
    (function (box) {
      if (q) box.value = q;
      box.addEventListener("input", function () {
        toUrl(String(box.value || "").trim().slice(0, 64));
        if (box.hasAttribute("data-card-filter")) filterItems(box);
      });
      if (box.hasAttribute("data-card-filter") && q) filterItems(box);
    })(boxes[i]);
  }

  window.Ovid2UrlFilter = { fromUrl: fromUrl };
})();
