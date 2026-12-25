/*
 * Ovid2 terminal-pane mount module.
 *
 * Runs the live console of a run's page (_terminal_pane.html). Combines:
 *
 *  - :func:`createEventReader` — polls the JSON events endpoint using
 *    a byte-offset cursor.
 *  - :func:`formatEvent` — turns each JSONL record into a colour-
 *    coded terminal line.
 *  - a lightweight D3 join that appends new lines and evicts the
 *    oldest once the buffer fills.
 *  - a rAF-driven elapsed counter, so the clock runs without hammering
 *    the server.
 *  - the console's own head and foot: the "ovid2" label that wears the
 *    run's state, its play / stop button and the total clock.
 *  - a "peek but stay put" auto-scroll: we stick to the bottom
 *    unless the operator has scrolled up (matches ``tail -f``).
 *  - a tiny status bus (``window.dispatchEvent``) that fires when
 *    an ``instance.finished`` / ``batch.failed`` event lands so the
 *    HTMX job-status partial can refresh immediately instead of
 *    waiting for its next 2-second poll.
 *
 * The mount is idempotent — calling ``boot()`` twice on the same
 * element is a no-op.
 */

import { createEventReader } from "/static/display/terminal/reader.js";
import { formatEvent, TERMINAL_KINDS } from "/static/display/terminal/formatter.js";
import { parseTsMs } from "/static/display/tz.js";

const DEFAULT_BUFFER = 400;
const AUTOSCROLL_SLOP_PX = 12;

// Lucide "play" / "stop" glyphs, kept byte-for-byte in sync with
// _icons.html (size=16) so a live flip of the run button looks the same
// as a server-rendered one.
const _SVG_ATTRS =
  'width="16" height="16" viewBox="0 0 24 24" fill="none" ' +
  'stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
  'stroke-linejoin="round"';
const PLAY_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" ' +
  _SVG_ATTRS +
  ' class="icon icon-play" aria-hidden="true">' +
  '<polygon points="6 3 20 12 6 21 6 3"/></svg>';
const STOP_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" ' +
  _SVG_ATTRS +
  ' class="icon icon-stop" aria-hidden="true">' +
  '<rect x="5" y="5" width="14" height="14"/></svg>';

/**
 * Put a run's state on its "ovid2" label: the colour by ``data-status``, the
 * word for a pointer and a screen reader.
 */
export function paintLabel(el, status) {
  const word = window.Ovid2Words.runStatus(status).label;
  el.dataset.status = status;
  el.title = word;
  el.setAttribute("aria-label", "State: " + word);
}

/**
 * Return the page's CSRF token, or ``""`` when none is available.
 *
 * The HTML routes behind the run button (``/jobs/<id>/cancel``,
 * ``/launch``, ``/rerun``) are double-submit CSRF protected. A background
 * ``fetch`` does not carry the form's hidden ``csrf_token`` field, so it
 * must send the token in the ``X-CSRF-Token`` header instead — otherwise
 * the request is rejected 403 and (for Cancel run) the run keeps going.
 * Reads ``<body hx-headers>`` first (set by ``base.html``) and falls back
 * to the hidden input inside ``form``.
 *
 * @param {HTMLFormElement|null} [form]
 * @returns {string}
 */
function csrfToken(form) {
  try {
    const raw = document.body && document.body.getAttribute("hx-headers");
    const tok = raw ? JSON.parse(raw)["X-CSRF-Token"] : "";
    if (tok) return String(tok);
  } catch (_e) {
    /* malformed hx-headers — fall through to the form field */
  }
  const input = form ? form.querySelector('input[name="csrf_token"]') : null;
  return input && input.value ? input.value : "";
}

/**
 * Headers for a same-origin background POST to an HTML run route.
 *
 * @param {HTMLFormElement|null} form
 * @param {object} [extra]
 * @returns {object}
 */
function fetchPostHeaders(form, extra) {
  const headers = Object.assign({ "X-Requested-With": "fetch" }, extra || {});
  const tok = csrfToken(form);
  if (tok) headers["X-CSRF-Token"] = tok;
  return headers;
}

/**
 * Boot the terminal pane inside the given ``.terminal-pane`` element.
 *
 * @param {HTMLElement} pane
 *   The ``<aside class="terminal-pane" data-instance-id="…">`` root.
 * @param {object} [opts]
 * @param {object} [opts.d3] - global d3; falls back to ``window.d3``.
 * @param {(events: Array<object>) => void} [opts.onEvents]
 *   Optional consumer invoked with every non-empty batch of events the
 *   reader fetches, *before* they are rendered as terminal lines. Used
 *   by the per-table summary/detail panel so it can share this single
 *   event stream rather than opening a second poll. Errors thrown by
 *   the consumer are swallowed so they can never break the terminal.
 * @returns {object|null} handle with ``.close()`` or ``null`` when
 *   the pane cannot be mounted (already mounted / missing instance
 *   id / d3 unavailable).
 */
