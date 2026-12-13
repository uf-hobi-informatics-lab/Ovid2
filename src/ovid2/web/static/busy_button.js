/*
 * busy_button.js — show that a slow form submit is in progress.
 *
 * A submit button with data-busy-label="Testing…" (e.g. "Test engine") gets
 * a spinner, the busy label, aria-busy and is disabled once its form submits,
 * so the operator sees the request is running while the server works (an
 * engine test builds a full session and can take a while). The state is
 * reset when the page is restored from the back/forward cache.
 */
(function () {
  "use strict";

  document.addEventListener("submit", function (evt) {
    var form = evt.target;
    if (!(form instanceof HTMLFormElement) || evt.defaultPrevented) return;
    var btn = evt.submitter;
    if (!btn || !btn.hasAttribute("data-busy-label")) {
      // A hidden form submitted from a button elsewhere (form="…").
      btn = form.id ? document.querySelector('[form="' + CSS.escape(form.id) + '"][data-busy-label]') : null;
    }
    if (!btn) return;
    if (btn.classList.contains("is-busy")) { evt.preventDefault(); return; }
    btn.setAttribute("data-idle-label", btn.textContent);
    btn.classList.add("is-busy");
    btn.setAttribute("aria-busy", "true");
    btn.innerHTML = '<span class="busy-spinner" aria-hidden="true"></span>';
    btn.appendChild(document.createTextNode(btn.getAttribute("data-busy-label")));
    // Disable after the submission has been dispatched, not before.
    setTimeout(function () { btn.disabled = true; }, 0);
  });

  window.addEventListener("pageshow", function (evt) {
    if (!evt.persisted) return;
    document.querySelectorAll("[data-busy-label].is-busy").forEach(function (btn) {
      btn.classList.remove("is-busy");
      btn.removeAttribute("aria-busy");
      btn.disabled = false;
      btn.textContent = btn.getAttribute("data-idle-label") || btn.textContent;
    });
  });
})();
