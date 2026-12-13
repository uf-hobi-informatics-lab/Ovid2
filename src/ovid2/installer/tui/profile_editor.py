"""``ovid2 profile edit`` — a settings profile as a form or as YAML.

Both tabs edit the same document. The **Form** is drawn from the profile
schema (:mod:`.schema_model`): sections fold, a value that must come from a
list is a list (:mod:`ovid2.profiles.choices`), and the description of the
field in focus is shown on the help line. The **YAML** tab is the text itself.
Findings come from the same checks as ``ovid2 profile validate``.

The editor only edits and saves a stored profile. Applying it is
``ovid2 profile apply``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, ClassVar

import yaml
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import DescendantFocus
from textual.widget import Widget
from textual.widgets import (
    Button,
    Collapsible,
    Input,
    Label,
    Select,
    SelectionList,
    Static,
    TabbedContent,
    TabPane,
    TextArea,
)

from ovid2.installer import theme
from ovid2.installer.tui import schema_model as model
from ovid2.installer.tui.app import CSS_VARIABLES
from ovid2.installer.tui.manual_panel import ManualPanel
from ovid2.profiles import yamlio
from ovid2.profiles.choices import choices_for
from ovid2.profiles.model import Issue

__all__ = ["ProfileEditorApp"]

Path = tuple[str, ...]
Checker = Callable[[str], tuple[dict[str, Any] | None, list[Issue]]]
_HELP_PAGE = "08-operations/profiles"


class ProfileEditorApp(App[bool]):
    """Edit one stored profile.

    Args:
        name: Profile name (shown, and passed to ``save``).
        text: The profile's YAML.
        schema: The profile JSON schema.
        lists: Closed value lists (:func:`ovid2.profiles.choices.collect_lists`).
        check: Returns ``(document, findings)`` for YAML text.
        save: Stores YAML text under ``name``.

    The app returns ``True`` when the profile was saved at least once.
    """

    CSS = """
    Screen { background: $om-ground; color: $om-text; }
    * { scrollbar-background: $om-panel-alt; scrollbar-color: $om-border; scrollbar-size-vertical: 1; }
    #title { height: 1; padding: 0 1; }
    #body { height: 1fr; }
    #editor { width: 1fr; }
    TabbedContent, TabPane { height: 1fr; }
    #form { height: 1fr; padding: 0 1; }
    .row { height: auto; margin-bottom: 1; }
    .row > Label { width: 30; padding: 0 1 0 0; color: $om-text-soft; }
    .row > Static { width: 1fr; color: $om-muted; }
    Input, Select > SelectCurrent, SelectionList { background: $om-panel; }
    Input:focus, Select:focus > SelectCurrent, SelectionList:focus { background: $om-border; }
    Tabs { background: $om-ground; } Tab.-active { color: $om-installer; } Underline > .underline--bar { color: $om-installer; }
    TextArea { background: $om-panel-alt; }
    .row > Input, .row > Select, .row > SelectionList { width: 1fr; }
    .row > SelectionList { height: auto; max-height: 8; }
    .inert > Label { color: $om-muted; }
    Collapsible { background: $om-panel-alt; border-top: solid $om-border; padding: 0 1; }
    CollapsibleTitle { color: $om-installer; }
    #yaml { height: 1fr; }
    #fieldhelp { height: auto; max-height: 4; padding: 0 1; color: $om-link; background: $om-panel-alt; }
    #findings { height: auto; max-height: 7; padding: 0 1; }
    #keys { height: 1; padding: 0 1; color: $om-muted; }
    .hidden { display: none; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "save", "save", priority=True),
        Binding("f1", "toggle_help", "manual", priority=True),
        Binding("ctrl+q", "leave", "quit", priority=True),
    ]

    def __init__(
        self,
        name: str,
        text: str,
        schema: dict[str, Any],
        lists: dict[str, list[str]],
        *,
        check: Checker,
        save: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.profile_name = name
        self.text = text
        self.schema = schema
        self.lists = lists
        self._check = check
        self._save = save
        self.doc: dict[str, Any] = {}
        self.issues: list[Issue] = []
        self.dirty = False
        self.saved = False
        self._form_changed = False
        self._tab = "form"
        self._fields: dict[Widget, tuple[Path, str, str]] = {}
        self._buttons: dict[Widget, tuple[str, Path]] = {}
        self._leave_armed = False
        self._quiet = False

    def get_css_variables(self) -> dict[str, str]:
        """Add the installer palette to Textual's variables."""
        return {**super().get_css_variables(), **CSS_VARIABLES}

    def compose(self) -> ComposeResult:
        yield Static("", id="title")
        with Horizontal(id="body"):
            with Vertical(id="editor"), TabbedContent(initial="form"):
                with TabPane("Form", id="form"):
                    yield VerticalScroll(id="form-body")
                with TabPane("YAML", id="yaml"):
                    yield TextArea.code_editor(self.text, language="yaml", id="yaml-text")
            yield ManualPanel(id="help")
        yield Static("", id="fieldhelp")
        yield Static("", id="findings")
        yield Static("", id="keys")

    async def on_mount(self) -> None:
        """Parse the profile and draw the form (or open the YAML when it is broken)."""
        self.query_one("#help", ManualPanel).add_class("hidden")
        doc, issues = self._check(self.text)
        self.issues = issues
        if doc is None:
            self._tab = "yaml"
            self.query_one(TabbedContent).active = "yaml"
        else:
            self.doc = doc
            await self._rebuild()
        self._draw_status()

    # -- form ------------------------------------------------------------

    async def _rebuild(self) -> None:
        self._fields.clear()
        self._buttons.clear()
        body = self.query_one("#form-body", VerticalScroll)
        self._quiet = True
        await body.remove_children()
        root = model.resolve(self.schema, self.schema)
        await body.mount_all(self._section_children(root, ()))
        self.call_after_refresh(self._unquiet)

    def _unquiet(self) -> None:
        self._quiet = False

    def _section_children(self, schema: dict[str, Any], path: Path) -> list[Widget]:
        widgets: list[Widget] = []
        known = schema.get("properties") or {}
        resolved = {key: model.resolve(child, self.schema) for key, child in known.items()}
        # Plain fields first, then the sections that fold.
        for key in sorted(resolved, key=lambda k: model.kind_of(resolved[k]) == "section"):
            widgets.append(self._field(key, resolved[key], (*path, key)))
        entries = schema.get("additionalProperties")
        if isinstance(entries, dict):
            entry_schema = model.resolve(entries, self.schema)
            here = model.get_at(self.doc, path) if path else self.doc
            for name in [k for k in (here or {}) if k not in known]:
                remove = Button(f"Remove {name}", variant="error", compact=True)
                self._buttons[remove] = ("remove", (*path, name))
                inner = self._field(name, entry_schema, (*path, name))
                if isinstance(inner, Collapsible):
                    inner.compose_add_child(remove)
                    widgets.append(inner)
                else:
                    widgets += [inner, remove]
            what = path[-1].replace("_", " ") if path else "profile"
            new_name = Input(placeholder=f"new name in {what}", compact=True)
            add = Button(f"Add to {what}", compact=True)
            self._buttons[add] = ("add", path)
            self._fields[new_name] = ((*path, ""), "new", f"Name of a new entry in {what}.")
            widgets.append(Horizontal(Label(""), new_name, add, classes="row"))
        return widgets

    def _field(self, key: str, schema: dict[str, Any], path: Path) -> Widget:
        kind = model.kind_of(schema)
        title = key.replace("_", " ")
        help_text = model.describe(schema)
        if kind == "section":
            return Collapsible(
                *self._section_children(schema, path), title=title, collapsed=len(path) > 1
            )
        current = model.get_at(self.doc, path)
        listed = choices_for(".".join(path), self.lists)
        control: Widget
        if kind == "list":
            items = model.resolve(schema.get("items"), self.schema)
            options = listed or items.get("enum")
            chosen = [str(item) for item in (current or [])]
            if options:
                every = list(dict.fromkeys([*map(str, options), *chosen]))
                control = SelectionList[str](
                    *[(item, item, item in chosen) for item in every], compact=True
                )
                kind = "choices"
            else:
                control = Input(", ".join(chosen), placeholder="comma-separated", compact=True)
        elif kind == "freeform":
            shown = json.dumps(current) if current else ""
            control = Input(shown, placeholder='{"key": "value"}', compact=True)
        elif "const" in schema:
            control = Static(str(schema["const"]))
        elif "enum" in schema or listed or kind == "boolean":
            if kind == "boolean":
                values, kind = ["true", "false"], "boolean"
                shown = "" if current is None else str(bool(current)).lower()
            else:
                values = [str(v) for v in (schema.get("enum") or listed or []) if v is not None]
                shown = "" if current is None else str(current)
            if shown and shown not in values:
                values.append(shown)
            control = Select[str](
                [(value, value) for value in values],
                value=shown if shown else Select.NULL,
                prompt="—",
                compact=True,
            )
            kind = f"select:{kind}"
        else:
            control = Input("" if current is None else str(current), compact=True)
        self._fields[control] = (path, kind, help_text or title)
        inert = schema.get("x-ovid2-status") == "inert"
        label = Label(title + ("  (not in use yet)" if inert else ""))
        return Horizontal(label, control, classes="row inert" if inert else "row")

    def _store(self, widget: Widget, value: Any) -> None:
        if self._quiet or widget not in self._fields:
            return
        path, kind, _help = self._fields[widget]
        if kind == "new":
            return
        if kind == "freeform":
            text = str(value).strip()
            try:
                parsed = yaml.safe_load(text) if text else {}
            except yaml.YAMLError:
                parsed = None
            if not isinstance(parsed, dict):
                self.query_one("#fieldhelp", Static).update("Not a mapping yet — keep typing.")
                return
            value = parsed
        elif kind == "list":
            value = [item.strip() for item in str(value).split(",") if item.strip()] or None
        elif kind == "select:boolean":
            value = None if value is None else value == "true"
        elif kind in {"select:integer", "select:number"}:
            value = model.parse_scalar(str(value or ""), kind.split(":")[1])
        elif kind in {"integer", "number", "string"}:
            value = model.parse_scalar(str(value), kind)
        before = model.get_at(self.doc, path)
        if value == before or (not value and not before and value is not False):
            return  # a widget announcing the value it was drawn with
        model.set_at(self.doc, path, value)
        self.dirty = self._form_changed = True
        self._revalidate_soon()

    @on(Input.Changed)
    def _input_changed(self, event: Input.Changed) -> None:
        self._store(event.input, event.value)

    @on(Select.Changed)
    def _select_changed(self, event: Select.Changed) -> None:
        value = None if event.value is Select.NULL else str(event.value)
        self._store(event.select, value)

    @on(SelectionList.SelectedChanged)
    def _selection_changed(self, event: SelectionList.SelectedChanged[str]) -> None:
        self._store(event.selection_list, list(event.selection_list.selected))

    @on(Button.Pressed)
    async def _button(self, event: Button.Pressed) -> None:
        action = self._buttons.get(event.button)
        if action is None:
            return
        what, path = action
        if what == "remove":
            model.set_at(self.doc, path, None)
        else:
            source = next(
                (
                    w
                    for w, (p, kind, _h) in self._fields.items()
                    if kind == "new" and p[:-1] == path
                ),
                None,
            )
            name = source.value.strip() if isinstance(source, Input) else ""
            here = model.get_at(self.doc, path) if path else self.doc
            if not name or name in (here or {}):
                self.notify("Type a new name first.", severity="warning")
                return
            model.set_at(self.doc, (*path, name), {})
        self.dirty = self._form_changed = True
        await self._rebuild()
        self._revalidate_soon()

    @on(TextArea.Changed, "#yaml-text")
    def _yaml_changed(self) -> None:
        if self._quiet or self._tab != "yaml":
            return
        self.dirty = True
        self._revalidate_soon()

    def on_descendant_focus(self, event: DescendantFocus) -> None:
        """Show the description of the field in focus."""
        entry = self._fields.get(event.widget)
        if entry is not None:
            path, _kind, help_text = entry
            line = Text(".".join(part for part in path if part) + "  ", style="bold")
            line.append(help_text, style=theme.color("link"))
            self.query_one("#fieldhelp", Static).update(line)

    # -- the two views of one document -------------------------------------

    def current_text(self) -> str:
        """Return the YAML as it stands, whichever tab is open."""
        if self._tab == "yaml":
            return str(self.query_one("#yaml-text", TextArea).text)
        if self._form_changed:
            self.text = yamlio.patch(self.text, model.pruned(self.doc))[0]
            self._form_changed = False
        return self.text

    @on(TabbedContent.TabActivated)
    async def _tab_changed(self, event: TabbedContent.TabActivated) -> None:
        target = event.pane.id or "form"
        if target == self._tab:
            return
        area = self.query_one("#yaml-text", TextArea)
        if target == "yaml":
            text = self.current_text()
            self._tab = "yaml"
            if area.text != text:
                self._quiet = True
                area.load_text(text)
                self.call_after_refresh(self._unquiet)
            return
        doc, issues = self._check(area.text)
        if doc is None:
            self.issues = issues
            self._draw_status()
            self.notify(
                "Fix the YAML first — the form needs a readable document.", severity="error"
            )
            self.query_one(TabbedContent).active = "yaml"
            return
        self.text, self.doc, self.issues = area.text, doc, issues
        self._tab = "form"
        await self._rebuild()
        self._draw_status()

    # -- findings ----------------------------------------------------------

    def _revalidate_soon(self) -> None:
        self._leave_armed = False
        self.set_timer(0.4, self._revalidate, name="check")

    def _revalidate(self) -> None:
        _doc, self.issues = self._check(self.current_text())
        self._draw_status()

    def _draw_status(self) -> None:
        title = Text.from_ansi(theme.wordmark(theme.ColorDepth.TRUECOLOR))
        title.append(
            "  PROFILE ", style=f"bold {theme.color('ground')} on {theme.color('installer')}"
        )
        title.append(f"  {self.profile_name}", style="bold")
        state = "unsaved changes" if self.dirty else ("saved" if self.saved else "no changes")
        title.append(f"   {state}", style=theme.color("warning" if self.dirty else "muted"))
        self.query_one("#title", Static).update(title)
        findings = Text()
        if not self.issues:
            findings.append("✓ no findings", style=theme.color("ok"))
        for issue in self.issues[:6]:
            colour = "warning" if issue.severity == "warning" else "error"
            findings.append(f"{issue.severity:<8}", style=f"bold {theme.color(colour)}")
            findings.append(f"{issue.path or '(document)'}  ", style="bold")
            findings.append(issue.message + "\n")
        if len(self.issues) > 6:
            findings.append(f"… and {len(self.issues) - 6} more", style=theme.color("muted"))
        self.query_one("#findings", Static).update(findings)
        keys = Text()
        for key, action in (("Ctrl+S", "save"), ("F1", "manual"), ("Ctrl+Q", "quit")):
            keys.append(key, style=f"bold {theme.color('installer')}")
            keys.append(f" {action}   ", style=theme.color("muted"))
        keys.append("applying is a separate step: ovid2 profile apply", style=theme.color("muted"))
        self.query_one("#keys", Static).update(keys)

    # -- actions -----------------------------------------------------------

    def action_save(self) -> None:
        """Store the profile. Unreadable YAML is refused; findings are not."""
        text = self.current_text()
        doc, self.issues = self._check(text)
        if doc is None:
            self._draw_status()
            self.notify("Not saved: the YAML cannot be read.", severity="error")
            return
        self._save(text)
        self.text, self.dirty, self.saved = text, False, True
        self._draw_status()
        count = len(self.issues)
        self.notify("Saved." if not count else f"Saved, with {count} finding(s) to look at.")

    def action_toggle_help(self) -> None:
        """Open or close the manual."""
        panel = self.query_one("#help", ManualPanel)
        showing = panel.has_class("hidden")
        panel.set_class(not showing, "hidden")
        if showing:
            self.call_after_refresh(panel.show_topic, panel.page_key or _HELP_PAGE)

    def action_leave(self) -> None:
        """Quit; with unsaved changes, ask by pressing twice."""
        if self.dirty and not self._leave_armed:
            self._leave_armed = True
            self.notify("Unsaved changes. Ctrl+S saves; Ctrl+Q again leaves without saving.")
            return
        self.exit(self.saved)
