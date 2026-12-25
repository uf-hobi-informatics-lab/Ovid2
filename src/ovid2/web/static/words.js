/* The words and dates every page uses — the browser copy of web/words.py.
 *
 * window.Ovid2Words
 *   .runStatus(raw)   {key, label}: the status-<key> CSS class and the word
 *                     ("PROCESSED" and "done" are both "Succeeded").
 *   .paintStatus(el, raw)  Put a status on a badge: class, word, data-status.
 *   .typeName(kind)   "Azure Blob Storage" for the type of a storage account,
 *                     an engine or a model.
 *   .label(name)      "Host path" for a stored setting or choice, host_path.
 *   .when(value)      "Today 2:04 AM" for an ISO string or epoch ms.
 *   .inSentence(text) "today 2:04 AM", for the middle of a sentence.
 *   .duration(seconds)  "3 min 12 s".
 *   .plural(count, one, many)  "1 report", "3 reports", "No reports".
 *   .place(account, path, name)  "/clinic-files/raw", or the location's own name.
 *   .waiting(id)      What to say when a second person has to agree first.
 *
 * Scripts that draw a run, a date or a length of time use these instead of
 * their own wording (UI rule U4). tests/contract/test_ui_words.py keeps the
 * tables the same as web/words.py. The display time zone is the operator's,
 * from <html data-display-tz>.
 */
