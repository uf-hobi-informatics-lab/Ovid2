"""Line-mode installer interface.

Works on any terminal, over a slow SSH link and in a pipe: plain lines, a
numbered list for choices, ``?`` for help, ``b`` to go back. It drives the same
:class:`~ovid2.installer.flow.engine.FlowEngine` as the full-screen installer.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any, TextIO

from ovid2.installer import logo, theme
from ovid2.installer.flow.engine import FlowEngine
from ovid2.installer.flow.questions import Choice, Question

_TRUE = {"y", "yes"}
_FALSE = {"n", "no"}


class Cancelled(Exception):
    """The operator left the installer."""


class PlainUI:
    """Print and prompt in plain lines.

    Args:
        depth: Colour depth to paint with.
        assume_yes: Take every default without prompting (unattended).
        out: Where to print.
        reader: How to read one line (``input`` by default).
    """

    def __init__(
        self,
        *,
        depth: theme.ColorDepth | None = None,
        assume_yes: bool = False,
        out: TextIO | None = None,
        reader: Callable[[str], str] = input,
    ) -> None:
        self.depth = depth if depth is not None else theme.detect_depth()
        self.assume_yes = assume_yes
        self.out = out if out is not None else sys.stdout
        self._reader = reader

    # -- output ----------------------------------------------------------

    def write(self, text: str = "") -> None:
        """Print one line."""
        print(text, file=self.out, flush=True)

    def paint(self, text: str, token: str, *, bold: bool = False) -> str:
        """Colour ``text`` with a theme token."""
        return theme.paint(text, self.depth, fg=token, bold=bold)

    def banner(self, mood: str = "idle") -> None:
        """Print the sprout, the wordmark and the creed."""
        frame = logo.render_size(mood, "S", motion=False)
        self.write()
        self.write(frame.ansi(self.depth))
        self.write(
            f"  {theme.wordmark(self.depth)}  {self.paint('INSTALLER', 'installer', bold=True)}"
        )
        self.write(f"  {self.paint(theme.CREED, 'dim')}")
        self.write()

    def heading(self, title: str, step: int, total: int) -> None:
        """Print a step heading with the progress rule."""
        rule = theme.progress_rule(step, total, self.depth)
        self.write(f"{self.paint(title, 'installer', bold=True)}  {rule}  {step} of {total}")

    def status(self, state: str, text: str) -> None:
        """Print one status line (``ok`` / ``warning`` / ``error`` / ``working``)."""
        self.write(f"  {theme.status_label(state, self.depth)}  {text}")

    def note(self, text: str) -> None:
        """Print a dim, indented line."""
        self.write(f"  {self.paint(text, 'dim')}")

    # -- input -----------------------------------------------------------

    def _read(self, prompt: str) -> str:
        try:
            return self._reader(prompt).strip()
        except (EOFError, KeyboardInterrupt) as exc:
            raise Cancelled from exc

    def confirm(self, prompt: str, *, default: bool = True) -> bool:
        """Ask a yes / no question."""
        if self.assume_yes:
            return default
        hint = "Y/n" if default else "y/N"
        while True:
            reply = self._read(f"{prompt} [{hint}] ").lower()
            if not reply:
                return default
            if reply in _TRUE | _FALSE:
                return reply in _TRUE
            self.note("Answer y or n.")

    def _ask_one(self, engine: FlowEngine, question: Question) -> Any:
        default = engine.default(question)
        if self.assume_yes:
            return default
        self.write(question.prompt)
        choices: tuple[Choice, ...] = ()
        if question.kind == "choice" and question.choices is not None:
            choices = question.choices(engine.answers)
            for number, choice in enumerate(choices, start=1):
                label = f"  {number}) {choice.label}"
                if choice.disabled:
                    self.write(self.paint(f"{label}  ({choice.disabled})", "dim"))
                else:
                    self.write(label)
                for detail in choice.detail:
                    self.note(f"     {detail}")
        shown = default
        if choices:
            shown = next((n for n, c in enumerate(choices, 1) if c.value == default), None)
        elif question.kind == "confirm":
            shown = "Y/n" if default else "y/N"
        reply = self._read(f"[{shown}] (? help, b back, q quit) > ")
        lowered = reply.lower()
        if lowered == "?":
            self.note(question.help or "No further help for this question.")
            self.note(f"More: ovid2 help {question.help_key}")
            return self._ask_one(engine, question)
        if lowered == "q":
            raise Cancelled
        if lowered == "b":
            return _BACK
        if not reply:
            return default
        if choices:
            if reply.isdigit() and 1 <= int(reply) <= len(choices):
                return choices[int(reply) - 1].value
            return reply
        if question.kind == "confirm":
            if lowered in _TRUE | _FALSE:
                return lowered in _TRUE
            self.note("Answer y or n.")
            return self._ask_one(engine, question)
        return reply

    def run_flow(self, engine: FlowEngine) -> dict[str, Any]:
        """Ask every relevant question and return the answers.

        Raises:
            Cancelled: When the operator quits, or an unattended run has no
                usable answer for a question.
        """
        for key, error in engine.preset_errors.items():
            self.status("error", f"--{key.replace('_', '-')}: {error}")
            if self.assume_yes:
                raise Cancelled
        while (question := engine.current()) is not None:
            answered, total = engine.progress()
            if not self.assume_yes:
                self.write()
                self.heading(question.step, answered + 1, total)
            value = self._ask_one(engine, question)
            if value is _BACK:
                if not engine.back():
                    self.note("This is the first question.")
                continue
            refused = engine.answer(value)
            if refused:
                self.status("error", refused)
                if self.assume_yes:
                    raise Cancelled
        return dict(engine.answers)


_BACK: Any = object()
