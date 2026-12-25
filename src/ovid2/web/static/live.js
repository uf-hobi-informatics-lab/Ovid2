/*
 * Ovid2 run page bootstrap (run.html).
 *
 * Boots the live console of one run and keeps the page around it in step:
 *
 *   1. the "job-status nudge" — when the terminal reader observes a
 *      terminal-state event (instance.finished / batch.failed / …), it
 *      fires ``ovid2:job-status-nudge`` and we immediately re-fetch
 *      ``/partials/runs/{id}/status``, so the state on the page changes
 *      within one round-trip instead of within one HTMX poll interval;
 *
 *   2. moving to another run — a row of the list on the left, Run / Rerun
 *      (``ovid2:rerun-navigate``), the browser's back / forward buttons:
 *      it is swapped into ``#run-detail-region`` without reloading the page,
 *      and ``ovid2:run-opened`` tells the list (runs_list.js).
 *
 * D3 is expected on window.d3 (self-hosted vendor bundle loaded from
 * /static/vendor/d3.v7.min.js earlier in <head>) — the terminal mount
 * uses it for its line buffer.
 *
 * Loaded as a native ES module (type="module") so it can ``import`` the
 * terminal mount module. Browsers without module support get the
 * server-rendered <noscript> fallback and plain form posts.
 */

import { mountTerminal, paintLabel } from "/static/display/terminal/mount.js";
import { mountTablePanel } from "/static/display/tables/panel.js";
import { mountCheckPanel } from "/static/display/checks/panel.js";

// The live terminal mount handle for the run currently rendered in the
// detail region. Kept at module scope so a smooth in-place swap can tear
// the old reader down (``.close()``) before booting the new one.
let terminalHandle = null;
// The per-table / per-check split panel for the same run (closed with the
// terminal on an in-place swap so its clock loop never outlives the run).
let panelHandle = null;

//: Job statuses after which nothing in the run is executing any more.
const TERMINAL_JOB = new Set(["done", "failed", "cancelled"]);

function bootTerminal() {
  const pane = document.querySelector(".terminal-pane");
  if (!pane) return null;
  // Mount the split panel first so we can hand its ``handleEvents`` to
  // the terminal as the shared event consumer — one poll feeds both the
  // console lines and the summary/detail split. Health runs render a
  // per-check split (#check-summary); everything else renders the
  // per-table split (#table-summary). We mount whichever is present.
  const panel = document.getElementById("check-summary")
    ? mountCheckPanel({})
    : mountTablePanel({});
  panelHandle = panel;
  terminalHandle = mountTerminal(pane, {
    d3: window.d3,
    onEvents(events) {
      if (panel) panel.handleEvents(events);
      // Re-broadcast each polled batch so page chrome (the header
      // <ovid-mark>, via ovid_mark_status.js) can follow the run's
      // stage without opening a second event poll.
      try {
        window.dispatchEvent(
          new CustomEvent("ovid2:run-events", {
            detail: { instanceId: pane.dataset.instanceId || null, events },
          }),
        );
      } catch (e) {
        /* ignore */
      }
    },
  });
  return terminalHandle;
}

/**
 * Broadcast a job-status nudge and, when HTMX is available, trigger
 * an immediate refresh of the ``#run-job-status`` container.
 */
function nudgeJobStatus(reason) {
  try {
    window.dispatchEvent(
      new CustomEvent("ovid2:job-status-nudge", { detail: { reason } }),
    );
  } catch (e) {
    /* ignore */
  }
}

/**
 * Listen for status-nudge events (fired by the terminal reader on
 * ``instance.finished`` / ``batch.*``, or by the metrics bus on a
 * terminal state change) and ask HTMX to re-fetch the status
 * partial right away.
 *
 * We prefer HTMX's imperative API so the refresh goes through the
 * same code path as the periodic poll (identical swap semantics,
 * identical error handling). Falls back to a manual ``fetch`` +
 * innerHTML swap when HTMX isn't loaded on the page.
 */
