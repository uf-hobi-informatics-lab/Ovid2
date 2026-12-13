"""The manual as a help side panel.

A thin Textual face on :class:`ovid2.manual.terminal.Reader`: the page above,
one command line below (a link's number, ``/words``, ``t``, ``n``, ``p``,
``b``). Shared by the installer and the profile editor.
"""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Input, Static

from ovid2.manual.loader import load_manual
from ovid2.manual.terminal import Reader, View

__all__ = ["ManualPanel"]


class ManualPanel(Vertical):
    """Read the manual beside the screen you are working on."""

    DEFAULT_CSS = """
    ManualPanel { width: 46%; min-width: 40; border-left: solid $om-border; background: $om-panel-alt; padding: 0 1; }
    ManualPanel > #manual-title { color: $om-installer; text-style: bold; height: 1; }
    ManualPanel > VerticalScroll { height: 1fr; }
    ManualPanel > #manual-note { color: $om-muted; height: auto; max-height: 2; }
    ManualPanel > Input { border: tall $om-border; background: $om-ground; }
    """

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._reader: Reader | None = None
        self._topic = ""

    def compose(self) -> ComposeResult:
        yield Static("? MANUAL", id="manual-title")
        with VerticalScroll():
            yield Static("", id="manual-page")
        yield Static("", id="manual-note")
        yield Input(placeholder="number · /search · t contents · n p · b back", id="manual-cmd")

    def _ensure(self) -> Reader:
        width = max(40, self.size.width - 4) if self.size.width else 60
        if self._reader is None or self._reader.width != width:
            current = self._reader.page.key if self._reader and self._reader.page else ""
            self._reader = Reader(load_manual(), width=width, color=True)
            if current:
                self._reader.open(current)
        return self._reader

    def _draw(self, view: View) -> None:
        if view.lines:
            self.query_one("#manual-page", Static).update(Text.from_ansi("\n".join(view.lines)))
            self.query_one(VerticalScroll).scroll_home(animate=False)
        self.query_one("#manual-note", Static).update(view.message)

    def show_topic(self, topic: str) -> None:
        """Open the page (or section) that matches ``topic``."""
        self._topic = topic
        self._draw(self._ensure().open(topic))

    def run_command(self, command: str) -> None:
        """Carry out one reader command (``q`` is ignored: the panel has its own key)."""
        if command.strip().lower() in {"q", "quit", "exit"}:
            return
        self._draw(self._ensure().command(command))

    @property
    def page_key(self) -> str:
        """Key of the page on show (empty before the first one)."""
        reader = self._reader
        return reader.page.key if reader and reader.page else ""

    @on(Input.Submitted, "#manual-cmd")
    def _submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.run_command(event.value)
        event.input.value = ""
