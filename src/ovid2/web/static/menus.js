/* Drop-down menus and windows.
 *
 * Menus: every <details data-menu> ("⋯" and "Filters", drawn by the
 * page.menu and cards.filters macros). The menu opens and closes without
 * this file. It adds what <details> does not do on its own: one menu open at
 * a time, close on Esc or a click elsewhere, open upwards near the bottom of
 * the window, and the number of filters that are set next to the word
 * "Filters".
 *
 * Windows: every <dialog class="pg-dialog"> (page.dialog). A
 * [data-dialog-open="<id>"] button opens one, [data-dialog-close] and Esc
 * close it, and so does a click beside it unless something was typed there.
 * Scripts open one with Ovid2Dialog.open(id).
 *
 * What the last action said: Ovid2Say(text, kind, button) writes the line
 * below the title row (page.notices). Words that came in the address
 * (?flash=, ?error=) leave the address bar, so a reload does not repeat them.
 *
 * "Delete" through the API: [data-api-delete] (page.menu_delete) asks, sends
 * the DELETE and draws the page again. When the deletion waits for a second
 * person, that line says so.
 */
(function () {
  "use strict";

  function closeAll(except) {
    var open = document.querySelectorAll("details[data-menu][open]");
    for (var i = 0; i < open.length; i++) {
      if (open[i] !== except) open[i].open = false;
    }
  }

  function place(menu) {
    var panel = menu.querySelector(".pg-menu-panel");
    menu.classList.remove("is-up");
    if (!panel) return;
    var box = panel.getBoundingClientRect();
    var above = menu.getBoundingClientRect().top;
    if (box.bottom > window.innerHeight - 8 && above > box.height + 80) menu.classList.add("is-up");
  }

  // The first field gets the focus, not the button that closes the window.
  function openDialog(id) {
    var dialog = document.getElementById(id);
    if (!dialog || dialog.open) return dialog;
    dialog.showModal();
    var fields = dialog.querySelectorAll("input:not([type=hidden]), select, textarea, .pg-dialog-actions .primary");
    for (var i = 0; i < fields.length; i++) {
      if (!fields[i].disabled && fields[i].getClientRects().length) { fields[i].focus(); break; }
    }
    return dialog;
  }
  window.Ovid2Dialog = { open: openDialog };

  document.addEventListener("click", function (ev) {
    var on = ev.target && ev.target.closest ? ev.target : null;
    closeAll(on ? on.closest("details[data-menu]") : null);
    if (!on) return;
    var opener = on.closest("[data-dialog-open]");
    if (opener) openDialog(opener.getAttribute("data-dialog-open"));
    else if (on.closest("[data-dialog-close]")) on.closest("dialog").close();
    // The window is the whole screen around its panel, so that is "beside it".
    else if (on.matches("dialog.pg-dialog") && !on.hasAttribute("data-edited")) on.close();
  });

  document.addEventListener("input", function (ev) {
    var dialog = ev.target && ev.target.closest && ev.target.closest("dialog.pg-dialog");
    if (dialog) dialog.setAttribute("data-edited", "");
  });

  document.addEventListener("close", function (ev) {
    if (ev.target && ev.target.matches && ev.target.matches("dialog.pg-dialog")) ev.target.removeAttribute("data-edited");
  }, true);

  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    var menu = document.querySelector("details[data-menu][open]");
    if (!menu) return;
    menu.open = false;
    var summary = menu.querySelector("summary");
    if (summary) summary.focus();
  });

  // ``kind`` is "ok", "error" or nothing; an empty text puts the line away.
  function say(text, kind, button) {
    var line = document.querySelector("[data-action-flash]");
    if (!line) { if (text) window.alert(text); return; }
    var said = document.querySelectorAll("[data-action-said]");
    for (var i = 0; i < said.length; i++) said[i].remove();
    line.textContent = text || "";
    line.className = "flash pg-wrap" + (kind ? " " + kind : "");
    line.hidden = !text;
    if (button) line.append(" ", button);
    if (text) line.scrollIntoView({ block: "nearest" });
  }
  window.Ovid2Say = say;

  var here = new URL(window.location.href);
  if (here.searchParams.has("flash") || here.searchParams.has("error")) {
    here.searchParams.delete("flash");
    here.searchParams.delete("error");
    window.history.replaceState(window.history.state, "", here.pathname + here.search + here.hash);
  }

  document.addEventListener("click", function (ev) {
    var button = ev.target && ev.target.closest && ev.target.closest("[data-api-delete]");
    if (!button || !window.confirm(button.getAttribute("data-confirm"))) return;
    var name = button.getAttribute("data-name");
    fetch("/api/v1" + button.getAttribute("data-api-delete"), { method: "DELETE", credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) {
        if (r.status === 202) {
          return r.json().then(function (data) { say(window.Ovid2Words.waiting(data.detail.approval_id)); });
        } else if (r.ok) {
          window.location.reload();
        } else {
          return r.json().catch(function () { return {}; }).then(function (data) {
            say(typeof data.detail === "string" ? data.detail : name + " could not be deleted (" + r.status + ").", "error");
          });
        }
      })
      .catch(function () { say(name + " could not be deleted: the panel does not answer.", "error"); });
  });

  // "toggle" does not bubble, so listen on the way down.
  document.addEventListener("toggle", function (ev) {
    var menu = ev.target;
    if (!menu || !menu.matches || !menu.matches("details[data-menu]") || !menu.open) return;
    closeAll(menu);
    place(menu);
  }, true);

  function countFilters(menu) {
    var out = menu.querySelector("[data-filters-set]");
    if (!out) return;
    var set = 0;
    var selects = menu.querySelectorAll("select:not([data-sort])");  // an order hides nothing
    for (var i = 0; i < selects.length; i++) if (selects[i].value) set++;
    out.textContent = set ? "(" + set + ")" : "";
    out.hidden = !set;
  }

  var filters = document.querySelectorAll("details.pg-filters");
  for (var i = 0; i < filters.length; i++) {
    (function (menu) {
      menu.addEventListener("change", function () { countFilters(menu); });
      countFilters(menu);
    })(filters[i]);
  }
})();
