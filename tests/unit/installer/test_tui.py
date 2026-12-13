"""The full-screen interfaces, driven headless (Textual pilot)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("textual")

from textual.widgets import Input, OptionList, Select, Static, TabbedContent, TextArea

from ovid2.installer import tui
from ovid2.installer.flow import FlowEngine
from ovid2.installer.plain import PlainUI
from ovid2.installer.tui import schema_model as model
from ovid2.installer.tui.app import CSS_VARIABLES, InstallerApp
from ovid2.installer.tui.manual_panel import ManualPanel
from ovid2.installer.tui.profile_editor import ProfileEditorApp
from ovid2.profiles import yamlio
from ovid2.profiles.choices import CHOICE_PATHS, choices_for
from ovid2.profiles.model import Issue
from ovid2.profiles.schema import load_schema, validate_doc

_ROOT = Path(__file__).resolve().parents[3]


# -- pure helpers ----------------------------------------------------------------


def test_schema_model_classifies_and_edits() -> None:
    schema = load_schema()
    root = model.resolve(schema, schema)
    assert model.kind_of(root) == "section"
    settings = model.resolve(root["properties"]["settings"], schema)
    assert model.kind_of(settings) == "section"
    assert model.kind_of({"type": "object"}) == "freeform"
    assert model.kind_of({"type": ["boolean", "null"]}) == "boolean"
    assert model.kind_of({"enum": ["a"]}) == "string"
    assert model.kind_of({"type": "array"}) == "list"

    doc: dict[str, Any] = {}
    model.set_at(doc, ("settings", "defaults", "workers"), 3)
    assert model.get_at(doc, ("settings", "defaults", "workers")) == 3
    model.set_at(doc, ("settings", "defaults", "workers"), None)
    assert model.pruned(doc) == {}
    assert model.pruned({"a": {"b": ""}, "c": False, "d": 0, "e": []}) == {
        "c": False,
        "d": 0,
        "e": [],
    }
    assert model.parse_scalar(" 4 ", "integer") == 4
    assert model.parse_scalar("x", "integer") == "x"
    assert model.parse_scalar("", "string") is None
    assert "Environment variable: OVID2_X." in model.describe(
        {"description": "D.", "x-ovid2-env": "OVID2_X", "x-ovid2-status": "inert"}
    )


def test_choice_paths_match_the_web_editor() -> None:
    """The terminal and the browser offer lists for exactly the same fields."""
    source = (_ROOT / "src/ovid2/web/static/settings_profiles.js").read_text("utf-8")
    block = source[
        source.index("const CHOICE_PATHS") : source.index("];", source.index("const CHOICE_PATHS"))
    ]
    assert tuple(re.findall(r'\["([^"]+)",\s*"([^"]+)"\]', block)) == CHOICE_PATHS
    lists = {"engine_types": ["duckdb"], "packs": []}
    assert choices_for("workspaces.default.engines.duck.type", lists) == ["duckdb"]
    assert choices_for("workspaces.default.engines.duck.args", lists) is None
    assert choices_for("packs.enabled", lists) is None  # an empty list falls back to free text


def test_palette_is_exposed_to_textual() -> None:
    assert CSS_VARIABLES["om-installer"] == "#FAB283"
    assert all(re.fullmatch(r"#[0-9A-F]{6}", value) for value in CSS_VARIABLES.values())


def test_full_screen_needs_a_real_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert tui.available() is False


# -- installer ---------------------------------------------------------------------


def test_installer_asks_the_same_flow_and_runs_the_job() -> None:
    seen: dict[str, Any] = {}

    def job(ui: PlainUI) -> int:
        ui.banner()
        seen.update(ui.run_flow(FlowEngine()))
        ui.heading("Check this machine", 1, 2)
        ui.status("ok", "all fine")
        seen["proceed"] = ui.confirm("Proceed?")
        ui.write("  Open http://127.0.0.1:8100")
        return 0

    async def drive() -> InstallerApp:
        app = InstallerApp(job, motion=False)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.4)
            options = app.query_one("#options", OptionList)
            assert next(option.id for option in options.options) == "trial"
            assert "set Ovid2 up" in str(app.query_one("#question", Static).render())

            await pilot.press("f1")
            await pilot.pause(0.4)
            panel = app.query_one("#help", ManualPanel)
            assert not panel.has_class("hidden") and panel.page_key
            panel.run_command("/quick test")
            panel.run_command("1")
            assert panel.page_key == "01-getting-started/quick-test"
            await pilot.press("f1")

            await pilot.press("enter")  # quick test
            await pilot.pause(0.3)
            answer = app.query_one("#answer", Input)
            assert not answer.has_class("hidden") and answer.value == "trial"
            await pilot.press("escape")  # back to the first question
            await pilot.pause(0.3)
            assert not app.query_one("#options").has_class("hidden")
            await pilot.press("enter")
            await pilot.pause(0.3)
            app.query_one("#answer", Input).value = "pilot"
            await pilot.press("enter")
            await pilot.pause(0.3)
            await pilot.press("down", "enter")  # no true test
            await pilot.pause(0.3)
            await pilot.press("enter")  # proceed
            await pilot.pause(0.4)
            assert app._finished == 0
            await pilot.press("enter")
        return app

    app = asyncio.run(drive())
    assert app.return_value == 0
    assert seen == {"deployment": "trial", "name": "pilot", "run_selftest": False, "proceed": True}
    transcript = "\n".join(app.ui.transcript)
    assert "Open http://127.0.0.1:8100" in transcript and "all fine" in transcript
    assert "Deployment" not in transcript  # question headings stay out of the record


def test_quitting_at_a_question_cancels() -> None:
    def job(ui: PlainUI) -> int:
        ui.run_flow(FlowEngine())
        return 0

    async def drive() -> int | None:
        app = InstallerApp(job, motion=False)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause(0.4)
            await pilot.press("ctrl+q")
            await pilot.pause(0.4)
        return app.return_value

    assert asyncio.run(drive()) == 130


# -- profile editor ------------------------------------------------------------------

_PROFILE = """\
# kept comment
ovid2_profile: 1
name: demo
settings:
  defaults:
    workers: 2