function wireJobStatusNudge() {
  window.addEventListener("ovid2:job-status-nudge", () => {
    const el = document.getElementById("run-job-status");
    if (!el) return;
    // Replaying the log of a finished run nudges too; the page already
    // carries the server's last word then.
    const marker = el.querySelector(".job-status-marker");
    if (marker && TERMINAL_JOB.has(marker.getAttribute("data-job-status"))) return;
    // A page opened on a finished run has no ``hx-get``: take the address
    // from the path then.
    let url = el.getAttribute("hx-get");
    if (!url) {
      // /runs/<id> or /runs/<batch_id> -> we use ``instance_id`` from
      // the terminal pane when it's available, otherwise the URL's
      // last segment.
      const pane = document.querySelector(".terminal-pane");
      const instanceId =
        (pane && pane.dataset.instanceId) ||
        window.location.pathname.split("/").filter(Boolean).pop();
      if (!instanceId) return;
      url = "/partials/runs/" + encodeURIComponent(instanceId) + "/status";
    }
    if (window.htmx && typeof window.htmx.ajax === "function") {
      try {
        // ``source`` puts the refresh in the same queue as the poll, so
        // two swaps never overlap.
        window.htmx.ajax("GET", url, { source: el, target: el, swap: "innerHTML" });
        return;
      } catch (e) {
        /* fall through to plain fetch */
      }
    }
    fetch(url, { credentials: "same-origin" })
      .then((r) => (r.ok ? r.text() : ""))
      .then((html) => {
        if (html) {
          el.innerHTML = html;
          syncVisibleStatus();
        }
      })
      .catch(() => {
        /* ignore */
      });
  });
}

/**
 * Swap the page's run with a freshly-fetched one and re-boot the
 * terminal, without a full-document reload, so Run and Rerun glide to the
 * new run instead of flashing white. Returns a promise that resolves when
 * the swap is done.
 *
 * We fetch the target URL with ``X-Requested-With: fetch`` so the server
 * returns ONLY the run-console fragment (run_detail.html), extract its
 * ``#run-console`` node, and replace the current one inside
 * ``#run-detail-region``. HTMX's swap would not re-run our ES-module
 * boot, so we do the DOM replace ourselves and then call
 * :func:`bootTerminal` explicitly. When HTMX is present we still let it
 * process the swapped subtree so any ``hx-*`` attributes inside it (the
 * job-status poll) re-arm.
 */
let navigation = 0;
function navigateRun(url, opts) {
  const push = !opts || opts.push !== false;
  const mine = ++navigation; // a later click wins over a slower answer
  return fetch(url, {
    credentials: "same-origin",
    headers: { "X-Requested-With": "fetch" },
  })
    .then((r) => (r.ok ? r.text() : Promise.reject(new Error("nav:" + r.status))))
    .then((html) => {
      if (mine !== navigation) return;
      const doc = new DOMParser().parseFromString(html, "text/html");
      const fresh = doc.querySelector("#run-console");
      const region = document.getElementById("run-detail-region");
      if (!fresh || !region) {
        // Could not locate the console fragment / region — fall back to
        // a real navigation so the operator still lands on the run.
        window.location.assign(url);
        return;
      }
      // Tear down the outgoing run's reader so its poll timer stops.
      if (terminalHandle && typeof terminalHandle.close === "function") {
        try {
          terminalHandle.close();
        } catch (_e) {
          /* ignore */
        }
      }
      terminalHandle = null;
      if (panelHandle && typeof panelHandle.close === "function") {
        try {
          panelHandle.close();
        } catch (_e) {
          /* ignore */
        }
      }
      panelHandle = null;
      region.replaceChildren(fresh);
      const name = fresh.querySelector(".page-name");
      if (name) document.title = name.textContent.trim() + " \u2014 Ovid2";
      if (push) {
        try {
          window.history.pushState({ ovid2Run: url }, "", url);
        } catch (_e) {
          /* history unavailable — the content still swapped */
        }
      }
      // Let HTMX arm any hx-* attributes inside the swapped subtree
      // (the #run-job-status poll) before we boot the terminal.
      if (window.htmx && typeof window.htmx.process === "function") {
        try {
          window.htmx.process(fresh);
        } catch (_e) {
          /* ignore */
        }
      }
      bootTerminal();
      // Run / Rerun lands here: show the new server status straight away.
      syncVisibleStatus();
      window.dispatchEvent(
        new CustomEvent("ovid2:run-opened", {
          detail: { instanceId: fresh.getAttribute("data-instance-id") },
        }),
      );
    })
    .catch(() => {
      if (mine !== navigation) return;
      // Any failure -> plain navigation so the click is never a dead end.
      window.location.assign(url);
    });
}

/**
 * Open a run of the list on the left in place. A click that asks for a new
 * tab or window stays the browser's.
 */
