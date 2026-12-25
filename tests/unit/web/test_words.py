"""The words and dates every page uses (``ovid2.web.words``, rule U4)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import jsonschema
import pytest
import yaml

from ovid2.web import words

pytestmark = pytest.mark.unit

_NEW_YORK = ZoneInfo("America/New_York")
#: Wednesday 23 December 2026, 10:00 AM in New York.
_NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("raw", "key", "label"),
    [
        # One state, one word, whichever table or event it comes from.
        ("queued", "queued", "Queued"),
        ("NEW", "queued", "Queued"),
        ("running", "running", "Running"),
        ("PROCESSING", "running", "Running"),
        ("done", "done", "Succeeded"),
        ("PROCESSED", "done", "Succeeded"),
        ("succeeded", "done", "Succeeded"),
        ("failed", "failed", "Failed"),
        ("ERROR", "failed", "Failed"),
        (" Cancelled ", "cancelled", "Cancelled"),
        ("draft", "draft", "Draft"),
        # The steps of a workflow run.
        ("waiting", "pending", "Waiting"),
        ("snapshotting", "running", "Making a backup"),
        ("skipped", "cancelled", "Skipped"),
        # Nothing is hidden: an unknown state is shown as it is.
        ("on_hold", "on_hold", "On hold"),
        ("", "pending", "Unknown"),
        (None, "pending", "Unknown"),
    ],
)
def test_run_status_says_one_word_per_state(raw: object, key: str, label: str) -> None:
    assert words.run_status(raw) == (key, label)


@pytest.mark.parametrize(
    ("moment", "text"),
    [
        (datetime(2026, 12, 23, 7, 4, tzinfo=UTC), "Today 2:04 AM"),
        (datetime(2026, 12, 23, 17, 0, tzinfo=UTC), "Today 12:00 PM"),
        # Still the 22nd in New York, although it is the 23rd in UTC.
        (datetime(2026, 12, 23, 4, 30, tzinfo=UTC), "Yesterday 11:30 PM"),
        (datetime(2026, 12, 24, 7, 0, tzinfo=UTC), "Tomorrow 2:00 AM"),
        (datetime(2026, 12, 21, 7, 4, tzinfo=UTC), "Mon 2:04 AM"),
        (datetime(2026, 12, 28, 7, 4, tzinfo=UTC), "Mon 2:04 AM"),
        # A week away the weekday would be ambiguous.
        (datetime(2026, 12, 16, 7, 4, tzinfo=UTC), "Dec 16, 2:04 AM"),
        (datetime(2026, 12, 30, 7, 4, tzinfo=UTC), "Dec 30, 2:04 AM"),
        # The year only when it is another one. Summer time is respected.
        (datetime(2026, 7, 4, 12, 0, tzinfo=UTC), "Jul 4, 8:00 AM"),
        (datetime(2025, 12, 3, 7, 4, tzinfo=UTC), "Dec 3, 2025, 2:04 AM"),
    ],
)
def test_when_text(moment: datetime, text: str) -> None:
    assert words.when_text(moment, _NEW_YORK, now=_NOW) == text


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (None, ""),
        (-1, ""),
        (0, "under 1 s"),
        (0.4, "under 1 s"),
        (1, "1 s"),
        (59.9, "59 s"),
        (60, "1 min 0 s"),
        (192, "3 min 12 s"),
        (3599, "59 min 59 s"),
        (3600, "1 h 0 min"),
        (7500, "2 h 5 min"),
        (90_000, "25 h 0 min"),
    ],
)
def test_duration_text(seconds: float | None, text: str) -> None:
    assert words.duration_text(seconds) == text


@pytest.mark.parametrize(
    ("cron", "text"),
    [
        # Cron times are UTC, the page is not: 07:00 UTC is 2 AM in New York.
        ("0 7 * * *", "Daily 2:00 AM"),
        ("30 19 * * *", "Daily 2:30 PM"),
        # Monday 02:00 UTC is still Sunday evening in New York.
        ("0 2 * * 1", "Sundays 9:00 PM"),
        ("0 7 * * 1", "Mondays 2:00 AM"),
        ("0 7 * * MON", "Mondays 2:00 AM"),
        ("0 12 15 * *", "Monthly on day 15, 7:00 AM"),
        ("*/15 * * * *", "Every 15 minutes"),
        ("*/1 * * * *", "Every minute"),
        ("5 * * * *", "Every hour"),
        ("0 */6 * * *", "Every 6 hours"),
        # No plain reading: shown as it was typed, never guessed.
        ("0 7 1 1 *", "Schedule 0 7 1 1 *"),
        ("0 7 * * 1-5", "Schedule 0 7 * * 1-5"),
        ("0 7,19 * * *", "Schedule 0 7,19 * * *"),
        ("0 * * * 1", "Schedule 0 * * * 1"),
        ("0 */6 * * 1", "Schedule 0 */6 * * 1"),
        # The 1st at 02:00 UTC is the last day of the month before here.
        ("0 2 1 * *", "Schedule 0 2 1 * *"),
        ("not a cron", "Schedule not a cron"),
        ("99 99 * * *", "Schedule 99 99 * * *"),
    ],
)
def test_starts_text_reads_a_schedule_in_the_display_zone(cron: str, text: str) -> None:
    assert words.starts_text("cron", cron=cron, zone=_NEW_YORK, now=_NOW) == text


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        (1, "Every minute"),
        (45, "Every 45 minutes"),
        (60, "Every hour"),
        (90, "Every 90 minutes"),
        (720, "Every 12 hours"),
        (1440, "Every day"),
        (2880, "Every 2 days"),
    ],
)
def test_starts_text_reads_an_interval(minutes: int, text: str) -> None:
    assert words.starts_text("interval", interval_minutes=minutes) == text


def test_starts_text_of_the_other_triggers() -> None:
    assert words.starts_text("manual") == "On demand"
    assert words.starts_text("watch") == "When new data arrives"
    # A trigger without its value still says something true.
    assert words.starts_text("cron") == "Cron"
    assert words.starts_text("interval") == "Interval"


def test_in_sentence_keeps_the_names_of_days() -> None:
    assert words.in_sentence("Daily 2:00 AM") == "daily 2:00 AM"
    assert words.in_sentence("When new data arrives") == "when new data arrives"
    assert words.in_sentence("Mondays 2:00 AM") == "Mondays 2:00 AM"
    assert words.in_sentence("LLMs") == "LLMs"
    assert words.in_sentence("") == ""


def test_template_filters_read_stored_values(isolated_xdg: object) -> None:
    """The Jinja filters take what the stores hold: ISO text and models."""
    from ovid2.web import templating

    assert templating.when("2025-07-04T12:00:00Z", "UTC") == "Jul 4, 2025, 12:00 PM"
    assert templating.when(None) == "" and templating.when("soon") == "soon"
    assert templating.lasted("2026-12-01T12:00:00Z", "2026-12-01T12:03:12Z") == "3 min 12 s"
    assert templating.lasted("2026-12-01T12:00:00Z", None) == ""
    assert templating.lasted(None, None) == ""
    # A list row says ``trigger_type``, a pipeline's trigger says ``type``.
    row = SimpleNamespace(trigger_type="interval", cron=None, interval_minutes=720)
    trigger = SimpleNamespace(type="watch", cron=None, interval_minutes=None)
    assert templating.starts(row) == "Every 12 hours"
    assert templating.starts(trigger) == "When new data arrives"


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("disc", "Filesystem"),
        ("azure_blob", "Azure Blob Storage"),
        ("mssql", "SQL Server"),
        ("duckdb", "DuckDB"),
        ("PYSPARK", "PySpark"),
        ("openai_compatible", "OpenAI-compatible"),
        # A type nobody named yet still reads as words.
        ("tape_robot", "Tape robot"),
        ("", ""),
        (None, ""),
    ],
)
def test_type_name(kind: object, text: str) -> None:
    assert words.type_name(kind) == text


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("host_path", "Host path"),
        ("pipeline_operator", "Pipeline operator"),
        ("base_url", "Base URL"),
        ("project_id", "Project ID"),
        ("timeout_s", "Timeout (seconds)"),
        ("max_audio_seconds", "Maximum audio (seconds)"),
        ("idle_ttl_minutes", "Idle lifetime (minutes)"),
        ("work_dir", "Work folder"),
        ("admin", "Admin"),
        ("spark.driver.memoryOverhead", "Driver memory overhead"),
        ("bucket_default", "Default bucket"),
        # A constant of a package's settings file.
        ("CDM_VERSION", "CDM version"),
        ("DATAMART_EHR", "Datamart EHR"),
        ("connection", "Storage account"),
        ("rw", "Read and write"),
        ("false", "No"),
        # A single letter is a name, not a unit.
        ("s", "S"),
        # Text that already is words comes back as it was.
        ("Old format", "Old format"),
        ("", ""),
        (None, ""),
    ],
)
def test_label(name: object, text: str) -> None:
    assert words.label(name) == text


@pytest.mark.parametrize(
    ("value", "listed", "text"),
    [
        ("32g", False, "32g"),
        (True, False, "Yes"),
        (8, False, "8"),
        (["a", "b"], False, "a, b"),
        (None, False, ""),
        # Only a value from a list is one of Ovid2's own words.
        ("rw", True, "Read and write"),
        ("rw", False, "rw"),
        ("false", True, "No"),
    ],
)
def test_value_text(value: object, listed: bool, text: str) -> None:
    assert words.value_text(value, listed=listed) == text


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (300.0, "300"),
        (1234567, "1,234,567"),
        (12.3456, "12.35"),
        (2.5, "2.5"),
        (0.0004, "0.0004"),
        (0, "0"),
        (None, ""),
    ],
)
def test_number_text(value: float | None, text: str) -> None:
    assert words.number_text(value) == text


def test_profile_labels_name_every_setting_and_choice() -> None:
    from ovid2.profiles.schema import load_schema

    labels = words.profile_labels(load_schema())
    # In a profile "admin" is a group of settings; elsewhere it is a role.
    assert labels["admin"] == "Ovid2's own records"
    assert labels["connections"] == "Storage accounts"
    assert labels["idle_ttl_minutes"] == "Idle lifetime (minutes)"
    assert labels["inprocess"] == "In the worker"  # one value of a closed list
    assert not [text for text in labels.values() if "_" in text]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("image", "Docker image"),
        ("systemd", "Scheduler service"),
        ("import:yaml", "Python package yaml"),
        ("dir:cache", "Folder for cache"),
        ("secret:db.json", "Secret db"),
        ("disk_space", "Disk space"),
    ],
)
def test_check_name(name: str, text: str) -> None:
    assert words.check_name(name) == text


def test_in_sentence_keeps_the_names_of_months() -> None:
    assert words.in_sentence("Dec 3, 2:04 AM") == "Dec 3, 2:04 AM"
    assert words.in_sentence("Mon 2:04 AM") == "Mon 2:04 AM"
    assert words.in_sentence("Yesterday 2:04 AM") == "yesterday 2:04 AM"


def test_plural() -> None:
    from ovid2.web import templating

    assert templating.plural(0, "table") == "No tables"
    assert templating.plural(1, "table") == "1 table"
    assert templating.plural(3, "table") == "3 tables"
    assert templating.plural(2, "person", "people") == "2 people"


@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("clinic-raw_2.x", ""),
        ("", "Give the location a name."),
        (
            "clinic raw",
            "Invalid location name 'clinic raw'. Use only letters, digits, dots, _ and -.",
        ),
        ("../etc", "Invalid location name '../etc'. Use only letters, digits, dots, _ and -."),
        (".hidden", "The name '.hidden' is reserved. Choose another one."),
        ("mine.example", "The name 'mine.example' is reserved. Choose another one."),
    ],
)
def test_a_name_that_cannot_be_used_says_why(name: str, says: str) -> None:
    assert words.name_problem(name, "location", sample_suffix=".example") == says


def test_an_example_name_is_free_where_nothing_ships_examples() -> None:
    assert words.name_problem("mine.example", "engine") == ""


def test_an_empty_setting_is_named_in_words_and_as_it_is_stored() -> None:
    assert words.missing_text("host_path") == "Fill in Host path ('host_path')."


def test_a_yaml_mistake_names_its_line() -> None:
    with pytest.raises(yaml.YAMLError) as broken:
        yaml.safe_load("a: 1\nb: [1, 2\nc: 3\n")
    said = words.yaml_problem(broken.value)
    assert said.startswith("This is not valid YAML in line 3: ")
    # An error without a place is still a sentence.
    assert words.yaml_problem(ValueError("too large")) == "This is not valid YAML: too large."


def test_a_schema_mistake_names_its_place() -> None:
    schema = {"type": "object", "properties": {"steps": {"items": {"type": "string"}}}}
    with pytest.raises(jsonschema.ValidationError) as inside:
        jsonschema.validate({"steps": ["a", 3]}, schema)
    assert words.schema_problem(inside.value) == "In steps.1: 3 is not of type 'string'."
    with pytest.raises(jsonschema.ValidationError) as whole:
        jsonschema.validate([], schema)
    assert words.schema_problem(whole.value) == "[] is not of type 'object'."
