/* Index-page name filters that follow the URL.
 *
 * ``?q=<text>`` fills every ``[data-url-filter]`` search box on the page
 * before the page's own filter script runs (this file loads ``defer`` from
 * ``base.html``, ahead of the page modules), and typing in the box keeps
 * ``?q=`` in step (``history.replaceState``), so a filtered list is a link.
 * Agent Ovid's ``open_page {filter}`` opens ``<page>?q=<filter>``.
 *
 * Boxes that also carry ``[data-card-filter]`` (rendered by the
 * ``cards.filter()`` macro in ``_cards.html``) are filtered here: every
 * ``.pl-card`` under ``#main`` whose ``.pl-card-name`` does not contain the
 * text is hidden, and a ``.pl-group`` with no visible card is hidden too.
 * Pages with their own filter (pipelines, workflows, reports) only use the
 * URL part. Same-origin only, no fetches.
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

  function cardName(card) {
    var el = card.querySelector(".pl-card-name");
    return ((el ? el.textContent : card.textContent) || "").trim().toLowerCase();
  }

  function filterCards(input) {
    var root = document.getElementById("main") || document.body;
    var text = String(input.value || "").trim().toLowerCase();
    var cards = root.querySelectorAll(".pl-card");
    var shown = 0;
    for (var i = 0; i < cards.length; i++) {
      var ok = !text || cardName(cards[i]).indexOf(text) !== -1;
      cards[i].hidden = !ok;
      if (ok) shown++;
    }
    var groups = root.querySelectorAll(".pl-group");
    for (var g = 0; g < groups.length; g++) {
      groups[g].hidden = !!text && !groups[g].querySelector(".pl-card:not([hidden])");
    }
    var none = root.querySelector("[data-card-filter-none]");
    if (none) none.hidden = !(text && cards.length && shown === 0);
  }

  var boxes = document.querySelectorAll("[data-url-filter]");
  var q = fromUrl();
  for (var i = 0; i < boxes.length; i++) {
    (function (box) {
      if (q) box.value = q;
      box.addEventListener("input", function () {
        toUrl(String(box.value || "").trim().slice(0, 64));
        if (box.hasAttribute("data-card-filter")) filterCards(box);
      });
      if (box.hasAttribute("data-card-filter") && q) filterCards(box);
    })(boxes[i]);
  }

  window.Ovid2UrlFilter = { fromUrl: fromUrl };
})();
