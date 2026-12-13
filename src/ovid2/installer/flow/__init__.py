"""The installer's question flow, independent of any user interface.

:mod:`~ovid2.installer.flow.questions` is the declarative catalogue;
:mod:`~ovid2.installer.flow.engine` walks it. Both are pure (no I/O), so the
line-mode installer, the full-screen one and the tests drive the same flow.
"""

from __future__ import annotations

from ovid2.installer.flow.engine import FlowEngine
from ovid2.installer.flow.questions import QUESTIONS, Question

__all__ = ["QUESTIONS", "FlowEngine", "Question"]