function wireListNavigation() {
  document.addEventListener("click", (ev) => {
    const link = ev.target instanceof Element ? ev.target.closest("a[data-run-nav]") : null;
    if (!link || !document.getElementById("run-detail-region")) return;
    if (ev.defaultPrevented || ev.button !== 0) return;
    if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    navigateRun(link.getAttribute("href"));
  });
}

/**
 * Wire the Run / Rerun smooth-navigation handoff. The terminal mount posts
 * the request in the background and, on success, dispatches
 * ``ovid2:rerun-navigate`` with the run's URL. We claim the event
 * (``preventDefault`` tells the mount not to hard-navigate) and swap
 * that run into the page. A ``popstate`` listener makes the browser
 * back/forward buttons re-swap instead of reloading.
 */
function wireRerunNavigate() {
  window.addEventListener("ovid2:rerun-navigate", (ev) => {
    const url = ev && ev.detail && ev.detail.url;
    if (!url) return;
    // Claim the navigation so the terminal mount does not hard-navigate.
    if (typeof ev.preventDefault === "function") ev.preventDefault();
    navigateRun(url, { push: true });
  });
  // Back/forward between runs we swapped in: re-swap in place. Only
  // handle paths under /runs/ (a real reload is correct elsewhere).
  window.addEventListener("popstate", () => {
    const path = window.location.pathname || "";
    if (!path.startsWith("/runs/")) return;
    if (!document.getElementById("run-detail-region")) return;
    navigateRun(window.location.pathname + window.location.search, { push: false });
  });
}

// ---- visible status sync ------------------------------------------
//
// The ``#run-job-status`` poll carries the server's word on the run in a
// hidden ``.job-status-marker``. After every swap we put it on the console's
// "ovid2" label, so a launched run that waits behind another one
// is "Queued" although its event log is still empty. We only ever move
// the label *forward* (draft -> queued -> running -> over) so we never
// fight the event-driven end state set by mount.js.

const STATUS_RANK = { draft: 0, unknown: 0, queued: 1, running: 2, stopping: 3,
                      done: 4, failed: 4, cancelled: 4 };

function syncVisibleStatus() {
  const root = document.getElementById("run-console");
  const marker = root ? root.querySelector("#run-job-status .job-status-marker") : null;
  const pane = root ? root.querySelector(".terminal-pane") : null;
  if (!marker || !pane) return;
  const status = (marker.getAttribute("data-job-status") || "").toLowerCase();
  if (!status) return;
  const label = root.querySelector("[data-run-status]");
  const shown = label ? (label.dataset.status || "unknown").toLowerCase() : "unknown";
  if (label && (STATUS_RANK[status] ?? 0) > (STATUS_RANK[shown] ?? 0)) {
    paintLabel(label, status);
  }
  pane.setAttribute("data-status", status);
  // What a finished run leaves behind: its report, its exported file.
  const report = root.querySelector("[data-run-report]");
  if (report && marker.hasAttribute("data-report-ready")) report.hidden = false;
  const artifact = root.querySelector("[data-run-artifact]");
  if (artifact && status === "done") artifact.hidden = false;
  const startedAtMs = parseInt(marker.getAttribute("data-started-at-ms") || "0", 10) || null;
  const endedAtMs = parseInt(marker.getAttribute("data-ended-at-ms") || "0", 10) || null;
  // Let the console follow the server too (Cancel run while queued /
  // running, Rerun once over) — the server is authoritative. A finished
  // run stops every clock on the page (elapsed, current table, per-table
  // list) even when the run log never recorded its end.
  if (terminalHandle && typeof terminalHandle.syncServerStatus === "function") {
    try {
      terminalHandle.syncServerStatus(status, endedAtMs, startedAtMs);
    } catch (_e) {
      /* never let the status sync break the page */
    }
  }
  if (TERMINAL_JOB.has(status) && panelHandle && typeof panelHandle.setRunEnded === "function") {
    try {
      panelHandle.setRunEnded(endedAtMs, status);
    } catch (_e) {
      /* ignore */
    }
  }
}

function wireStatusSync() {
  document.addEventListener("htmx:afterSwap", (ev) => {
    const t = ev && ev.detail && ev.detail.target;
    if (t && t.id === "run-job-status") syncVisibleStatus();
  });
}

function boot() {
  wireStatusSync();
  wireJobStatusNudge();
  wireRerunNavigate();
  wireListNavigation();
  bootTerminal();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot);
} else {
  boot();
}