export function mountTerminal(pane, opts) {
  if (!pane || pane.dataset.mounted === "1") return null;
  const d3 = (opts && opts.d3) || (typeof window !== "undefined" ? window.d3 : null);
  if (!d3) {
    // eslint-disable-next-line no-console
    console.warn("[ovid2.terminal] d3 unavailable; terminal pane disabled");
    return null;
  }
  const instanceId = pane.dataset.instanceId;
  if (!instanceId) return null;

  const onEventsConsumer =
    opts && typeof opts.onEvents === "function" ? opts.onEvents : null;

  // The scrolling terminal body (`<pre class="term-body">`) is
  // optional. The run page has none (nor a live meta strip) — the reader
  // still runs to drive the state badge, the button, the clock and the
  // per-table summary/detail panel, it just renders no terminal lines.
  // When the body is absent we skip the D3 line buffer entirely.
  const body = pane.querySelector(".term-body");

  const bufferSize = body
    ? numAttr(body, "data-buffer-lines", DEFAULT_BUFFER)
    : DEFAULT_BUFFER;
  const pollMs = body
    ? numAttr(body, "data-poll-ms", 1500)
    : numAttr(pane, "data-poll-ms", 1500);

  // Header refs — updated live off ``instance.started`` /
  // ``table.started`` events plus a rAF-driven elapsed field.
  const header = pane.querySelector(".term-header");
  const pipelineEl = header ? header.querySelector(".term-pipeline") : null;
  const batchEl = header ? header.querySelector(".term-batch") : null;
  const pathEl = header ? header.querySelector(".term-path") : null;
  // Live per-table timer field (ovid parity — the "currently
  // running" job with its own MM:SS.s counter).
  const currentEl = header ? header.querySelector(".term-current") : null;
  // The console's head and foot (_terminal_pane.html), kept in step with the
  // events so nothing waits for the HTMX status poll or a reload.
  const root = pane.closest("#run-console") || pane;
  const totalEl = root.querySelector("[data-run-elapsed]");
  // The "ovid2" label: its ``data-status`` is the state this module goes by.
  const statusEl = root.querySelector("[data-run-status]");
  // The run button, a submit button in a POST form: Cancel run while the
  // run is queued / running, Rerun once it is over, Run for a draft.
  const promptBtn = root.querySelector("button[data-run-button]");
  const promptForm = promptBtn ? promptBtn.closest("form") : null;
  const jobId = pane.dataset.jobId || null;
  // Set once the operator presses Cancel run. The backend keeps the job
  // ``running`` until the worker tears it down, so the badge says
  // "Stopping" until then and, once the run finally terminates, we report
  // it as ``cancelled`` (the user asked for it) rather than whatever exit
  // status the SIGTERM produced.
  let stopRequested = false;

  // ---- line buffer + D3 render ------------------------------------
  //
  // Only wired when the terminal body is present. When it's absent
  // (the run page) ``render()`` becomes a no-op and the reader still
  // drives the badge, the clock and the table panel below.
  const container = body ? d3.select(body) : null;
  let cursor = null;
  const lines = []; // Array<FormattedLine>
  let stickyBottom = true;

  if (body && container) {
    container.selectAll("*").remove();
    cursor = container
      .append("span")
      .attr("class", "term-cursor")
      .attr("aria-hidden", "true");

    body.addEventListener("scroll", () => {
      const atBottom =
        body.scrollTop + body.clientHeight >=
        body.scrollHeight - AUTOSCROLL_SLOP_PX;
      stickyBottom = atBottom;
    });
  }

  function render(newBatch) {
    if (!body || !cursor) return;
    // Append new lines before the trailing cursor span. We keep the
    // buffer bounded by evicting from the front.
    for (const ln of newBatch) {
      lines.push(ln);
    }
    while (lines.length > bufferSize) lines.shift();

    // Data-join keyed by insertion index so we only touch the tail.
    // We render the full buffer only when we have to trim; otherwise
    // we append the new lines directly.
    if (newBatch.length && lines.length <= bufferSize && newBatch.length < 32) {
      // Fast path — append.
      for (const ln of newBatch) {
        const el = document.createElement("span");
        el.className = "term-line " + ln.className;
        el.innerHTML =
          '<span class="term-ts">' + escapeHtml(ln.ts) + "</span>" +
          escapeHtml(ln.text);
        body.insertBefore(el, cursor.node());
      }
      // Evict old rendered rows to match the buffer.
      const rendered = body.querySelectorAll(".term-line");
      const excess = rendered.length - lines.length;
      for (let i = 0; i < excess; i += 1) {
        body.removeChild(rendered[i]);
      }
    } else {
      // Slow path — full rebuild (buffer trim or big batch).
      const rendered = body.querySelectorAll(".term-line");
      for (const el of rendered) body.removeChild(el);
      const frag = document.createDocumentFragment();
      for (const ln of lines) {
        const el = document.createElement("span");
        el.className = "term-line " + ln.className;
        el.innerHTML =
          '<span class="term-ts">' + escapeHtml(ln.ts) + "</span>" +
          escapeHtml(ln.text);
        frag.appendChild(el);
      }
      body.insertBefore(frag, cursor.node());
    }

    if (stickyBottom) {
      body.scrollTop = body.scrollHeight;
    }
  }

  // ---- header live-update -----------------------------------------
  function applyMetaFromEvent(rec) {
    if (!rec) return;
    const pipeline = rec.pipeline;
    const batchId = rec.batch_id;
    const path = rec.path;
    if (pipelineEl && pipeline && pipelineEl.textContent !== pipeline) {
      pipelineEl.textContent = pipeline;
      pane.dataset.pipeline = pipeline;
    }
    if (batchEl && batchId && batchEl.textContent !== batchId) {
      batchEl.textContent = batchId;
      pane.dataset.batch = batchId;
    }
    if (pathEl && path && pathEl.getAttribute("title") !== path) {
      pathEl.textContent = path;
      pathEl.setAttribute("title", path);
      pane.dataset.path = path;
    }
  }

  // ---- currently-active table (ovid live per-job timer) -----------
  //
  // ovid2 runs lazily (one Spark DAG), so per-table timing only has
  // real anchors at ``table.started`` and ``table.completed`` /
  // ``table.failed``. Between those two we animate a MM:SS.s counter
  // anchored to the local wall clock at the moment we observed the
  // start, matching the "--Running: <table> ... MM:SS.s" feel of the
  // original ovid console. On completion we freeze the field to the
  // server-reported ``elapsed_ms`` when present.
  let activeTable = null; // { name, startedMs }
  let frozenCurrentText = "";

  // Anchor a table's clock to the event's own (server) ``ts`` rather
  // than to the moment the browser happened to read it, so replaying the
  // log on page open does not restart every table at zero.
  function beginTable(name, tsMs) {
    const nowPerf = performance.now();
    let startedMs = nowPerf;
    if (tsMs != null && tsMs > 0) {
      const ago = Date.now() - clientSkewMs - tsMs;
      if (ago > 0) startedMs = nowPerf - ago;
    }
    activeTable = { name: String(name || ""), startedMs };
    frozenCurrentText = "";
  }

  function endTable(name, elapsedMs) {
    // Only clear if the completed table is the one we're tracking
    // (out-of-order events are rare but cheap to guard against).
    const n = String(name || "");
    if (
      activeTable &&
      (!n || activeTable.name === n || activeTable.name.endsWith(" \u00b7 " + n))
    ) {
      const el = Number(elapsedMs);
      const secs = Number.isFinite(el) && el >= 0
        ? el / 1000
        : (performance.now() - activeTable.startedMs) / 1000;
      frozenCurrentText =
        (activeTable.name ? activeTable.name + " " : "") + fmtClock(secs * 1000);
      activeTable = null;
    }
  }

  // ---- run status -------------------------------------------------
  // The state is the colour of the "ovid2" label, and its title in the words
  // every page uses (static/words.js); the button only says what it does.
  function setStatus(status) {
    if (!status) return;
    if (statusEl && statusEl.dataset.status !== status) {
      paintLabel(statusEl, status);
    }
    // While "stopping" the run is still in flight: the button stays
    // Cancel run, locked.
    if (status === "stopping") return;
    flipPrompt(status);
  }

  // Make the button match the run's state: Rerun (/rerun) once the run is
  // over, Cancel run (/cancel) while it is in flight. No-op without a job.
  function flipPrompt(status) {
    if (!promptBtn || !promptForm || !jobId) return;
    // A draft keeps its Run button until the operator presses it; only
    // the launch handler below changes it.
    if (promptBtn.dataset.action === "launch") return;
    const terminal = TERMINAL_STATUSES[status] === 1;
    const wantAction = terminal ? "rerun" : "cancel";
    if (promptBtn.dataset.action === wantAction) return;
    promptBtn.dataset.action = wantAction;
    promptForm.setAttribute("action", "/jobs/" + jobId + "/" + wantAction);
    // A one-off job (a table export) cannot run again.
    promptForm.hidden = terminal && promptForm.hasAttribute("data-once");
    if (terminal) setButton("Rerun", PLAY_SVG);
    else setButton("Cancel run", STOP_SVG);
  }

  // Set what the button says (and its glyph). ``pending`` locks it while a
  // request is under way.
  function setButton(text, svg, pending) {
    if (!promptBtn) return;
    promptBtn.disabled = !!pending;
    promptBtn.toggleAttribute("data-pending", !!pending);
    promptBtn.title = text;
    promptBtn.setAttribute("aria-label", text);
    if (svg) promptBtn.innerHTML = svg;
    // Only a draft that waits for Run breathes.
    promptBtn.classList.toggle("run-ready", !pending && promptBtn.dataset.action === "launch");
  }

  // Cancel the run in the background (no page reload). The run stays in
  // flight until the worker tears it down, so the badge says "Stopping"
  // and the button is locked until then.
  function requestStop() {
    if (!jobId || stopRequested) return;
    stopRequested = true;
    setStatus("stopping");
    setButton("Stopping…", null, true);
    if (typeof window.fetch !== "function") {
      stopFallback();
      return;
    }
    fetch("/jobs/" + jobId + "/cancel", {
      method: "POST",
      headers: fetchPostHeaders(promptForm),
      credentials: "same-origin",
    })
      .then(function (r) {
        // A refused cancel (403 CSRF, 400 already-terminal, 5xx) must not
        // leave the button stuck on "Stopping…" while the run keeps
        // going: drop the pending lock and hand over to the native form
        // POST so the server's answer is shown to the operator.
        if (!r.ok) stopFallback();
      })
      .catch(stopFallback);
  }

  // Undo the pending "stopping" state and submit the form natively
  // (``HTMLFormElement.submit`` bypasses our submit listener).
  function stopFallback() {
    stopRequested = false;
    setButton("Cancel run", STOP_SVG);
    setStatus("running");
    if (promptForm) promptForm.submit();
  }

  // Rerun the finished run in the background (no full-document reload)
  // and hand off to the smooth in-place navigation in live.js. We POST
  // the same HTML ``/rerun`` route the plain form uses — so the session
  // cookie authorises it exactly as it does for the fallback submit —
  // but with an ``X-Requested-With: fetch`` header so the handler
  // returns the new run's ``instance_id`` as JSON instead of a 303.
  // On success we dispatch ``ovid2:rerun-navigate``; live.js swaps the
  // new run page into ``#main`` and pushes history. Any failure (no
  // fetch, non-2xx, missing id) rejects so the caller can fall back to
  // a plain navigation.
  // ---- "Overwrite the output?" -------------------------------------
  //
  // An address is the exact place a run writes, so starting one into an
  // output that already holds tables answers ``409 overwrite_required``
  // (JSON for our ``X-Requested-With: fetch`` POSTs). The window in
  // ``_run_console.html`` then names those tables. "Overwrite and run"
  // sends the action again with ``confirm_overwrite=true``; closing the
  // window sends nothing and restores the button.
  const OVERWRITE_SHOWN = 50;
  const overwriteDialog = root.querySelector("#overwrite-output");
  let overwriteState = null; // { onConfirm, onCancel } while it is open

  /** Error carrying the 409 payload so callers can open the popup. */
  function OverwriteRequired(data) {
    const err = new Error("overwrite-required");
    err.overwrite = data || {};
    return err;
  }

  // POST a run action (launch / rerun) in the background. Resolves with
  // the JSON body on 2xx; rejects with an ``OverwriteRequired`` error on
  // a ``409 overwrite_required`` and a plain error on anything else.
  function postRunAction(url, confirm) {
    const init = {
      method: "POST",
      headers: fetchPostHeaders(promptForm, { Accept: "application/json" }),
      credentials: "same-origin",
    };
    if (confirm) {
      const body = new FormData();
      body.append("confirm_overwrite", "true");
      init.body = body;
    }
    return fetch(url, init).then(function (r) {
      if (r.status === 409) {
        return r
          .json()
          .catch(function () {
            return null;
          })
          .then(function (data) {
            if (data && data.status === "overwrite_required") {
              throw OverwriteRequired(data);
            }
            throw new Error("action-failed:409");
          });
      }
      if (!r.ok) throw new Error("action-failed:" + r.status);
      return r.json();
    });
  }

  // Ask before replacing. ``onConfirm`` returns a promise for the confirmed
  // POST; when that fails the reason is shown in the window, so the user can
  // try again or cancel.
  function openOverwrite(data, onConfirm, onCancel) {
    if (!overwriteDialog) return false;
    const tables = Array.isArray(data.existing_tables) ? data.existing_tables : [];
    overwriteDialog.querySelector("[data-overwrite-count]").textContent =
      tables.length + (tables.length === 1 ? " table" : " tables");
    const names = tables.slice(0, OVERWRITE_SHOWN).map(String);
    if (tables.length > names.length) names.push("and " + (tables.length - names.length) + " more");
    overwriteDialog.querySelector("[data-overwrite-tables]").replaceChildren(
      ...names.map(function (name) {
        const li = document.createElement("li");
        li.textContent = name;
        return li;
      }),
    );
    overwriteReady("");
    overwriteState = { onConfirm: onConfirm, onCancel: onCancel };
    overwriteDialog.showModal();
    // The safe answer has the focus.
    overwriteDialog.querySelector(".pg-dialog-actions [data-dialog-close]").focus();
    return true;
  }

  function overwriteReady(error) {
    const button = overwriteDialog.querySelector("[data-overwrite-confirm]");
    button.disabled = false;
    button.textContent = "Overwrite and run";
    const line = overwriteDialog.querySelector("[data-overwrite-error]");
    line.textContent = error;
    line.hidden = !error;
  }

  if (overwriteDialog) {
    // Closed without a "yes" (Cancel, Esc, a click beside it).
    overwriteDialog.addEventListener("close", function () {
      const state = overwriteState;
      overwriteState = null;
      if (state && typeof state.onCancel === "function") state.onCancel();
    });
    overwriteDialog.querySelector("[data-overwrite-confirm]").addEventListener("click", function (ev) {
      const state = overwriteState;
      if (!state) return;
      const button = ev.currentTarget;
      button.disabled = true;
      button.textContent = "Starting…";
      Promise.resolve()
        .then(state.onConfirm)
        .then(function () {
          overwriteState = null; // it started: nothing to restore
          overwriteDialog.close();
        })
        .catch(function () {
          overwriteReady("The run did not start. Try again or cancel.");
        });
    });
  }

  let rerunRequested = false;
  function requestRerun(confirm) {
    if (!jobId || rerunRequested) return Promise.reject(new Error("no-job"));
    rerunRequested = true;
    setButton("Starting…", null, true);
    const clearPending = function () {
      rerunRequested = false;
      setButton("Rerun", PLAY_SVG);
    };
    return postRunAction("/jobs/" + jobId + "/rerun", !!confirm)
      .then(function (data) {
        const newId = data && data.instance_id;
        if (!newId) throw new Error("rerun-no-instance-id");
        // Hand off the smooth navigation to live.js (which owns the
        // terminal boot lifecycle). If nobody handles the event, fall
        // back to a plain navigation so the operator still lands on the
        // new run.
        let handled = false;
        try {
          const ev = new CustomEvent("ovid2:rerun-navigate", {
            detail: {
              instanceId: newId,
              url: "/runs/" + encodeURIComponent(newId),
            },
            cancelable: true,
          });
          window.dispatchEvent(ev);
          handled = ev.defaultPrevented;
        } catch (_e) {
          /* CustomEvent unavailable — fall through to hard nav */
        }
        if (!handled) {
          window.location.assign("/runs/" + encodeURIComponent(newId));
        }
        return newId;
      })
      .catch(function (err) {
        clearPending();
        throw err;
      });
  }

  // Launch a draft (draft -> queued) in the background, then re-render
  // this same run page in place via live.js so the console arms its
  // live status poll and Run becomes Cancel run. Rejects on failure so
  // the caller falls back to the native form POST.
  let launchRequested = false;
  function requestLaunch(confirm) {
    if (!jobId || launchRequested) return Promise.reject(new Error("no-job"));
    launchRequested = true;
    setButton("Starting…", null, true);
    return postRunAction("/jobs/" + jobId + "/launch", !!confirm)
      .then(function (data) {
        const id = (data && data.instance_id) || pane.getAttribute("data-instance-id");
        const url = "/runs/" + encodeURIComponent(id);
        let handled = false;
        try {
          const ev = new CustomEvent("ovid2:rerun-navigate", {
            detail: { instanceId: id, url: url },
            cancelable: true,
          });
          window.dispatchEvent(ev);
          handled = ev.defaultPrevented;
        } catch (_e) {
          /* CustomEvent unavailable — fall through to hard nav */
        }
        if (!handled) window.location.assign(url);
        return id;
      })
      .catch(function (err) {
        launchRequested = false;
        setButton("Run", PLAY_SVG);
        throw err;
      });
  }

  // Intercept the Cancel run / Rerun submit so we POST in the background
  // instead of navigating away with a full-document reload. Cancel stays
  // put (same page); Rerun hands off to a smooth in-place swap of the
  // new run page. If the background request cannot start (no fetch, or a
  // synchronous throw), we let the native form POST proceed as a
  // fallback.
  if (promptForm) {
    promptForm.addEventListener("submit", function (ev) {
      if (!promptBtn) return;
      const action = promptBtn.dataset.action;
      if (action === "cancel") {
        ev.preventDefault();
        requestStop();
      } else if (action === "launch" || action === "rerun") {
        if (typeof window.fetch !== "function") return; // native POST fallback
        ev.preventDefault();
        const run = action === "launch" ? requestLaunch : requestRerun;
        run(false).catch(function (err) {
          // Occupied output (409 overwrite_required): ask in place. The
          // request's own catch has already restored the button, so
          // Cancel needs no extra work; confirming re-POSTs with
          // ``confirm_overwrite=true`` and navigates on success.
          if (err && err.overwrite && openOverwrite(err.overwrite, function () {
            return run(true);
          })) {
            return;
          }
          // Any other failure: fall back to the native form POST so the
          // click is never a dead end (the server renders the full-page
          // confirmation / error there).
          try {
            promptForm.submit();
          } catch (_e) {
            /* give up silently — the button was re-enabled by the catch */
          }
        });
      }
    });
  }

  function applyStatusFromEvent(rec) {
    const k = rec && rec.kind;
    // A run that was already terminal at page load must never be driven
    // back to a live state by replayed history. The event log of a
    // cancelled run still contains the ``instance.started`` from when it
    // was launched; replaying it here would flip the badge to "Running"
    // and the button back to Cancel run. The
    // server-provided ``data-status`` (queued/running only when the run
    // is genuinely in-flight) is authoritative, so ignore status
    // transitions from the historical stream for terminal-on-load runs.
    if (startedTerminal) return;
    if (k === "instance.started") {
      setStatus("running");
    } else if (k === "instance.finished") {
      const ok = getExtra(rec, "success", true);
      // If the operator asked to stop, report the terminal state as a
      // cancellation regardless of the SIGTERM exit status.
      setStatus(stopRequested ? "cancelled" : ok ? "done" : "failed");
    }
    // ``table.failed`` / ``batch.failed`` are deliberately NOT run-terminal:
    // the pipeline moves on to the next table after a table failure, so
    // the run is still in flight and Cancel run must stay. Only
    // ``instance.finished``, the end of the event stream (``onFinished``)
    // or the server job status (``syncServerStatus``) end the run.
  }

  // Follow the server-side job status (the marker in ``#run-job-status``,
  // polled by HTMX). The server is authoritative: while it says queued /
  // running the button is Cancel run, once terminal it is Rerun.
  function syncServerStatus(status, endedAtMs, startedAtMs) {
    const s = String(status || "").toLowerCase();
    if (!s || startedTerminal) return;
    // The worker's start comes before the first line of the event log.
    if (startedAtMs > 0 && !(startedAtEpochMs > 0)) startedAtEpochMs = startedAtMs;
    if (TERMINAL_STATUSES[s] === 1) {
      setStatus(s);
      flipPrompt(s);
      // The server says nothing is running any more: stop every clock
      // even when the event log never got an ``instance.finished``
      // (SIGKILLed worker, crashed container, cancelled run).
      stopClocks(endedAtMs);
      return;
    }
    if ((s === "running" || s === "queued") && !stopRequested && !finished) {
      setStatus(s);
    }
  }

  // ---- elapsed counter --------------------------------------------
  //
  // The clock is anchored to the *real job start* (server-provided
  // ``data-started-at-ms`` epoch on the pane) rather than to page-load
  // time, so a browser refresh mid-run resumes the counter instead of
  // restarting it from zero. We correct for client/server wall-clock
  // skew using ``data-server-now-ms`` (the server's epoch at render
  // time) so a mis-set client clock doesn't distort the value. When
  // the job hasn't started yet (queued) the box keeps the server's text;
  // when it has already ended we freeze at (ended - started).
  //
  // These anchors are mutable so the reader can back-fill them from the
  // streamed ``instance.started`` / ``instance.finished`` event ``ts``
  // when the page was opened *before* the worker recorded
  // ``started_at`` / ``ended_at``. Without this the counter stands still
  // until the operator refreshes the page.
  let startedAtEpochMs = numAttr(pane, "data-started-at-ms", 0);
  let endedAtEpochMs = numAttr(pane, "data-ended-at-ms", 0);
  const serverNowEpochMs = numAttr(pane, "data-server-now-ms", 0);
  // Skew = (client epoch at mount) - (server epoch at render). Subtract
  // it from the client clock so ``clientNow - skew ≈ serverNow``.
  const clientSkewMs = serverNowEpochMs > 0 ? Date.now() - serverNowEpochMs : 0;
  // The job status at render time. A *terminal* status (done / failed /
  // cancelled) means nothing is actually running, so the clock must be
  // frozen — never live-ticking. Previously the clock only froze when
  // BOTH ``started_at`` and ``ended_at`` were present; a terminal run
  // that never recorded ``ended_at`` (orphaned worker, crash-recovery)
  // would tick ``Date.now() - started`` forever, growing larger every
  // time the page was opened even though nothing was running.
  const TERMINAL_STATUSES = { done: 1, failed: 1, cancelled: 1 };
  const initialStatus = (pane.getAttribute("data-status") || "").toLowerCase();
  const startedTerminal = TERMINAL_STATUSES[initialStatus] === 1;
  // Seed the button from the server-provided status. When the run is
  // already terminal at load (done / failed / *cancelled*), it is Rerun up
  // front and stays so. This is the authoritative signal: a cancelled
  // worker that was SIGKILLed before it could emit ``instance.finished``
  // leaves an event log that ends on a stale ``instance.started``; without
  // this seed the reader would replay that ``instance.started`` and flip
  // the button back to Cancel run, and — because ``page.finished`` never
  // turns true — no ``onFinished`` ever fires to correct it.
  if (startedTerminal) {
    flipPrompt(initialStatus);
  }
  let frozenTotalMs =
    startedAtEpochMs > 0 && endedAtEpochMs > 0
      ? Math.max(0, endedAtEpochMs - startedAtEpochMs)
      : null;
  // Terminal on load with no explicit end anchor: freeze to a fixed
  // value (best available end minus start) instead of ticking live.
  if (frozenTotalMs == null && startedTerminal && startedAtEpochMs > 0) {
    const endAnchor =
      endedAtEpochMs > 0
        ? endedAtEpochMs
        : serverNowEpochMs > 0
          ? serverNowEpochMs
          : Date.now() - clientSkewMs;
    frozenTotalMs = Math.max(0, endAnchor - startedAtEpochMs);
  }
  let elapsedRaf = null;
  let totalLastText = "";
  let currentLastText = "";
  // When the run is already terminal at load, stop the rAF loop after a
  // single paint so the frozen value is shown once and never animates.
  let finished = startedTerminal;

  // Back-fill the start anchor from an ``instance.started`` (or the
  // first ``table.started``) event ``ts`` when we don't already have
  // one. The event ``ts`` is server-UTC epoch, so it needs no skew
  // correction relative to itself — but ``tickElapsed`` compares it
  // against ``Date.now() - clientSkewMs`` (server-aligned), which is
  // exactly right.
  function backfillStartFromEvent(rec) {
    if (startedAtEpochMs > 0) return;
    const ms = parseTsMs(rec && rec.ts);
    if (ms == null || ms <= 0) return;
    startedAtEpochMs = ms;
  }

  // Back-fill (and freeze) the end anchor from ``instance.finished``.
  function backfillEndFromEvent(rec) {
    if (endedAtEpochMs > 0) return;
    const ms = parseTsMs(rec && rec.ts);
    if (ms != null && ms > 0) {
      endedAtEpochMs = ms;
      if (startedAtEpochMs > 0) {
        frozenTotalMs = Math.max(0, endedAtEpochMs - startedAtEpochMs);
      }
    }
  }

  function fmtClock(ms) {
    // ovid-style MM:SS.s per-job timer (tenths of a second).
    const totalMs = Math.max(0, Math.floor(ms));
    const secFloor = Math.floor(totalMs / 1000);
    const mm = Math.floor(secFloor / 60);
    const ss = secFloor % 60;
    const tenths = Math.floor((totalMs % 1000) / 100);
    return (
      String(mm).padStart(2, "0") + ":" +
      String(ss).padStart(2, "0") + "." + tenths
    );
  }

  function paintElapsed(now) {
    // ``now`` is a ``performance.now()`` high-res timestamp (rAF) or a
    // fallback for the one-shot terminal paint; for the wall-clock
    // elapsed we use ``Date.now()`` corrected for server skew and
    // anchored to the job's real start epoch.
    let total;
    if (frozenTotalMs != null) {
      total = frozenTotalMs;
    } else if (startedAtEpochMs > 0 && !finished) {
      // Only tick live while the run is genuinely in-flight: a finished
      // run with no frozen total must not count up forever.
      total = Date.now() - clientSkewMs - startedAtEpochMs;
    } else {
      total = null; // job not started yet (or finished with no anchors)
    }
    // The footer's "Total Elapsed Time". A clock that has stopped takes the
    // colour of how the run ended.
    const totalText = total == null ? "—" : fmtClock(total);
    if (totalEl) {
      if (totalText !== totalLastText) {
        totalEl.textContent = totalText;
        totalLastText = totalText;
      }
      const stopped = frozenTotalMs != null || finished;
      const end = stopped && statusEl ? statusEl.dataset.status || "" : "";
      totalEl.classList.toggle("is-stopped", stopped);
      if ((totalEl.dataset.finalStatus || "") !== end) totalEl.dataset.finalStatus = end;
    }
    // Live per-table timer: animate while a table is active, freeze
    // to the last completed table's duration otherwise.
    if (currentEl) {
      let txt;
      if (activeTable && !finished) {
        txt =
          (activeTable.name ? activeTable.name + " " : "") +
          fmtClock((now || 0) - activeTable.startedMs);
      } else {
        txt = frozenCurrentText || "—";
      }
      if (txt !== currentLastText) {
        currentEl.textContent = txt;
        currentLastText = txt;
      }
    }
  }

  function tickElapsed(now) {
    if (finished) return;
    paintElapsed(now);
    elapsedRaf = requestAnimationFrame(tickElapsed);
  }
  // Always paint once so a run that is already terminal at load shows
  // its frozen elapsed value. Only drive the animation loop when the
  // run is still live.
  paintElapsed(typeof performance !== "undefined" ? performance.now() : 0);
  if (!finished) {
    elapsedRaf = requestAnimationFrame(tickElapsed);
  }

  // ---- terminal-state broadcast -----------------------------------
  //
  // When the run reaches a terminal state (or the ``job-status``
  // badge might have changed for another reason), we fire a
  // ``ovid2:job-status-nudge`` event on ``window`` so the HTMX
  // wrapper on the run-detail page can trigger an immediate
  // re-fetch of ``/partials/runs/{id}/status`` instead of waiting
  // for its next poll.
  function nudgeJobStatus(reason) {
    try {
      window.dispatchEvent(
        new CustomEvent("ovid2:job-status-nudge", {
          detail: { instanceId, reason },
        }),
      );
    } catch (e) {
      /* ignore — older browsers won't fire the event */
    }
  }

  // ---- reader -----------------------------------------------------
  const reader = createEventReader({
    instanceId,
    pollMs,
    limit: 200,
    onEvents(events) {
      // Share the raw batch with an external consumer (the per-table
      // panel) before we turn events into terminal lines.
      if (onEventsConsumer) {
        try {
          onEventsConsumer(events);
        } catch (e) {
          /* never let the panel break the terminal */
        }
      }
      const rendered = [];
      for (const rec of events) {
        applyMetaFromEvent(rec);
        applyStatusFromEvent(rec);
        // Drive the ovid-style live per-table timer.
        const k = rec && rec.kind;
        if (k === TERMINAL_KINDS.INSTANCE_STARTED) {
          // Back-fill the elapsed-clock start anchor so the counter
          // begins ticking without a page refresh when the page was
          // opened while the job was still queued.
          backfillStartFromEvent(rec);
        } else if (k === TERMINAL_KINDS.INSTANCE_FINISHED) {
          backfillEndFromEvent(rec);
        }
        if (k === TERMINAL_KINDS.TABLE_STARTED) {
          // Also a safety-net start anchor: some runs never emit a
          // distinct ``instance.started`` before the first table.
          backfillStartFromEvent(rec);
          beginTable(rec.table, parseTsMs(rec.ts));
        } else if (k === "stage.progress" && rec.table && rec.extra && rec.extra.state) {
          // Multi-phase runs (legacy_ovid: map every table, *then* fix,
          // *then* write) re-activate tables per phase. Point the current
          // clock at "<stage> · <table>" so a later phase never looks
          // finished just because every table already left phase one.
          const label = (rec.stage ? rec.stage + " \u00b7 " : "") + rec.table;
          const sameTable =
            activeTable &&
            (activeTable.name === String(rec.table) ||
              activeTable.name.endsWith(" \u00b7 " + rec.table));
          if (rec.extra.state === "active") {
            // Same table moving to its next stage keeps its clock; a table
            // re-activated by a later phase starts a fresh one.
            if (sameTable) activeTable.name = label;
            else beginTable(label, parseTsMs(rec.ts));
          } else if (rec.extra.state === "waiting" && sameTable) {
            endTable(rec.table, null);
          }
        } else if (
          k === TERMINAL_KINDS.TABLE_COMPLETED ||
          k === TERMINAL_KINDS.TABLE_FAILED
        ) {
          endTable(rec.table, rec.elapsed_ms);
        }
        const line = formatEvent(rec);
        if (line) rendered.push(line);
        // Terminal-state signals get an immediate nudge to the
        // job-status HTMX partial so the badge flips within one
        // network round-trip instead of within one poll interval.
        if (
          k === TERMINAL_KINDS.INSTANCE_FINISHED ||
          k === TERMINAL_KINDS.BATCH_COMPLETED ||
          k === TERMINAL_KINDS.BATCH_FAILED ||
          k === TERMINAL_KINDS.TABLE_FAILED
        ) {
          nudgeJobStatus(k);
        }
      }
      if (rendered.length) render(rendered);
    },
    onFinished() {
      // Freeze the total-elapsed clock. If no end anchor arrived (no
      // ``instance.finished`` event), snapshot the live value now so
      // the page shows a stable duration.
      if (frozenTotalMs == null && startedAtEpochMs > 0) {
        frozenTotalMs = Math.max(0, Date.now() - clientSkewMs - startedAtEpochMs);
      }
      finished = true;
      // Freeze the per-table timer if a table was still marked
      // active when the stream ended.
      if (activeTable) endTable(activeTable.name, null);
      if (currentEl && frozenCurrentText) {
        currentEl.textContent = frozenCurrentText;
      }
      // Paint the frozen value one last time — the rAF loop stops once
      // ``finished`` is set, so without this the page keeps its last live
      // text instead of the final frozen duration.
      paintElapsed(typeof performance !== "undefined" ? performance.now() : 0);
      nudgeJobStatus("stream.finished");
      // The stream is over, so the run is no longer in-flight: make sure
      // the button says Rerun even if we never observed an explicit
      // terminal status event (e.g. a crash-recovered run).
      const shown = statusEl ? statusEl.dataset.status : "";
      if (TERMINAL_STATUSES[shown] !== 1) {
        flipPrompt("done");
      }
      // Freeze the cursor into a "done" state.
      const c = pane.querySelector(".term-cursor");
      if (c) c.style.animation = "none";
    },
  });

  pane.dataset.mounted = "1";

  // Freeze the total + per-table clocks and stop the event poll. Shared
  // by the server-status sync; idempotent.
  function stopClocks(endedAtMs) {
    if (finished) return;
    const end = Number(endedAtMs);
    if (frozenTotalMs == null && startedAtEpochMs > 0) {
      const endAnchor = Number.isFinite(end) && end > 0 ? end : Date.now() - clientSkewMs;
      frozenTotalMs = Math.max(0, endAnchor - startedAtEpochMs);
    }
    finished = true;
    if (activeTable) endTable(activeTable.name, null);
    if (elapsedRaf != null) cancelAnimationFrame(elapsedRaf);
    elapsedRaf = null;
    paintElapsed(typeof performance !== "undefined" ? performance.now() : 0);
    const c = pane.querySelector(".term-cursor");
    if (c) c.style.animation = "none";
    // Give the reader one more poll to pick up any trailing events,
    // then stop it so nothing keeps polling a finished run.
    setTimeout(() => {
      try {
        reader.close();
      } catch (_e) {
        /* ignore */
      }
    }, Math.max(1500, pollMs || 0));
  }

  function close() {
    reader.close();
    if (elapsedRaf != null) cancelAnimationFrame(elapsedRaf);
    finished = true;
    delete pane.dataset.mounted;
  }

  return { close, syncServerStatus };
}

/* ------------------------------------------------------------------ */
/* small helpers                                                      */
/* ------------------------------------------------------------------ */

function numAttr(el, name, fallback) {
  const raw = el.getAttribute(name);
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : fallback;
}

function getExtra(rec, key, fallback) {
  if (rec && rec.extra && key in rec.extra) return rec.extra[key];
  if (rec && key in rec) return rec[key];
  return fallback;
}

function escapeHtml(s) {
  const str = String(s == null ? "" : s);
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export default { id: "terminal", mount: mountTerminal };
