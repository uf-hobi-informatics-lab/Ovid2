/* The Reports page (/reports), over /api/v1/reports* and
 * /api/v1/report-results.
 *
 * Two lists behind two tabs: the reports, and the results of finished runs
 * they are drawn from. A run may leave several report sources; the server
 * groups them into one result and names the templates each result can fill. Their rows are clones of
 * the rows in the page's <template data-row>s, which cards.row drew, so this
 * file decides what a row says and never how it looks. Three windows: "New
 * report" (POST /reports), "Add an older run" (POST /report-sources/ingest)
 * and "New trend" (POST /report-sources/trend).
 *
 * ?tab=sources opens the second tab, ?ingest=<instance_id> adds that run's
 * results first and ?source=<id> opens "New report" for its result. Everything from
 * the API is written with textContent.
 */
(function () {
  "use strict";

  var root = document.getElementById("report-library");
  if (!root) return;
  var words = window.Ovid2Words;
  var canWrite = root.getAttribute("data-can-write") === "true";
  var state = { reports: [], results: [], on: null, chosen: null };

  function $(sel, el) { return (el || root).querySelector(sel); }
  function $$(sel, el) { return Array.prototype.slice.call((el || root).querySelectorAll(sel)); }
  function el(tag, attrs, text) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text != null) n.textContent = text;
    return n;
  }
  function listText(parts) { return parts.filter(Boolean).join(", "); }
  function when(iso) { return words.inSentence(words.when(iso)); }

  function api(method, path, body) {
    var opts = { method: method, credentials: "same-origin", headers: { Accept: "application/json" } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    return fetch("/api/v1" + path, opts).then(function (r) {
      return r.text().then(function (t) {
        var data; try { data = t ? JSON.parse(t) : null; } catch (e) { data = t; }
        if (!r.ok) {
          var d = data && data.detail, msg = typeof d === "string" ? d : (d && d.message) || ("HTTP " + r.status);
          var err = new Error(msg); err.status = r.status; err.errors = (d && d.errors) || []; throw err;
        }
        return data;
      });
    });
  }

  // The line below the title. ``undo`` is a button that takes the cause away.
  function notice(text, kind, undo) {
    var b = null;
    if (undo) {
      b = el("button", { type: "button", "class": "button small", "data-assistant-control": "off" }, undo.label);
      b.addEventListener("click", function () { notice(""); undo.run(); });
    }
    window.Ovid2Say(text, kind, b);
  }
  function failed(e) { notice(e.message, "error"); }

  /* One row: a clone of the page's own. "{}" anywhere in it is the name. */
  function row(kind, parts) {
    var li = $('template[data-row="' + kind + '"]').content.firstElementChild.cloneNode(true);
    $$("*", li).concat(li).forEach(function (n) {
      Array.prototype.forEach.call(n.attributes, function (a) {
        if (a.value.indexOf("{}") === -1) return;
        a.value = a.value.replace("{}", a.name === "data-assistant-item" ? parts.item : parts.name);
      });
    });
    $(".pg-row-name", li).textContent = parts.name;
    if (parts.href) $(".pg-row-name", li).setAttribute("href", parts.href);
    $(".pg-row-sub", li).textContent = parts.sub;
    $(".pg-row-meta", li).textContent = parts.meta;
    var badge = $(".pg-row-status .badge", li);
    if (badge && parts.badge) { badge.textContent = parts.badge[0]; badge.classList.add(parts.badge[1]); }
    else if (badge) badge.remove();
    return li;
  }

  // The rows, the count beside the search, and what to say when there are none.
  function draw(tab, rows, all, noun, filtered) {
    $("[data-" + tab + "]").replaceChildren.apply($("[data-" + tab + "]"), rows);
    var panel = $('[data-tab="' + tab + '"]');
    $("[data-list-count]", panel).textContent = rows.length === all
      ? words.plural(all, noun) : rows.length + " of " + all + " shown";
    $('[data-none="' + tab + '"]').hidden = rows.length > 0 || !filtered;
    $('[data-empty="' + tab + '"]').hidden = rows.length > 0 || filtered;
  }

  function fill(select, options, current) {
    var first = select.options[0];
    select.replaceChildren(first);
    options.forEach(function (o) { select.appendChild(el("option", { value: o[0] }, o[1])); });
    select.value = options.some(function (o) { return o[0] === current; }) ? current : "";
  }

  /* ---------------- reports ---------------- */

  function loadReports() {
    var qs = new URLSearchParams();
    var scope = $("[data-scope]").value, folder = $("[data-folder]").value;
    if (scope === "archived") qs.set("archived", "true");
    else qs.set("scope", scope || "all");
    if (folder) qs.set("folder", folder);
    return api("GET", "/reports?" + qs.toString()).then(function (d) {
      state.reports = d.reports || [];
      var folders = (d.folders || []).filter(function (f) { return f.folder; });
      fill($("[data-folder]"), folders.map(function (f) { return [f.folder, f.folder + " (" + f.count + ")"]; }), folder);
      var known = $("[data-folder-list]");
      if (known) known.replaceChildren.apply(known, folders.map(function (f) { return el("option", { value: f.folder }); }));
      var tags = {};
      state.reports.forEach(function (r) { (r.tags || []).forEach(function (t) { tags[t] = true; }); });
      fill($("[data-tag]"), Object.keys(tags).sort().map(function (t) { return [t, t]; }), $("[data-tag]").value);
      drawReports();
    }).catch(function (e) { notice("The reports could not be read: " + e.message, "error"); });
  }

  function drawReports() {
    var tag = $("[data-tag]").value, sort = $("[data-sort]").value;
    var typed = $("[data-q]").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    var shown = state.reports.filter(function (r) {
      if (tag && (r.tags || []).indexOf(tag) === -1) return false;
      if (state.on && state.on.indexOf(r.source_id) === -1) return false;
      var text = [r.title, r.description, r.folder, r.owner].concat(r.tags || []).join(" ").toLowerCase();
      return typed.every(function (w) { return text.indexOf(w) !== -1; });
    });
    shown.sort(function (a, b) {
      if (sort === "title") return a.title.localeCompare(b.title);
      var k = sort === "created" ? "created_at" : "updated_at";
      return (b[k] || "").localeCompare(a[k] || "");
    });
    var filtered = !!(tag || typed.length || state.on || $("[data-scope]").value || $("[data-folder]").value);
    draw("reports", shown.map(reportRow), state.reports.length, "report", filtered);
  }

  function reportState(r) {
    if (r.status === "draft") return ["Draft", "status-draft"];
    if (r.permission === "edit") return ["Can edit", "is-off"];
    if (r.permission !== "owner") return ["View only", "is-off"];
    return r.shared ? ["Shared", "is-on"] : null;
  }

  function reportRow(r) {
    var url = "/reports/" + encodeURIComponent(r.report_id);
    var tags = (r.tags || []).map(function (t) { return "#" + t; }).join(" ");
    var holds = words.plural(r.sections, "section") + ", " + words.plural(r.blocks, "block").toLowerCase();
    var li = row("report", {
      name: r.title, item: r.report_id, href: url,
      sub: [r.description || holds, tags].filter(Boolean).join(" "),
      meta: listText([r.permission === "owner" ? "" : "by " + r.owner, r.folder, "changed " + when(r.updated_at)]),
      badge: reportState(r),
    });
    var fav = $("[data-favourite]", li);
    fav.setAttribute("aria-pressed", r.favorite ? "true" : "false");
    fav.addEventListener("click", function () {
      api("PUT", url + "/favorite", { favorite: !r.favorite })
        .then(function () { r.favorite = !r.favorite; drawReports(); }).catch(failed);
    });
    var restore = $("[data-restore]", li);
    if (!r.archived || r.permission !== "owner") restore.remove();
    else restore.addEventListener("click", function () {
      api("POST", url + "/restore", {})
        .then(function () { notice("Restored " + r.title + ".", "ok"); loadReports(); }).catch(failed);
    });
    return li;
  }

  /* ---------------- results ---------------- */

  // Every result with its templates; the lists filter what is here.
  function loadResults() {
    return api("GET", "/report-results?limit=500").then(function (d) {
      state.results = d.results || [];
      var kinds = {};
      state.results.forEach(function (r) { kinds[r.kind_label] = true; });
      fill($("[data-src-kind]"), Object.keys(kinds).sort().map(function (k) { return [k, k]; }), $("[data-src-kind]").value);
    });
  }

  function refreshResults() {
    return loadResults().then(drawResults)
      .catch(function (e) { notice("The results could not be read: " + e.message, "error"); });
  }

  // Words typed anywhere in the name, the path, the templates or the run id.
  function matches(r, typed) {
    var text = [r.name, r.path, r.pipeline, r.result_id].concat(r.templates.map(function (t) { return t.name; })).join(" ").toLowerCase();
    return typed.trim().toLowerCase().split(/\s+/).every(function (w) { return text.indexOf(w) !== -1; });
  }

  function drawResults() {
    var q = $("[data-src-q]").value, kind = $("[data-src-kind]").value;
    var shown = state.results.filter(function (r) { return (!kind || r.kind_label === kind) && matches(r, q); });
    draw("sources", shown.map(resultRow), state.results.length, "result", !!(q.trim() || kind));
  }

  function resultRow(r) {
    var li = row("source", {
      name: r.name, item: r.result_id,
      sub: r.templates.map(function (t) { return t.name; }).join(", "),
      meta: when(r.generated_at),
    });
    if (r.path) $(".pg-row-name", li).setAttribute("title", r.path);
    var from = $("[data-report-from]", li);
    if (from) from.addEventListener("click", function () { openNew(r.result_id); });
    $("[data-reports-on]", li).addEventListener("click", function () {
      state.on = r.sources.map(function (s) { return s.source_id; });
      showTab("reports");
      loadReports();
      notice("Only reports drawn from " + r.name + ".", "", { label: "Show all", run: function () { state.on = null; loadReports(); } });
    });
    var run = $("a.pg-menu-item", li);
    if (r.instance_id) run.setAttribute("href", "/runs/" + encodeURIComponent(r.instance_id));
    else run.remove();  // a trend is made from several runs
    return li;
  }

  function showTab(name) {
    $$("[data-tab]").forEach(function (t) { t.hidden = t.getAttribute("data-tab") !== name; });
    $$("[data-tab-btn]").forEach(function (b) {
      b.setAttribute("aria-selected", b.getAttribute("data-tab-btn") === name ? "true" : "false");
    });
    var url = new URL(window.location.href);
    if (name === "sources") url.searchParams.set("tab", name); else url.searchParams.delete("tab");
    window.history.replaceState(null, "", url.pathname + url.search);
    if (name === "sources") refreshResults();
  }

  /* ---------------- windows ---------------- */

  // One choice of "New report": a radio button, a name and a line below it.
  function option(group, value, name, sub, checked) {
    var input = el("input", { type: "radio", name: group, value: value, "data-assistant-control": "off" });
    input.checked = checked;
    var text = el("span", { "class": "pg-option-text" });
    text.append(el("span", { "class": "pg-option-name" }, name));
    if (sub) text.append(el("span", { "class": "pg-option-sub" }, sub));
    var label = el("label", { "class": "pg-option" });
    label.append(input, text);
    return label;
  }

  function drawChoices() {
    var q = $("[data-new-q]").value, box = $("[data-new-results]");
    var shown = state.results.filter(function (r) { return matches(r, q); });
    box.replaceChildren.apply(box, shown.map(function (r) {
      return option("result", r.result_id, r.name, when(r.generated_at), r === state.chosen);
    }));
    $("[data-new-none]").hidden = shown.length > 0;
  }

  // The templates follow the result: only what it can fill, the best first.
  function chooseResult(id) {
    var r = state.results.filter(function (x) { return x.result_id === id; })[0];
    if (!r) return;
    state.chosen = r;
    var box = $("[data-new-templates]");
    box.replaceChildren.apply(box, r.templates.map(function (t, i) {
      return option("template", String(i), t.name + (t.builtin ? "" : " (added)"), t.description, i === 0);
    }).concat([option("template", "", "Empty report", "", !r.templates.length)]));
    box.scrollTop = 0;
    var note = $("[data-new-missing]");
    note.textContent = r.missing.join(" ");
    note.hidden = !r.missing.length;
    $("[data-new-errors]").hidden = true;
  }

  // ``id`` is a result or one of its sources; without it the newest is chosen.
  function openNew(id) {
    if (!canWrite) return;
    loadResults().then(function () {
      if (!state.results.length) {
        notice("A report needs the results of a finished run, and there are none yet. Run a pipeline or a health check first.", "error");
        return;
      }
      var wanted = state.results.filter(function (r) {
        return r.result_id === id || r.sources.some(function (s) { return s.source_id === id; });
      })[0];
      if (id && !wanted) notice("That result is not here any more. Choose another one.", "error");
      $("[data-new-q]").value = "";
      chooseResult((wanted || state.results[0]).result_id);
      drawChoices();
      window.Ovid2Dialog.open("new-report");
      var box = $("[data-new-results]"), on = $("input:checked", box);
      if (on) { on.focus({ preventScroll: true }); box.scrollTop = on.parentNode.offsetTop - box.offsetTop; }
    }).catch(failed);
  }

  function submitNew(ev) {
    ev.preventDefault();
    var f = ev.target, title = f.title.value.trim(), result = state.chosen;
    var picked = $("[data-new-templates] input:checked");
    var template = picked && picked.value !== "" ? result.templates[Number(picked.value)] : null;
    var body = {
      source_id: template ? template.source_id : result.sources[0].source_id,
      folder: f.folder.value.trim(),
      tags: f.tags.value.split(",").map(function (t) { return t.trim(); }).filter(Boolean),
    };
    if (template) body.template_id = template.template_id;
    else body.layout = { v: 1, title: title || "Untitled report", sections: [] };
    if (title) body.title = title;
    api("POST", "/reports", body).then(function (r) {
      window.location.assign("/reports/" + encodeURIComponent(r.report_id));
    }).catch(function (e) {
      var out = $("[data-new-errors]");
      out.replaceChildren.apply(out, (e.errors.length ? e.errors : [e.message]).map(function (m) { return el("li", {}, m); }));
      out.hidden = false;
    });
  }

  function ingest(instanceId) {
    notice("Adding the results of the run…");
    return api("POST", "/report-sources/ingest", { instance_id: instanceId }).then(function (d) {
      var added = d.sources || [];
      if (!added.length) {
        notice("That run left no results: no health report, no analysis and no log.", "error");
        return null;
      }
      notice("Added the results of the run.", "ok");
      return added;
    }).catch(function (e) { notice("The results were not added: " + e.message, "error"); return null; });
  }

  function openTrend() {
    api("GET", "/report-results?kind=health&limit=500").then(function (d) {
      var box = $("[data-trend-choices]"), found = d.results || [];
      if (found.length < 2) {
        notice("A trend needs the results of two or more health checks. There " + (found.length ? "is one." : "are none yet."), "error");
        return;
      }
      box.replaceChildren.apply(box, found.map(function (s) {
        var label = el("label");
        var health = s.sources.filter(function (x) { return x.kind === "health"; })[0];
        label.append(el("input", { type: "checkbox", value: health.source_id, "data-assistant-control": "off" }),
          listText([s.name, when(s.generated_at)]));
        return label;
      }));
      $("[data-trend-error]").hidden = true;
      window.Ovid2Dialog.open("new-trend");
    }).catch(failed);
  }

  function submitTrend(ev) {
    ev.preventDefault();
    var ids = $$("[data-trend-choices] input:checked").map(function (c) { return c.value; });
    var error = $("[data-trend-error]");
    error.textContent = "Choose two or more.";
    error.hidden = ids.length > 1;
    if (ids.length < 2) return;
    api("POST", "/report-sources/trend", { source_ids: ids }).then(function (s) {
      document.getElementById("new-trend").close();
      notice("Added " + s.title + ".", "ok");
      refreshResults();
    }).catch(function (e) { error.textContent = e.message; error.hidden = false; });
  }

  /* ---------------- wiring ---------------- */

  root.addEventListener("click", function (ev) {
    var t = ev.target.closest("[data-tab-btn], [data-new-report], [data-trend]");
    if (!t) return;
    if (t.hasAttribute("data-tab-btn")) showTab(t.getAttribute("data-tab-btn"));
    else if (t.hasAttribute("data-trend")) openTrend();
    else openNew();
  });
  $("[data-q]").addEventListener("input", drawReports);
  $("[data-tag]").addEventListener("change", drawReports);
  $("[data-sort]").addEventListener("change", drawReports);
  $("[data-scope]").addEventListener("change", loadReports);
  $("[data-folder]").addEventListener("change", loadReports);
  $("[data-src-q]").addEventListener("input", drawResults);
  $("[data-src-kind]").addEventListener("change", drawResults);
  if (canWrite) {
    $("[data-new-results]").addEventListener("change", function (e) { chooseResult(e.target.value); });
    $("[data-new-q]").addEventListener("input", drawChoices);
    // Enter in the search box must not create the report.
    $("[data-new-q]").addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });
    $("[data-new-form]").addEventListener("submit", submitNew);
    $("[data-trend-form]").addEventListener("submit", submitTrend);
    var older = $("[data-ingest-form]");
    if (older) older.addEventListener("submit", function () { ingest(older.instance_id.value).then(refreshResults); });
  }

  if (new URLSearchParams(window.location.search).get("tab") === "sources") showTab("sources");
  loadReports();

  var pending = root.getAttribute("data-ingest");
  var preSource = root.getAttribute("data-source");
  if (/^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$/.test(pending)) {
    ingest(pending).then(function (added) {
      if (!added) return;
      window.history.replaceState(null, "", "/reports");
      if (canWrite) openNew(pending); else showTab("sources");
    });
  } else if (preSource) {
    openNew(preSource);
  }
})();
