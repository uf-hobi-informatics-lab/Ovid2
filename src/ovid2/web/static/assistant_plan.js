/* Assistant operation router — opening drafts and driving plans.
 *
 * ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
 *
 * window.Ovid2Assistant.openTarget(o) opens one draft the web tier has
 * already validated and stored:
 *   - o.url   — a page in draft mode (must match ASSISTANT_PAGES);
 *   - o.draft — {method, path, body}: a non-executing API draft (draft run,
 *               draft report; must match ASSISTANT_DRAFT_PATHS). The result
 *               is recorded on the draft (…/drafts/<id>:complete) so a plan
 *               can verify it, then its page opens.
 * Both lists are pinned to resources/agent_tools/operations.yaml by
 * tests/contract/test_assistant_operations_catalogue.py.
 *
 * The plan strip (#assistant-plan, rendered by base.html) polls
 * GET /api/v1/assistant/plans/<id>, which verifies the current step on the
 * server. When a step is verified the server opens the next step's draft
 * and this script navigates there after a short, cancellable notice.
 */
(function () {
  "use strict";

  var ASSISTANT_PAGES = [
    "/submit",
    "/connections/new",
    "/addresses/new/step2",
    "/engines/new",
    "/pipelines/new",
    "/pipelines/{pipeline}/edit",
    "/connections/{connection}/edit",
    "/addresses/{address}/edit",
    "/engines/{engine}/edit",
    "/workflows/{workflow}",
    "/settings",
    "/llms/new"
  ];
  var ASSISTANT_DRAFT_PATHS = [
    "/api/v1/pipelines/{pipeline}/draft",
    "/api/v1/report-drafts"
  ];

  function toRegex(template) {
    var parts = template.split(/\{[a-z_][a-z0-9_]*\}/);
    var esc = parts.map(function (p) { return p.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&"); });
    return new RegExp("^" + esc.join("[A-Za-z0-9_.%-]+") + "$");
  }
  var PAGE_RE = ASSISTANT_PAGES.map(toRegex);
  var DRAFT_RE = ASSISTANT_DRAFT_PATHS.map(toRegex);

  function allowed(list, path) {
    return list.some(function (re) { return re.test(path); });
  }

  function pathOf(url) {
    try { return new URL(url, window.location.href); } catch (e) { return null; }
  }

  function apiFetch(url, opts) {
    opts = opts || {};
    opts.credentials = "same-origin";
    opts.headers = Object.assign({ "Accept": "application/json" }, opts.headers || {});
    if (opts.body !== undefined) opts.headers["Content-Type"] = "application/json";
    return fetch(url, opts).then(function (resp) {
      return resp.text().then(function (txt) {
        var data = null;
        try { data = JSON.parse(txt); } catch (e) { data = txt; }
        return { ok: resp.ok, status: resp.status, data: data };
      });
    });
  }

  /* Open a stored draft. Resolves to the URL navigated to, or rejects. */
  function openTarget(o) {
    if (!o) return Promise.reject(new Error("Nothing to open."));
    if (o.url) {
      var u = pathOf(o.url);
      if (!u || u.origin !== window.location.origin || !allowed(PAGE_RE, u.pathname)) {
        return Promise.reject(new Error("Refused: not an assistant draft page."));
      }
      window.location.assign(u.pathname + u.search);
      return Promise.resolve(u.pathname + u.search);
    }
    var d = o.draft;
    if (!d || d.method !== "POST" || !allowed(DRAFT_RE, d.path || "")) {
      return Promise.reject(new Error("Refused: not an assistant draft route."));
    }
    return apiFetch(d.path, { method: "POST", body: JSON.stringify(d.body || {}) }).then(function (r) {
      if (!r.ok || !r.data || typeof r.data !== "object") {
        var detail = r.data && r.data.detail;
        throw new Error("HTTP " + r.status + (detail ? ": " + (typeof detail === "string" ? detail : JSON.stringify(detail)) : ""));
      }
      var outputs = {};
      var next = null;
      if (r.data.report_id) {
        outputs.report_id = String(r.data.report_id);
        next = "/reports/" + encodeURIComponent(r.data.report_id);
      } else if (r.data.instance_id) {
        if (r.data.job_id) outputs.job_id = String(r.data.job_id);
        next = "/runs/" + encodeURIComponent(r.data.instance_id);
      }
      var record = o.draft_id
        ? apiFetch("/api/v1/assistant/drafts/" + encodeURIComponent(o.draft_id) + ":complete",
            { method: "POST", body: JSON.stringify(outputs) })
        : Promise.resolve(null);
      return record.then(function () {
        if (next) window.location.assign(next);
        return next;
      });
    });
  }

  window.Ovid2Assistant = { openTarget: openTarget, pages: ASSISTANT_PAGES.slice() };

  /* ---------------- plan strip ---------------- */

  var root = document.getElementById("assistant-plan");
  if (!root) return;
  var planId = root.getAttribute("data-plan-id") || "";
  if (!/^[A-Za-z0-9]{1,64}$/.test(planId)) return;
  var notice = root.querySelector("[data-plan-notice]");
  var openLink = root.querySelector("[data-plan-open]");
  var retryBtn = root.querySelector('[data-plan-action="retry"]');
  var list = root.querySelector("[data-plan-steps]");
  var pos = root.querySelector("[data-plan-pos]");
  var pending = null;
  var timer = null;

  function say(text) {
    if (!notice) return;
    notice.textContent = text || "";
    notice.hidden = !text;
  }

  function draw(plan) {
    if (!plan) return;
    if (pos) {
      pos.textContent = plan.current ? ("step " + plan.current + " of " + plan.total) :
        (plan.status === "done" ? "done" : plan.status);
    }
    if (list) {
      list.textContent = "";
      (plan.steps || []).forEach(function (s) {
        var li = document.createElement("li");
        li.className = "assistant-plan-step is-" + String(s.status || "pending").replace(/[^a-z]/g, "");
        li.appendChild(document.createTextNode(String(s.label || s.operation) + " "));
        var st = document.createElement("span");
        st.className = "assistant-plan-state";
        st.textContent = s.status + (s.error ? " — " + s.error : "");
        li.appendChild(st);
        list.appendChild(li);
      });
    }
    var cur = plan.current ? plan.steps[plan.current - 1] : null;
    if (openLink) {
      var here = cur && cur.url && pathOf(cur.url);
      var onIt = here && here.pathname === window.location.pathname;
      openLink.hidden = !(cur && cur.url && cur.status === "drafted" && !onIt);
      if (cur && cur.url) openLink.setAttribute("href", cur.url);
    }
    if (retryBtn) retryBtn.hidden = !(plan.status === "paused");
    if (plan.status === "done") {
      say("Plan finished — every step is done.");
      root.classList.add("is-done");
    } else if (plan.status === "paused" && cur) {
      say("Step " + plan.current + " needs attention" + (cur.error ? ": " + cur.error : ".") +
          " Retry it, skip it, or ask the assistant why.");
    } else if (plan.status === "cancelled") {
      root.hidden = true;
    }
  }

  function goNext(open, label) {
    if (!open) return;
    if (!open.url && !open.draft) {
      // The step cannot open yet (a value it needs is unknown).
      say("Step " + (open.step || "") + " · " + (open.label || "next step") + " needs: " +
          ((open.missing_labels || []).join(", ") || "more detail") +
          ". Tell the assistant, or skip the step.");
      return;
    }
    var seconds = 3;
    say("✓ Step done — opening “" + (open.label || label || "the next step") + "” in " + seconds + "s.");
    var stay = document.createElement("button");
    stay.type = "button";
    stay.className = "button small secondary";
    stay.setAttribute("data-assistant-control", "off");
    stay.textContent = "Stay here";
    stay.addEventListener("click", function () {
      if (pending) { window.clearTimeout(pending); pending = null; }
      say("Next step is ready — use Open step when you are.");
      if (openLink && open.url) { openLink.hidden = false; openLink.setAttribute("href", open.url); }
    });
    notice.appendChild(document.createTextNode(" "));
    notice.appendChild(stay);
    pending = window.setTimeout(function () {
      pending = null;
      openTarget(open).catch(function (err) { say(err.message); });
    }, seconds * 1000);
  }

  function poll() {
    apiFetch("/api/v1/assistant/plans/" + encodeURIComponent(planId)).then(function (r) {
      if (!r.ok) { root.hidden = true; return; }
      var plan = r.data;
      draw(plan);
      if (plan.open) { goNext(plan.open); return; }
      var cur = plan.current ? plan.steps[plan.current - 1] : null;
      // Keep checking while something can change without a page load.
      if (plan.status === "active" && cur && (cur.status === "running" || cur.status === "submitted")) {
        timer = window.setTimeout(poll, 10000);
      }
    }).catch(function () { /* the strip is advisory; a failed poll leaves it as rendered */ });
  }

  root.addEventListener("click", function (ev) {
    var btn = ev.target.closest("[data-plan-action]");
    if (!btn) return;
    var action = btn.getAttribute("data-plan-action");
    if (["skip", "retry", "cancel"].indexOf(action) < 0) return;
    if (action === "cancel" && !window.confirm("Cancel this plan? Nothing already created is undone.")) return;
    if (timer) { window.clearTimeout(timer); timer = null; }
    apiFetch("/api/v1/assistant/plans/" + encodeURIComponent(planId) + ":" + action, { method: "POST", body: "{}" })
      .then(function (r) {
        if (!r.ok) { say("HTTP " + r.status); return; }
        draw(r.data);
        if (r.data.open) goNext(r.data.open);
      });
  });

  poll();
})();
