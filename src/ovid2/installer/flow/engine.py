"""Walk the question catalogue: what to ask next, going back, the result.

Pure — no input, no output. A user interface calls :meth:`FlowEngine.current`,
shows the question, and passes the reply to :meth:`FlowEngine.answer`.
"""

from __future__ import annotations

from typing import Any

from ovid2.installer import deployments
from ovid2.installer.flow.questions import QUESTIONS, Question


class FlowEngine:
    """State of one pass through the installer's questions.

    Args:
        questions: The catalogue to walk (defaults to :data:`QUESTIONS`).
        answers: Answers known up front (flags, a loaded profile); a preset
            answer is validated like a typed one but not asked again.
    """

    def __init__(
        self,
        questions: tuple[Question, ...] = QUESTIONS,
        answers: dict[str, Any] | None = None,
    ) -> None:
        self._questions = questions
        self.answers: dict[str, Any] = {}
        self._asked: list[str] = []
        self.preset_errors: dict[str, str] = {}
        for key, value in (answers or {}).items():
            question = next((q for q in questions if q.id == key), None)
            error = (
                question.validate(value, self.answers)
                if question is not None and question.validate is not None
                else None
            )
            if error:
                self.preset_errors[key] = error
            else:
                self.answers[key] = value

    def flags(self) -> frozenset[str]:
        """Return the flags of the chosen deployment (empty before the choice)."""
        try:
            return deployments.get(str(self.answers.get("deployment"))).flags
        except KeyError:
            return frozenset()

    def relevant(self) -> list[Question]:
        """Return the questions that apply to the answers so far, in order."""
        flags = self.flags()
        return [
            q
            for q in self._questions
            if q.needs <= flags and (q.when is None or q.when(self.answers))
        ]

    def current(self) -> Question | None:
        """Return the next unanswered relevant question, or ``None`` when done."""
        for question in self.relevant():
            if question.id not in self.answers:
                return question
        return None

    def default(self, question: Question) -> Any:
        """Return the default answer of ``question``."""
        return question.default(self.answers) if question.default is not None else None

    def answer(self, value: Any) -> str | None:
        """Record the answer to the current question.

        Returns:
            An error message when the answer is refused, else ``None``.
        """
        question = self.current()
        if question is None:
            return "There is nothing left to answer."
        if question.validate is not None:
            error = question.validate(value, self.answers)
            if error:
                return error
        self.answers[question.id] = value
        self._asked.append(question.id)
        return None

    def back(self) -> bool:
        """Forget the last typed answer. Returns whether there was one."""
        if not self._asked:
            return False
        del self.answers[self._asked.pop()]
        return True

    def progress(self) -> tuple[int, int]:
        """Return ``(answered, total)`` over the relevant questions."""
        relevant = self.relevant()
        return sum(1 for q in relevant if q.id in self.answers), len(relevant)

    @property
    def done(self) -> bool:
        """Whether every relevant question is answered."""
        return self.current() is None

    def install_block(self) -> dict[str, Any]:
        """Return the ``install:`` section of the profile the answers describe."""
        block: dict[str, Any] = {}
        for question in self.relevant():
            path = question.profile_path or ""
            if path.startswith("install.") and question.id in self.answers:
                block[path.removeprefix("install.")] = self.answers[question.id]
        return block
