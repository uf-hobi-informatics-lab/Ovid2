"""The words and dates every page uses (UI rule U4).

One place decides how the panel *says* things, so two pages never use two
words for one state:

- :func:`run_status` — a run is *Draft, Queued, Running, Succeeded, Failed*
  or *Cancelled*, whatever ``web_jobs``, the scheduler's ``data_batch``
  table or an event calls it;
- :func:`starts_text` — what starts a pipeline: *Daily 2:00 AM*, *Every 12
  hours*, *When new data arrives*;
- :func:`when_text` — a moment: *Today 2:04 AM*, *Mon 2:04 AM*, *Dec 3,
  2:04 AM*;
- :func:`duration_text` — a length of time: *3 min 12 s*;
- :func:`type_name` — what a storage account, an engine or a model *is*:
  ``disc`` is a *Filesystem*;
- :func:`label` — a setting or a choice: ``host_path`` is *Host path*.

Only the wording lives here. Stored values, API answers and the
``status-*`` CSS classes the themes decorate keep their own names.

``static/words.js`` is the browser copy (``tests/contract/test_ui_words.py``
keeps the two the same).
"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime, tzinfo
from typing import Any, NamedTuple


class RunStatus(NamedTuple):
    """How one run status is shown.

    Attributes:
        key: The ``status-<key>`` CSS class suffix the themes decorate.
        label: The word the operator reads.
    """

    key: str
    label: str


#: Raw status (lower case) → CSS key and label. Raw values come from
#: ``web_jobs.status``, ``data_batch.status`` and ``web_workflow_runs.status``.
RUN_STATUSES: dict[str, RunStatus] = {
    "draft": RunStatus("draft", "Draft"),
    "queued": RunStatus("queued", "Queued"),
    "new": RunStatus("queued", "Queued"),
    "running": RunStatus("running", "Running"),
    "processing": RunStatus("running", "Running"),
    "finishing": RunStatus("running", "Finishing"),
    "stopping": RunStatus("stopping", "Stopping"),
    "rolling_back": RunStatus("stopping", "Rolling back"),
    "done": RunStatus("done", "Succeeded"),
    "processed": RunStatus("done", "Succeeded"),
    "succeeded": RunStatus("done", "Succeeded"),
    "failed": RunStatus("failed", "Failed"),
    "error": RunStatus("failed", "Failed"),
    "rolled_back": RunStatus("failed", "Rolled back"),
    "rollback_failed": RunStatus("failed", "Rollback failed"),
    "cancelled": RunStatus("cancelled", "Cancelled"),
    # The steps of a workflow run (services/workflow_runner_svc.py).
    "waiting": RunStatus("pending", "Waiting"),
    "starting": RunStatus("queued", "Starting"),
    "snapshotting": RunStatus("running", "Making a backup"),
    "probing": RunStatus("running", "Checking the result"),
    "cleaning": RunStatus("running", "Removing the backup"),
    "skipped": RunStatus("cancelled", "Skipped"),
}

#: What the panel calls each type of storage account, engine and model.
#: Every registered type has a name (``tests/contract/test_ui_words.py``).
TYPE_NAMES: dict[str, str] = {
    # Storage accounts (connections/registry.py).
    "disc": "Filesystem",
    "s3": "Amazon S3",
    "gcs": "Google Cloud Storage",
    "azure_blob": "Azure Blob Storage",
    "snowflake": "Snowflake",
    "databricks": "Databricks",
    "postgres": "PostgreSQL",
    "mssql": "SQL Server",
    "access": "Microsoft Access",
    # Engines (config/engines.py).
    "pyspark": "PySpark",
    "databricks_spark": "Databricks",
    "snowpark": "Snowpark",
    "duckdb": "DuckDB",
    # Model providers (config/llms.py).
    "openai_compatible": "OpenAI-compatible",
    "jev": "JEV",
}

#: Settings whose stored name does not read well word by word.
_LABELS: dict[str, str] = {
    "agg": "Aggregate",
    "aggs": "Aggregates",
    "app_name": "Application name",
    "bucket_default": "Default bucket",
    "char": "Character",
    "connection": "Storage account",
    "container_default": "Default container",
    "expr": "Expression",
    "externalbrowser": "In the browser",
    "false": "No",
    "hold_out": "Set them aside",
    "keep_least": "Keep the lowest one",
    "no_merge": "Replace",
    "oauth": "OAuth",
    "part1": "Part 1",
    "part2": "Part 2",
    "part3": "Part 3",
    "part4": "Part 4",
    "ro": "Read only",
    "rw": "Read and write",
    "snowflake_jwt": "Key pair",
    "sslmode": "SSL mode",
    "temp_directory": "Temporary folder",
    "true": "Yes",
    "username_password_mfa": "Password and MFA",
}

#: The same for the parts and choices of a settings profile. They mean this
#: only there: elsewhere ``admin`` is a role.
_PROFILE_LABELS: dict[str, str] = {
    "addresses": "Locations",
    "admin": "Ovid2's own records",
    "args": "Details",
    "auth": "Sign-in",
    "bind": "Listens on",
    "connections": "Storage accounts",
    "dashboard_poll_ms": "Refresh the Dashboard every (milliseconds)",
    "display_timezone": "Time zone",
    "enforce": "Refuse",
    "fs_picker": "Folder picker",
    "inprocess": "In the worker",
    "install": "Installation",
    "llms": "LLMs",
    "notifications": "E-mail",
    "ods": "Data Space",
    "poll_interval_seconds": "Look for work every (seconds)",
    "ref": "Docker image",
    "route_dispatch_enabled": "Start pipelines automatically",
    "run_events_poll_ms": "Refresh a run every (milliseconds)",
    "run_selftest": "Run the self-test",
    "secret_ref": "Secret",
    "secrets_scope_mode": "Reading a secret outside a run's scope",
    "smtp_from": "From",
    "smtp_secret_ref": "SMTP secret",
    "smtp_to": "To",
    "system1": "System 1",
    "ui": "Display",
    "warn": "Only log it",
    "web": "Web panel",
    "web_jobs_days": "Run history (days)",
}

#: Parts of a setting's name that read better as another word.
_PLAIN_WORDS: dict[str, str] = {
    "dir": "folder",
    "max": "maximum",
    "fk": "foreign key",
    "min": "minimum",
    "pcornet": "PCORnet",
    "pct": "%",
    "pk": "primary key",
    "timezone": "time zone",
    "ttl": "lifetime",
}

#: A unit at the end of a name goes in brackets: ``timeout_s`` is *Timeout (seconds)*.
_UNITS: dict[str, str] = {
    "s": "seconds",
    "seconds": "seconds",
    "ms": "milliseconds",
    "minutes": "minutes",
    "days": "days",
    "mb": "MB",
    "gb": "GB",
}

#: Parts of a setting's name that are written in capitals.
_CAPITALS: frozenset[str] = frozenset(
    {
        *("api", "ca", "cdm", "csv", "db", "ddl", "dns", "ehr", "etl", "html", "http", "https"),
        *(
            "id",
            "ip",
            "json",
            "jvm",
            "llm",
            "mcp",
            "omop",
            "pem",
            "sas",
            "smtp",
            "sql",
            "ssl",
            "tls",
            "tz",
        ),
        *("ui", "uri", "url", "yaml", "aws", "gcp", "gcs"),
    }
)

_WEEKDAYS: tuple[str, ...] = (
    "Mondays",
    "Tuesdays",
    "Wednesdays",
    "Thursdays",
    "Fridays",
    "Saturdays",
    "Sundays",
)


def run_status(status: object) -> RunStatus:
    """Return how a run status is shown.

    Args:
        status: The raw status (any case), e.g. ``PROCESSED`` or ``done``.

    Returns:
        The CSS key and the label. An unknown value is shown as it is,
        with underscores as spaces, so nothing is ever hidden.
    """
    raw = str(status or "").strip().lower()
    if raw in RUN_STATUSES:
        return RUN_STATUSES[raw]
    return RunStatus(raw or "pending", raw.replace("_", " ").capitalize() or "Unknown")


def type_name(kind: object) -> str:
    """Return what the panel calls a type of storage, engine or model.

    Args:
        kind: The registered type, e.g. ``azure_blob``.

    Returns:
        Its name (*Azure Blob Storage*); a type without one is shown like
        any other word of the configuration (:func:`label`).
    """
    raw = str(kind or "").strip()
    return TYPE_NAMES.get(raw.lower()) or label(raw)


def label(name: object) -> str:
    """Return a setting, a role or a choice as words.

    Args:
        name: The stored name: ``host_path``, ``CDM_VERSION``,
            ``spark.driver.memoryOverhead``.

    Returns:
        ``Host path``, ``CDM version``, ``Driver memory overhead``.
        Text that already is words comes back as it was.
    """
    raw = str(name or "").strip()
    if not raw or " " in raw:
        return raw
    if raw in _LABELS:
        return _LABELS[raw]
    if "_" in raw and raw.isupper():  # a constant of a settings file
        raw = raw.lower()
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", raw.removeprefix("spark."))
    parts = [p for p in re.split(r"[\s._-]+", text) if p]
    if not parts:
        return raw
    unit = _UNITS.get(parts[-1].lower()) if len(parts) > 1 else None
    words = [_word(p) for p in (parts[:-1] if unit else parts)]
    return words[0][0].upper() + " ".join([*words, f"({unit})"] if unit else words)[1:]


def value_text(value: object, *, listed: bool = False) -> str:
    """Return a stored value as an item's page shows it.

    Args:
        value: The value, e.g. ``"32g"``, ``True`` or ``"rw"``.
        listed: The field offers a list to choose from, so the value is one
            of Ovid2's own words (:func:`label`), not something typed.

    Returns:
        ``32g``, ``Yes``, ``Read and write``; ``""`` when nothing is set.
    """
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return label(value) if listed else str("" if value is None else value)


def profile_labels(schema: dict[str, Any]) -> dict[str, str]:
    """Return every setting and choice of a settings profile, as words.

    Args:
        schema: The profile's JSON schema; its form is drawn from it.

    Returns:
        Stored name → text, for each property and each listed value.
    """
    names: dict[str, str] = {}
    todo: list[Any] = [schema]
    while todo:
        node = todo.pop()
        if isinstance(node, list):
            todo.extend(node)
        elif isinstance(node, dict):
            for name in (*(node.get("properties") or {}), *(node.get("enum") or ())):
                if isinstance(name, str):
                    names[name] = _PROFILE_LABELS.get(name) or label(name)
            todo.extend(node.values())
    return names


#: What the health checks of ``ovid2 doctor`` look at.
_CHECKS: dict[str, str] = {
    "cdm": "PCORnet table list",
    "configs": "Locations",
    "docker": "Docker",
    "image": "Docker image",
    "python": "Python",
    "secrets": "Secrets",
    "systemd": "Scheduler service",
}
_CHECK_GROUPS: dict[str, str] = {
    "dir": "Folder for {}",
    "import": "Python package {}",
    "secret": "Secret {}",
}


def check_name(name: str) -> str:
    """Return what a health check looks at.

    ``import:yaml`` → *Python package yaml*, ``dir:cache`` → *Folder for
    cache*, ``image`` → *Docker image*.
    """
    group, _, rest = name.partition(":")
    if rest and group in _CHECK_GROUPS:
        return _CHECK_GROUPS[group].format(rest.removesuffix(".json"))
    return _CHECKS.get(name) or label(name)


def name_problem(name: str, what: str, *, sample_suffix: str = "") -> str:
    """Return why ``name`` cannot be the name of a ``what``.

    The rule every form checks while typing (``form.name_rule``).

    Args:
        name: The name as it was sent.
        what: What gets the name, in words: ``storage account``.
        sample_suffix: The ending kept for the examples Ovid2 ships.

    Returns:
        A sentence, or ``""`` when the name is fine.
    """
    if not name:
        return f"Give the {what} a name."
    if not all(c.isalnum() or c in "-_." for c in name):
        return f"Invalid {what} name '{name}'. Use only letters, digits, dots, _ and -."
    if name.startswith(".") or (sample_suffix and name.endswith(sample_suffix)):
        return f"The name '{name}' is reserved. Choose another one."
    return ""


def missing_text(field: str) -> str:
    """Return what to say when a setting that is needed is empty."""
    return f"Fill in {label(field)} ('{field}')."


def yaml_problem(error: Exception) -> str:
    """Return what is wrong with a YAML text, and in which line."""
    mark = getattr(error, "problem_mark", None)
    where = f" in line {mark.line + 1}" if mark is not None else ""
    return f"This is not valid YAML{where}: {getattr(error, 'problem', None) or error}."


def schema_problem(error: Any) -> str:
    """Return what a schema (``jsonschema.ValidationError``) refuses, and where."""
    place = ".".join(str(part) for part in error.absolute_path)
    return f"In {place}: {error.message}." if place else f"{error.message}."


def waiting_text(approval_id: str) -> str:
    """Return what to say when a second person has to agree first.

    Args:
        approval_id: Their request, as an administrator finds it in the API.
    """
    return (
        f"Waiting for approval. An administrator has to approve request {approval_id} first. "
        "Then do this again."
    )


def _word(part: str) -> str:
    """Return one part of a stored name as it is written in a sentence."""
    if part.lower() in _CAPITALS:
        return part.upper()
    if part.lower() in _PLAIN_WORDS:
        return _PLAIN_WORDS[part.lower()]
    # A name with its own capitals (PCORnet) keeps them.
    return part if any(c.isupper() for c in part[1:]) else part.lower()


def number_text(value: float | None) -> str:
    """Return a count or a measure as it is read: ``1,800``, ``12.35``."""
    if value is None:
        return ""
    number = float(value)
    if number.is_integer():
        return f"{int(number):,}"
    if abs(number) < 0.01:
        return f"{number:.2g}"
    return f"{number:,.2f}".rstrip("0").rstrip(".")


def clock_text(moment: datetime) -> str:
    """Return the wall-clock time of an already localised moment (``2:04 AM``)."""
    return moment.strftime("%I:%M %p").lstrip("0")


def when_text(moment: datetime, zone: tzinfo, *, now: datetime | None = None) -> str:
    """Return a moment in the words the operator would use.

    Args:
        moment: An aware timestamp.
        zone: The display time zone.
        now: The current time (tests only).

    Returns:
        ``Today 2:04 AM``, ``Yesterday 2:04 AM``, ``Tomorrow 2:04 AM``, the
        weekday within six days, else the date; the year only when it is
        not this year.
    """
    local = moment.astimezone(zone)
    today = (now or datetime.now(UTC)).astimezone(zone)
    clock = clock_text(local)
    days = (local.date() - today.date()).days
    if days in (-1, 0, 1):
        return f"{('Yesterday', 'Today', 'Tomorrow')[days + 1]} {clock}"
    if -7 < days < 7:
        return f"{local:%a} {clock}"
    if local.year == today.year:
        return f"{local:%b} {local.day}, {clock}"
    return f"{local:%b} {local.day}, {local.year}, {clock}"


def duration_text(seconds: float | None) -> str:
    """Return a length of time (``41 s``, ``3 min 12 s``, ``2 h 5 min``)."""
    if seconds is None or seconds < 0:
        return ""
    if seconds < 1:
        return "under 1 s"
    total = int(seconds)
    if total < 60:
        return f"{total} s"
    if total < 3600:
        return f"{total // 60} min {total % 60} s"
    return f"{total // 3600} h {total % 3600 // 60} min"


def _every(count: int, unit: str) -> str:
    return f"Every {unit}" if count == 1 else f"Every {count} {unit}s"


def _interval_text(minutes: int) -> str:
    if minutes % 1440 == 0:
        return _every(minutes // 1440, "day")
    if minutes % 60 == 0:
        return _every(minutes // 60, "hour")
    return _every(minutes, "minute")


def _cron_text(cron: str, zone: tzinfo, now: datetime | None) -> str:
    """Return a cron expression in words, in the display time zone.

    The worker reads cron expressions in UTC, so the hour (and the weekday)
    are taken from the next start converted to ``zone`` — the same moment
    every *Next start* on the page shows. An expression without a plain
    reading is shown as it was typed.
    """
    fields = cron.split()
    raw = f"Schedule {cron}"
    if len(fields) != 5 or fields[3] != "*":
        return raw
    minute, hour, day, _month, weekday = fields
    every_day = day == "*" and weekday == "*"
    if every_day and hour == "*" and minute.startswith("*/") and minute[2:].isdigit():
        return _every(int(minute[2:]), "minute")
    if not minute.isdigit() or (hour == "*" and not every_day):
        return raw
    if hour == "*":
        return "Every hour"
    if hour.startswith("*/") and hour[2:].isdigit():
        return _every(int(hour[2:]), "hour") if every_day else raw
    if not hour.isdigit():
        return raw
    try:
        from croniter import croniter

        base = now or datetime.now(UTC)
        fires: datetime = croniter(cron, base).get_next(datetime)
    except (ImportError, ValueError, KeyError):
        return raw
    local = fires.astimezone(zone)
    clock = clock_text(local)
    if every_day:
        return f"Daily {clock}"
    if day == "*" and weekday.isalnum():
        return f"{_WEEKDAYS[local.weekday()]} {clock}"
    if weekday == "*" and day.isdigit() and local.day == int(day):
        return f"Monthly on day {day}, {clock}"
    return raw


def starts_text(
    trigger_type: str,
    *,
    cron: str | None = None,
    interval_minutes: int | None = None,
    zone: tzinfo = UTC,
    now: datetime | None = None,
) -> str:
    """Return what starts a pipeline or a workflow.

    Args:
        trigger_type: ``manual`` / ``cron`` / ``interval`` / ``watch``.
        cron: The cron expression of a ``cron`` trigger.
        interval_minutes: The step of an ``interval`` trigger.
        zone: The display time zone.
        now: The current time (tests only).

    Returns:
        ``On demand``, ``Daily 2:00 AM``, ``Every 12 hours`` or ``When new
        data arrives``.
    """
    if trigger_type == "cron" and cron:
        return _cron_text(cron, zone, now)
    if trigger_type == "interval" and interval_minutes:
        return _interval_text(int(interval_minutes))
    if trigger_type == "watch":
        return "When new data arrives"
    return "On demand" if trigger_type == "manual" else trigger_type.capitalize()


#: Days and months keep their capital anywhere in a sentence.
_CALENDAR_NAMES: frozenset[str] = frozenset(
    (
        *_WEEKDAYS,
        *(day[:3] for day in _WEEKDAYS),
        *calendar.month_abbr[1:],
    )
)


def in_sentence(text: str) -> str:
    """Return a :func:`starts_text` or :func:`when_text` for mid-sentence.

    ``Daily 2:00 AM`` → ``daily 2:00 AM``; ``Mondays 2:00 AM``, ``Dec 3,
    2:04 AM`` and ``LLMs`` keep their capital.
    """
    if not text or text.split(" ", 1)[0] in _CALENDAR_NAMES or text[1:2].isupper():
        return text
    return text[0].lower() + text[1:]