(function () {
  "use strict";

  var RUN_STATUSES = {
    draft: ["draft", "Draft"],
    queued: ["queued", "Queued"],
    new: ["queued", "Queued"],
    running: ["running", "Running"],
    processing: ["running", "Running"],
    finishing: ["running", "Finishing"],
    stopping: ["stopping", "Stopping"],
    rolling_back: ["stopping", "Rolling back"],
    done: ["done", "Succeeded"],
    processed: ["done", "Succeeded"],
    succeeded: ["done", "Succeeded"],
    failed: ["failed", "Failed"],
    error: ["failed", "Failed"],
    rolled_back: ["failed", "Rolled back"],
    rollback_failed: ["failed", "Rollback failed"],
    cancelled: ["cancelled", "Cancelled"],
    waiting: ["pending", "Waiting"],
    starting: ["queued", "Starting"],
    snapshotting: ["running", "Making a backup"],
    probing: ["running", "Checking the result"],
    cleaning: ["running", "Removing the backup"],
    skipped: ["cancelled", "Skipped"],
  };

  var TYPE_NAMES = {
    disc: "Filesystem",
    s3: "Amazon S3",
    gcs: "Google Cloud Storage",
    azure_blob: "Azure Blob Storage",
    snowflake: "Snowflake",
    databricks: "Databricks",
    postgres: "PostgreSQL",
    mssql: "SQL Server",
    access: "Microsoft Access",
    pyspark: "PySpark",
    databricks_spark: "Databricks",
    snowpark: "Snowpark",
    duckdb: "DuckDB",
    openai_compatible: "OpenAI-compatible",
    jev: "JEV",
  };

  // Settings whose stored name does not read well word by word.
  var LABELS = {
    agg: "Aggregate",
    aggs: "Aggregates",
    app_name: "Application name",
    bucket_default: "Default bucket",
    char: "Character",
    connection: "Storage account",
    container_default: "Default container",
    expr: "Expression",
    externalbrowser: "In the browser",
    false: "No",
    hold_out: "Set them aside",
    keep_least: "Keep the lowest one",
    no_merge: "Replace",
    oauth: "OAuth",
    part1: "Part 1",
    part2: "Part 2",
    part3: "Part 3",
    part4: "Part 4",
    ro: "Read only",
    rw: "Read and write",
    snowflake_jwt: "Key pair",
    sslmode: "SSL mode",
    temp_directory: "Temporary folder",
    true: "Yes",
    username_password_mfa: "Password and MFA",
  };
  var PLAIN_WORDS = {
    dir: "folder",
    max: "maximum",
    fk: "foreign key",
    min: "minimum",
    pcornet: "PCORnet",
    pct: "%",
    pk: "primary key",
    timezone: "time zone",
    ttl: "lifetime",
  };
  var UNITS = {
    s: "seconds",
    seconds: "seconds",
    ms: "milliseconds",
    minutes: "minutes",
    days: "days",
    mb: "MB",
    gb: "GB",
  };
  // Parts of a name that are written in capitals.
  var CAPITALS = [
    "api", "aws", "ca", "cdm", "csv", "db", "ddl", "dns", "ehr", "etl", "gcp", "gcs", "html", "http", "https", "id", "ip",
    "json", "jvm", "llm", "mcp", "omop", "pem", "sas", "smtp", "sql", "ssl", "tls", "tz", "ui", "uri", "url", "yaml",
  ];

  function has(table, key) { return Object.prototype.hasOwnProperty.call(table, key); }
  function capital(text) { return text.charAt(0).toUpperCase() + text.slice(1); }

  function word(part) {
    var low = part.toLowerCase();
    if (CAPITALS.indexOf(low) !== -1) return low.toUpperCase();
    if (has(PLAIN_WORDS, low)) return PLAIN_WORDS[low];
    return /[A-Z]/.test(part.slice(1)) ? part : low;  // PCORnet keeps its capitals
  }

  function label(name) {
    var raw = String(name === null || name === undefined ? "" : name).trim();
    if (!raw || raw.indexOf(" ") !== -1) return raw;
    if (has(LABELS, raw)) return LABELS[raw];
    if (raw.indexOf("_") !== -1 && raw === raw.toUpperCase()) raw = raw.toLowerCase();  // a constant of a settings file
    var bits = raw.replace(/^spark\./, "").replace(/([a-z0-9])([A-Z])/g, "$1 $2").split(/[\s._-]+/).filter(Boolean);
    if (!bits.length) return raw;
    var last = bits[bits.length - 1].toLowerCase();
    var unit = bits.length > 1 && has(UNITS, last) ? " (" + UNITS[last] + ")" : "";
    return capital((unit ? bits.slice(0, -1) : bits).map(word).join(" ")) + unit;
  }

  function typeName(kind) {
    var s = String(kind || "").trim().toLowerCase();
    return has(TYPE_NAMES, s) ? TYPE_NAMES[s] : label(kind);
  }

  function runStatus(raw) {
    var s = String(raw || "").trim().toLowerCase();
    if (has(RUN_STATUSES, s)) return { key: RUN_STATUSES[s][0], label: RUN_STATUSES[s][1] };
    return { key: s || "pending", label: capital(s.replace(/_/g, " ")) || "Unknown" };
  }

  function paintStatus(el, raw) {
    if (!el) return;
    var s = runStatus(raw);
    Array.prototype.slice.call(el.classList).forEach(function (c) {
      if (c.indexOf("status-") === 0) el.classList.remove(c);
    });
    el.classList.add("status-" + s.key);
    el.setAttribute("data-status", String(raw || "").trim().toLowerCase());
    el.textContent = s.label;
  }

  function zone() {
    return document.documentElement.getAttribute("data-display-tz") || "UTC";
  }

  // The calendar parts of a moment in the display zone.
  function parts(date) {
    var tz = zone();
    var opts = {
      timeZone: tz, year: "numeric", month: "short", day: "numeric", weekday: "short",
      hour: "numeric", minute: "2-digit", hour12: true,
    };
    var fmt;
    try {
      fmt = new Intl.DateTimeFormat("en-US", opts);
    } catch (e) {
      opts.timeZone = "UTC";
      fmt = new Intl.DateTimeFormat("en-US", opts);
    }
    var out = {};
    fmt.formatToParts(date).forEach(function (p) { out[p.type] = p.value; });
    out.date = Date.parse(out.month + " " + out.day + ", " + out.year + " 00:00:00 UTC");
    out.clock = out.hour + ":" + out.minute + " " + String(out.dayPeriod || "").toUpperCase();
    return out;
  }

  function toDate(value) {
    if (value === null || value === undefined || value === "") return null;
    if (typeof value === "number") return new Date(value);
    var text = String(value).trim();
    // Stored timestamps are UTC; one without an offset is UTC too.
    if (!/[zZ]$|[+-]\d\d:?\d\d$/.test(text)) text += "Z";
    var date = new Date(text);
    return isNaN(date.getTime()) ? null : date;
  }

  function when(value, now) {
    var date = toDate(value);
    if (!date) return value ? String(value) : "";
    var at = parts(date);
    var today = parts(now === undefined ? new Date() : toDate(now));
    var days = Math.round((at.date - today.date) / 86400000);
    if (days === 0) return "Today " + at.clock;
    if (days === -1) return "Yesterday " + at.clock;
    if (days === 1) return "Tomorrow " + at.clock;
    if (days > -7 && days < 7) return at.weekday + " " + at.clock;
    if (at.year === today.year) return at.month + " " + at.day + ", " + at.clock;
    return at.month + " " + at.day + ", " + at.year + ", " + at.clock;
  }

  // Names of days and months, and words like "LLMs", keep their capital.
  var CALENDAR = /^((Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)days|Mon|Tue|Wed|Thu|Fri|Sat|Sun|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)( |$)/;
  function inSentence(text) {
    var t = String(text || "");
    if (!t || CALENDAR.test(t) || /^.[A-Z]/.test(t)) return t;
    return t.charAt(0).toLowerCase() + t.slice(1);
  }

  function plural(count, one, many) {
    return (count || "No") + " " + (count === 1 ? one : many || one + "s");
  }

  // How every page names a location (addresses_svc.shown_name): its own
  // name, or its Data Space path when it has none or only a generated one.
  function place(account, path, name) {
    if (name && !(account && name.indexOf(account + "__") === 0)) return name;
    return account ? "/" + [account, path].filter(Boolean).join("/") : name || "";
  }

  function waiting(approval) {
    return "Waiting for approval. An administrator has to approve request " + approval + " first. Then do this again.";
  }

  function duration(seconds) {
    var n = Number(seconds);
    if (seconds === null || seconds === undefined || isNaN(n) || n < 0) return "";
    if (n < 1) return "under 1 s";
    var total = Math.floor(n);
    if (total < 60) return total + " s";
    if (total < 3600) return Math.floor(total / 60) + " min " + (total % 60) + " s";
    return Math.floor(total / 3600) + " h " + Math.floor((total % 3600) / 60) + " min";
  }

  window.Ovid2Words = {
    runStatus: runStatus,
    paintStatus: paintStatus,
    typeName: typeName,
    when: when,
    label: label,
    inSentence: inSentence,
    duration: duration,
    plural: plural,
    place: place,
    waiting: waiting,
    RUN_STATUSES: RUN_STATUSES,
    TYPE_NAMES: TYPE_NAMES,
  };
})();
