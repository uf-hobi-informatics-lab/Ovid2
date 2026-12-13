"""The installer, full screen.

The same flow as line mode: :class:`TuiUI` *is* a :class:`PlainUI` whose lines
go to the log pane and whose prompts become the question panel. The steps
(:mod:`ovid2.installer.install`) run unchanged on a worker thread and never
know which interface they are talking to.

Screen frame (``installer-theme-spec.md``): top band — sprout, ``OVID2
INSTALLER``, progress rule; left — the question and its options above the log;
right — the manual, opened with ``F1`` (or ``?`` on a list); bottom — key hints.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from ovid2.installer import logo, theme
from ovid2.installer.flow import FlowEngine
from ovid2.installer.flow.questions import Choice, Question
from ovid2.installer.plain import _BACK, Cancelled, PlainUI
from ovid2.installer.tui.manual_panel import ManualPanel

__all__ = ["CSS_VARIABLES", "InstallerApp", "TuiUI", "run_installer"]

CSS_VARIABLES: dict[str, str] = {
    f"om-{name.replace('_', '-')}": value for name, value in theme.TOKENS.items()
}
"""The installer palette as Textual CSS variables (``$om-installer`` …)."""

_DEPTH = theme.ColorDepth.TRUECOLOR


@dataclass
class _Ask:
    """One pending prompt, handed from the worker thread to the screen."""

    prompt: str
    kind: str
    choices: tuple[Choice, ...] = ()
    default: Any = None
    help_text: str = ""
    help_key: str = "01-getting-started/install"
    writes: str = ""
    allow_back: bool = False
    value: Any = None
    cancelled: bool = False
    answered: threading.Event = field(default_factory=threading.Event)


class TuiUI(PlainUI):
    """A :class:`PlainUI` that draws on an :class:`InstallerApp`.

    Its methods are called from the worker thread; each one hops to the
    screen's thread. Every line is also kept in :attr:`transcript`, printed to
    the terminal when the app closes so the address and the one-time password
    stay in the scrollback.
    """

    can_run_privileged = False
    """``sudo`` needs the terminal; the screen only shows the command to run."""

    def __init__(self, app: InstallerApp, *, assume_yes: bool = False) -> None:
        super().__init__(depth=_DEPTH, assume_yes=assume_yes)
        self._app = app
        self._asking = False
        self.transcript: list[str] = []

    def write(self, text: str = "") -> None:
        """Add one line to the log pane."""
        if self._asking and not text:
            return
        self.transcript.append(text)
        self._app.call_from_thread(self._app.log_line, text)

    def banner(self, mood: str = "idle") -> None:
        """Nothing to print: the top band carries the sprout."""
        self._app.call_from_thread(self._app.set_mood, mood)

    def heading(self, title: str, step: int, total: int) -> None:
        """Move the progress rule and name the step."""
        if not self._asking:
            self.transcript.append(f"\n{title}  ({step} of {total})")
        self._app.call_from_thread(self._app.set_progress, title, step, total, not self._asking)

    def status(self, state: str, text: str) -> None:
        """Log a status line and let the sprout react to trouble."""
        super().status(state, text)
        if state in {"error", "warning"}:
            self._app.call_from_thread(self._app.set_mood, state)

    def run_flow(self, engine: FlowEngine) -> dict[str, Any]:
        """Ask the questions on the question panel; the log stays for the steps."""
        self._asking = True
        try:
            return super().run_flow(engine)
        finally:
            self._asking = False

    def _wait(self, ask: _Ask) -> Any:
        self._app.call_from_thread(self._app.present, ask)
        ask.answered.wait()
        if ask.cancelled:
            raise Cancelled
        return ask.value

    def confirm(self, prompt: str, *, default: bool = True) -> bool:
        """Ask a yes / no question on the question panel."""
        if self.assume_yes:
            return default
        return bool(self._wait(_Ask(prompt, "confirm", default=default)))

    def _ask_one(self, engine: FlowEngine, question: Question) -> Any:
        default = engine.default(question)
        if self.assume_yes:
            return default
        choices: tuple[Choice, ...] = ()
        if question.kind == "choice" and question.choices is not None:
            choices = question.choices(engine.answers)
        answered, _total = engine.progress()
        return self._wait(
            _Ask(
                question.prompt,
                question.kind,
                choices=choices,
                default=default,
                help_text=question.help,
                help_key=question.help_key,
                writes=question.profile_path or "",
                allow_back=answered > 0,
            )
        )


class InstallerApp(App[int]):
    """Full-screen installer.

    Args:
        job: The installation to run, given the interface to talk to; returns
            the exit code. Runs on a worker thread.
        assume_yes: Take every default without asking.
        motion: Animate the sprout.
    """

    CSS = """
    Screen { background: $om-ground; color: $om-text; }
    * { scrollbar-background: $om-panel-alt; scrollbar-color: $om-border; scrollbar-color-hover: $om-muted;
        scrollbar-color-active: $om-installer; scrollbar-size-vertical: 1; }
    #top { height: 12; padding: 0 1; }
    #logo { width: 30; height: 11; }
    #brandbox { padding: 3 0 0 2; }
    #brand { height: 1; }
    #creed { color: $om-muted; height: 1; }
    #progress { height: 1; margin-top: 1; }
    #step { color: $om-muted; height: 1; }
    #body { height: 1fr; }
    #main { width: 1fr; padding: 0 1; }
    #question { color: $om-text-strong; text-style: bold; height: auto; margin-bottom: 1; }
    #options { height: auto; max-height: 18; background: $om-panel-alt; border: round $om-border; }
    #options:focus { border: round $om-installer; }
    #options > .option-list--option-highlighted { background: $om-panel; color: $om-text-strong; }
    #answer { border: round $om-installer; background: $om-panel; }
    #hint { color: $om-muted; height: auto; }
    #problem { color: $om-error; height: auto; }
    #log { height: 1fr; background: $om-panel-alt; border: round $om-border; margin-top: 1; }
    #keys { height: 1; padding: 0 1; color: $om-muted; }
    .hidden { display: none; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f1", "toggle_help", "help", priority=True),
        Binding("escape", "go_back", "back"),
        Binding("ctrl+q", "quit_installer", "quit", priority=True),
    ]

    def __init__(
        self,
        job: Callable[[TuiUI], int],
        *,
        assume_yes: bool = False,
        motion: bool = True,
    ) -> None:
        super().__init__()
        self.ui = TuiUI(self, assume_yes=assume_yes)
        self._job = job
        self._motion = motion
        self._mood = "idle"
        self._mood_since = time.monotonic()
        self._ask: _Ask | None = None
        self._finished: int | None = None

    def get_css_variables(self) -> dict[str, str]:
        """Add the installer palette to Textual's variables."""
        return {**super().get_css_variables(), **CSS_VARIABLES}

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static("", id="logo")
            with Vertical(id="brandbox"):
                yield Static(self._brand(), id="brand")
                yield Static(theme.CREED, id="creed")
                yield Static("", id="progress")
                yield Static("", id="step")
        with Horizontal(id="body"):
            with Vertical(id="main"):
                yield Static("", id="question", classes="hidden")
                yield OptionList(id="options", classes="hidden")
                yield Input(id="answer", classes="hidden")
                yield Static("", id="hint", classes="hidden")
                yield Static("", id="problem", classes="hidden")
                yield RichLog(id="log", wrap=True, markup=False, highlight=False)
            yield ManualPanel(id="help")
        yield Static("", id="keys")

    def _brand(self) -> Text:
        brand = Text.from_ansi(theme.wordmark(_DEPTH))
        brand.append("  ")
        brand.append(
            " INSTALLER ", style=f"bold {theme.color('ground')} on {theme.color('installer')}"
        )
        return brand

    def on_mount(self) -> None:
        """Start the sprout and the installation."""
        self.query_one("#help", ManualPanel).add_class("hidden")
        self._draw_logo()
        self._draw_keys()
        if self._motion:
            self.set_interval(1 / logo.FPS, self._draw_logo)
        self.run_worker(self._work, thread=True, exclusive=True, name="install")

    def on_unmount(self) -> None:
        """Release a job that is still waiting for an answer when the screen goes away."""
        if self._ask is not None:
            pending, self._ask = self._ask, None
            pending.cancelled = True
            pending.answered.set()

    # -- worker side -----------------------------------------------------

    def _work(self) -> None:
        try:
            code = self._job(self.ui)
        except Cancelled:
            code = 130
        self.call_from_thread(self._finish, code)

    def _finish(self, code: int) -> None:
        self._finished = code
        if code == 130:
            self.exit(code)
            return
        self.set_mood("success" if code == 0 else "error")
        self._hide_question()
        self.query_one("#step", Static).update(
            "Done — press Enter to leave." if code == 0 else "Stopped with a problem — press Enter."
        )
        self._draw_keys()
        self.query_one("#log", RichLog).focus()

    # -- drawing ---------------------------------------------------------

    def _draw_logo(self) -> None:
        elapsed = time.monotonic() - self._mood_since
        frame = logo.render_size(self._mood, "M", t=elapsed, motion=self._motion)
        self.query_one("#logo", Static).update(Text.from_ansi(frame.ansi(_DEPTH)))

    def _draw_keys(self) -> None:
        if self._finished is not None:
            keys = [("Enter", "leave"), ("F1", "manual")]
        elif self._ask is not None:
            keys = [("Enter", "choose"), ("F1", "help"), ("Ctrl+Q", "quit")]
            if self._ask.allow_back:
                keys.insert(1, ("Esc", "back"))
        else:
            keys = [("F1", "manual"), ("…", "working")]
        line = Text()
        for key, action in keys:
            line.append(key, style=f"bold {theme.color('installer')}")
            line.append(f" {action}   ", style=theme.color("muted"))
        self.query_one("#keys", Static).update(line)

    def set_mood(self, mood: str) -> None:
        """Change the sprout's state."""
        if mood != self._mood and mood in logo.MOODS:
            self._mood, self._mood_since = mood, time.monotonic()
            self._draw_logo()

    def set_progress(self, title: str, step: int, total: int, log: bool = True) -> None:
        """Move the progress rule to ``step`` of ``total``."""
        self.query_one("#progress", Static).update(
            Text.from_ansi(theme.progress_rule(step, total, _DEPTH))
        )
        self.query_one("#step", Static).update(f"step {step} of {total} · {title}")
        if log:
            self.log_line("")
            self.log_line(theme.paint(title, _DEPTH, fg="installer", bold=True))
        if self._ask is None:
            self.set_mood("working")

    def log_line(self, text: str) -> None:
        """Append one line to the log pane."""
        self.query_one("#log", RichLog).write(Text.from_ansi(text))

    # -- asking ----------------------------------------------------------

    def present(self, ask: _Ask) -> None:
        """Show a prompt on the question panel."""
        self._ask = ask
        self.set_mood("asking")
        self.query_one("#question", Static).update(f"\u276f {ask.prompt}")
        self.query_one("#question").remove_class("hidden")
        hint = self.query_one("#hint", Static)
        hint.update(f"writes {ask.writes}" if ask.writes else "")
        hint.set_class(not ask.writes, "hidden")
        self.query_one("#problem").add_class("hidden")
        options = self.query_one("#options", OptionList)
        answer = self.query_one("#answer", Input)
        if ask.kind == "text":
            options.add_class("hidden")
            answer.remove_class("hidden")
            answer.value = "" if ask.default is None else str(ask.default)
            answer.focus()
        else:
            answer.add_class("hidden")
            options.remove_class("hidden")
            options.clear_options()
            rows = ask.choices or (Choice("yes", "Yes"), Choice("no", "No"))
            for number, row in enumerate(rows):
                if number:
                    options.add_option(None)
                label = Text(row.label, style="bold")
                if row.disabled:
                    label.append(f"   {row.disabled}", style=theme.color("warning"))
                for detail in row.detail:
                    label.append(f"\n  {detail}", style=theme.color("muted"))
                options.add_option(Option(label, id=row.value, disabled=bool(row.disabled)))
            wanted = ask.default
            if ask.kind == "confirm":
                wanted = "yes" if ask.default else "no"
            index = next((i for i, row in enumerate(rows) if row.value == wanted), 0)
            options.highlighted = index
            options.focus()
        self._draw_keys()
        help_panel = self.query_one("#help", ManualPanel)
        if not help_panel.has_class("hidden"):
            help_panel.show_topic(ask.help_key)

    def _hide_question(self) -> None:
        for name in ("#question", "#options", "#answer", "#hint", "#problem"):
            self.query_one(name).add_class("hidden")

    def _resolve(self, value: Any, *, cancelled: bool = False) -> None:
        ask = self._ask
        if ask is None:
            return
        self._ask = None
        ask.value, ask.cancelled = value, cancelled
        self._hide_question()
        self.set_mood("working")
        self._draw_keys()
        ask.answered.set()

    @on(OptionList.OptionSelected, "#options")
    def _picked(self, event: OptionList.OptionSelected) -> None:
        ask = self._ask
        if ask is None:
            return
        value: Any = event.option.id
        if ask.kind == "confirm":
            value = value == "yes"
        self._resolve(value)

    @on(Input.Submitted, "#answer")
    def _typed(self, event: Input.Submitted) -> None:
        ask = self._ask
        if ask is None:
            return
        text = event.value.strip()
        self._resolve(text if text else ask.default)

    def on_key(self, event: Any) -> None:
        """``?`` on a list opens the help; Enter leaves once finished."""
        if event.key == "question_mark" and isinstance(self.focused, OptionList):
            event.stop()
            self.action_toggle_help()
        elif (
            event.key == "enter"
            and self._finished is not None
            and not isinstance(self.focused, Input)
        ):
            event.stop()
            self.exit(self._finished)

    # -- actions ---------------------------------------------------------

    def action_toggle_help(self) -> None:
        """Open or close the manual beside the question."""
        panel = self.query_one("#help", ManualPanel)
        showing = panel.has_class("hidden")
        panel.set_class(not showing, "hidden")
        if showing:
            ask = self._ask
            self.call_after_refresh(
                panel.show_topic,
                ask.help_key if ask else (panel.page_key or "01-getting-started/quick-test"),
            )
        elif self._ask is not None:
            target = "#answer" if self._ask.kind == "text" else "#options"
            self.query_one(target).focus()

    def action_go_back(self) -> None:
        """Go back one question."""
        if self._ask is not None and self._ask.allow_back:
            self._resolve(_BACK)

    def action_quit_installer(self) -> None:
        """Leave: at a question, or once finished. Never in the middle of a step."""
        if self._finished is not None:
            self.exit(self._finished)
        elif self._ask is not None:
            self._resolve(None, cancelled=True)
        else:
            self.notify("A step is running — it will stop at the next question.", timeout=4)


def run_installer(
    job: Callable[[PlainUI], int], *, assume_yes: bool = False, motion: bool = True
) -> int:
    """Run ``job`` full screen and return its exit code.

    When the screen closes, everything the job wrote is printed to the
    terminal, so the result stays in the scrollback.
    """
    app = InstallerApp(job, assume_yes=assume_yes, motion=motion)
    code = app.run()
    for line in app.ui.transcript:
        print(line)
    return 130 if code is None else code
