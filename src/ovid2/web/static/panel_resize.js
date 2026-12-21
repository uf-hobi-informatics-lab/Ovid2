/*
 * Resizable right panel (Agent Ovid, Appearance, Search).
 *
 * The three right-hand panels share one width, the CSS variable
 * --right-panel-w on <html>; .main's right padding follows it, so the page
 * shrinks as the panel grows. Each panel carries a grip on its left edge
 * ([data-panel-grip], role="separator"): drag it any distance (from 300 px
 * up to the whole window minus the tools rail and a 48 px strip of page),
 * or focus it and use ← / → (16 px), Home / End; double-click resets.
 * The width is kept per device in localStorage "ovid2RightPanelW" and
 * restored before first paint by base.html. Below 900 px the panels overlay
 * the page and the grip is hidden (CSS).
 */
(function () {
  "use strict";

  var KEY = "ovid2RightPanelW";
  var MIN = 300;
  var STEP = 16;
  var EDGE = 48; // page strip always left visible
  var root = document.documentElement;

  function railWidth() {
    var rail = document.getElementById("tools-rail");
    return rail ? rail.getBoundingClientRect().width : 0;
  }

  function maxWidth() {
    return Math.max(MIN, window.innerWidth - railWidth() - EDGE);
  }

  function current() {
    var panel = document.querySelector(".llm-panel, .tools-panel");
    var w = panel ? panel.getBoundingClientRect().width : 0;
    return w || 440;
  }

  function clamp(w) { return Math.round(Math.min(maxWidth(), Math.max(MIN, w))); }

  function apply(w, persist) {
    w = clamp(w);
    root.style.setProperty("--right-panel-w", "min(" + w + "px, calc(100vw - var(--rail-w) - " + EDGE + "px))");
    document.querySelectorAll("[data-panel-grip]").forEach(function (g) {
      g.setAttribute("aria-valuenow", String(w));
      g.setAttribute("aria-valuemin", String(MIN));
      g.setAttribute("aria-valuemax", String(Math.round(maxWidth())));
    });
    if (persist) { try { localStorage.setItem(KEY, String(w)); } catch (e) { /* ignore */ } }
    return w;
  }

  function reset() {
    root.style.removeProperty("--right-panel-w");
    try { localStorage.removeItem(KEY); } catch (e) { /* ignore */ }
  }

  function wire(grip) {
    if (grip.dataset.gripWired) return;
    grip.dataset.gripWired = "1";
    grip.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      ev.preventDefault();
      var startX = ev.clientX;
      var startW = current();
      grip.setPointerCapture(ev.pointerId);
      root.classList.add("panel-resizing");
      function move(e) { apply(startW + (startX - e.clientX), false); }
      function up(e) {
        grip.releasePointerCapture(e.pointerId);
        grip.removeEventListener("pointermove", move);
        grip.removeEventListener("pointerup", up);
        grip.removeEventListener("pointercancel", up);
        root.classList.remove("panel-resizing");
        apply(current(), true);
      }
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up);
      grip.addEventListener("pointercancel", up);
    });
    grip.addEventListener("dblclick", reset);
    grip.addEventListener("keydown", function (ev) {
      var w = current();
      if (ev.key === "ArrowLeft") w += STEP;
      else if (ev.key === "ArrowRight") w -= STEP;
      else if (ev.key === "Home") w = MIN;
      else if (ev.key === "End") w = maxWidth();
      else return;
      ev.preventDefault();
      apply(w, true);
    });
  }

  /* Search (cmdk.js) rebuilds its panel's content, so its grip is
     (re)added here whenever it goes missing. */
  function ensureGrip(panel) {
    if (!panel || panel.querySelector(":scope > [data-panel-grip]")) return;
    var g = document.createElement("div");
    g.className = "panel-grip";
    g.setAttribute("data-panel-grip", "");
    g.setAttribute("role", "separator");
    g.setAttribute("aria-orientation", "vertical");
    g.setAttribute("tabindex", "0");
    g.setAttribute("aria-label", "Resize panel");
    g.title = "Drag to resize (double-click to reset)";
    panel.insertBefore(g, panel.firstChild);
    wire(g);
  }

  function init() {
    document.querySelectorAll("[data-panel-grip]").forEach(wire);
    var palette = document.getElementById("command-palette");
    if (palette) {
      ensureGrip(palette);
      new MutationObserver(function () { ensureGrip(palette); }).observe(palette, { childList: true });
    }
    var saved = null;
    try { saved = parseInt(localStorage.getItem(KEY) || "", 10); } catch (e) { saved = null; }
    if (saved) apply(saved, false);
    window.addEventListener("resize", function () {
      var s = null;
      try { s = parseInt(localStorage.getItem(KEY) || "", 10); } catch (e) { s = null; }
      if (s) apply(s, false);
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.Ovid2PanelResize = { set: function (w) { return apply(w, true); }, reset: reset };
})();