workspaces:
  default:
    engines:
      duck:
        type: duckdb
"""


def _check(text: str) -> tuple[dict[str, Any] | None, list[Issue]]:
    doc, issues = yamlio.parse(text)
    if doc is not None and not issues:
        issues = validate_doc(doc)
    return doc, issues


def test_profile_editor_form_and_yaml_edit_one_document() -> None:
    saved: list[str] = []
    lists = {"engine_types": ["duckdb", "pyspark"], "timezones": ["UTC", "Europe/Paris"]}

    def field(app: ProfileEditorApp, *path: str) -> Any:
        return next(widget for widget, (where, _k, _h) in app._fields.items() if where == path)

    async def drive() -> ProfileEditorApp:
        app = ProfileEditorApp(
            "demo", _PROFILE, load_schema(), lists, check=_check, save=saved.append
        )
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause(0.4)
            assert not app.dirty and not app.issues
            engine_type = field(app, "workspaces", "default", "engines", "duck", "type")
            assert isinstance(engine_type, Select) and engine_type.value == "duckdb"
            assert isinstance(field(app, "settings", "ui", "display_timezone"), Select)

            field(app, "description").value = "edited"
            field(app, "settings", "defaults", "workers").value = "5"
            engine_type.value = "pyspark"
            await pilot.pause(0.7)
            assert app.dirty and app.doc["settings"]["defaults"]["workers"] == 5

            tabs = app.query_one(TabbedContent)
            tabs.active = "yaml"
            await pilot.pause(0.5)
            area = app.query_one("#yaml-text", TextArea)
            assert "# kept comment" in area.text and "description: edited" in area.text
            assert "type: pyspark" in area.text

            area.load_text(area.text + "unknown_key: 1\n")
            await pilot.pause(0.7)
            assert app.issues and app.issues[0].severity == "error"
            area.load_text("name: [unclosed\n")
            await pilot.pause(0.6)
            tabs.active = "form"
            await pilot.pause(0.5)
            assert tabs.active == "yaml"  # the form refuses an unreadable document
            await pilot.press("ctrl+s")
            assert saved == []

            area.load_text(_PROFILE.replace("workers: 2", "workers: 7"))
            await pilot.pause(0.6)
            tabs.active = "form"
            await pilot.pause(0.6)
            assert field(app, "settings", "defaults", "workers").value == "7"
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            assert not app.dirty
            await pilot.press("ctrl+q")
        return app

    app = asyncio.run(drive())
    assert app.return_value is True
    assert len(saved) == 1 and "workers: 7" in saved[0] and "# kept comment" in saved[0]


def test_profile_editor_adds_and_removes_entries_and_guards_unsaved_work() -> None:
    saved: list[str] = []

    async def drive() -> ProfileEditorApp:
        app = ProfileEditorApp("demo", _PROFILE, load_schema(), {}, check=_check, save=saved.append)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause(0.4)
            engines = ("workspaces", "default", "engines")
            new_name = next(
                w for w, (p, kind, _h) in app._fields.items() if kind == "new" and p[:-1] == engines
            )
            new_name.value = "spark"
            add = next(b for b, (what, p) in app._buttons.items() if what == "add" and p == engines)
            add.press()
            await pilot.pause(0.5)
            assert "spark" in app.doc["workspaces"]["default"]["engines"]
            remove = next(
                b
                for b, (what, p) in app._buttons.items()
                if what == "remove" and p == (*engines, "duck")
            )
            remove.press()
            await pilot.pause(0.5)
            assert "duck" not in app.doc["workspaces"]["default"]["engines"]
            await pilot.press("ctrl+q")  # unsaved: the first press only warns
            await pilot.pause(0.2)
            assert app.is_running
            await pilot.press("ctrl+q")
        return app

    app = asyncio.run(drive())
    assert app.return_value is False and saved == []
