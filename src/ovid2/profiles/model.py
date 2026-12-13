"""Plain data types shared by every profile module."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Severity = Literal["error", "warning", "blocker"]
ChangeOp = Literal["add", "change", "remove"]

#: Top-level sections of a profile document, in apply order.
SECTIONS: tuple[str, ...] = ("workspaces", "packs", "settings", "runtime")

#: Per-workspace resource kinds, in dependency order (addresses name
#: connections, so connections are written first).
RESOURCE_KINDS: tuple[str, ...] = ("connections", "addresses", "engines", "llms")


class ProfileError(ValueError):
    """Raised when a profile cannot be read, stored or applied."""


@dataclass(frozen=True)
class Issue:
    """One finding about a profile document.

    Attributes:
        path: Dotted path inside the document (``settings.ui.display_timezone``).
        message: What is wrong, in operator language.
        severity: ``error`` (the document is invalid), ``blocker`` (valid, but
            this installation cannot take it yet) or ``warning``.
    """

    path: str
    message: str
    severity: Severity = "error"

    def as_dict(self) -> dict[str, str]:
        """Return the JSON shape the editors consume."""
        return {"path": self.path, "message": self.message, "severity": self.severity}


@dataclass(frozen=True)
class Change:
    """One difference between the live installation and a profile.

    Attributes:
        section: ``settings`` / ``runtime`` / ``packs`` / ``workspaces``.
        path: Dotted path of the changed value.
        op: ``add``, ``change`` or ``remove``.
        before: Live value (``None`` for ``add``).
        after: Profile value (``None`` for ``remove``).
        restart: Services that must restart for the change to take effect.
    """

    section: str
    path: str
    op: ChangeOp
    before: Any = None
    after: Any = None
    restart: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable form (also the input of the preview hash)."""
        return {
            "section": self.section,
            "path": self.path,
            "op": self.op,
            "before": self.before,
            "after": self.after,
            "restart": list(self.restart),
        }


@dataclass
class ApplyResult:
    """Outcome of :func:`ovid2.profiles.apply.apply`.

    Attributes:
        applied: Whether every write succeeded.
        changes: The changes that were (or would have been) made.
        issues: Blockers / errors that stopped the apply, plus warnings.
        snapshot: Name of the automatic pre-apply snapshot profile, if taken.
        written: Human-readable list of what was written, in order.
        restart: Services that must restart.
        rolled_back: Whether a failed apply was rolled back to the snapshot.
        error: The failure message when ``applied`` is false after writes began.
    """

    applied: bool
    changes: list[Change] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    snapshot: str | None = None
    written: list[str] = field(default_factory=list)
    restart: tuple[str, ...] = ()
    rolled_back: bool = False
    error: str | None = None
