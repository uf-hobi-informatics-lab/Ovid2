"""Preview and apply a profile onto the live installation.

An apply is *validate everything, then write in dependency order*: nothing is
written while any error or blocker stands. It is **not** atomic across files —
each store has its own writer — so a snapshot of the live state is saved as an
automatic profile first, and re-applied if a write fails part-way.

The writes themselves go through a :class:`ProfileWriters` implementation the
caller supplies (``ovid2.web.services.profiles_svc.SvcWriters``), which
delegates to the stores' own validating, auditing writers. This module never
writes a resource file itself.
"""

from __future__ import annotations

import fcntl
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Protocol

from ovid2 import workspaces
from ovid2.profiles import capture as _capture
from ovid2.profiles import checks, store
from ovid2.profiles.diff import diff, effective_settings, restart_needed
from ovid2.profiles.model import RESOURCE_KINDS, ApplyResult, Change, Issue
from ovid2.profiles.schema import validate_doc


class ProfileWriters(Protocol):
    """How an apply reaches the live stores."""

    def write_resource(self, kind: str, name: str, body: dict[str, Any], *, actor: str) -> None:
        """Create or update one resource of the active workspace."""

    def write_packs(self, enabled: list[str], *, actor: str) -> None:
        """Replace the enabled-pack list."""

    def write_settings(self, settings: dict[str, Any], *, actor: str) -> None:
        """Replace the global settings."""

    def write_runtime(self, runtime: dict[str, Any], *, actor: str) -> None:
        """Write the runtime settings to the environment file."""

    def audit(self, action: str, detail: dict[str, Any], *, actor: str) -> None:
        """Record one audit row."""


@dataclass
class Preview:
    """What applying a profile would do.

    Attributes:
        changes: The differences an apply would write.
        issues: Every finding (errors, blockers, warnings).
        requires_auth_confirm: Whether sign-in would be switched off.
        sha: Identity of this preview; an apply refuses a stale one.
        live: The captured live state the preview was computed against.
    """

    changes: list[Change] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    requires_auth_confirm: bool = False
    sha: str = ""
    live: dict[str, Any] = field(default_factory=dict)

    @property
    def blocking(self) -> list[Issue]:
        """Issues that stop an apply."""
        return checks.blocking(self.issues)


def _workspace_slugs(doc: dict[str, Any]) -> list[str]:
    slugs = list((doc.get("workspaces") or {}).keys())
    known = {workspaces.DEFAULT_WORKSPACE, *workspaces.list_workspace_dirs()}
    return [s for s in slugs if s in known] or [workspaces.active_workspace()]


ResourceCheck = Callable[[str, str, dict[str, Any]], list[Issue]]


def preview(
    doc: Any, *, known_secret_names: set[str], resource_check: ResourceCheck | None = None
) -> Preview:
    """Validate ``doc`` and compute what applying it would change. Never writes.

    Args:
        doc: The parsed profile.
        known_secret_names: Stems of the secrets files the caller can see.
        resource_check: Optional per-resource validator
            (``SvcWriters.check_resource``) run on every listed resource.
    """
    issues = validate_doc(doc)
    if issues or not isinstance(doc, dict):
        return Preview(issues=issues)
    live = _capture.capture(workspace_slugs=_workspace_slugs(doc))
    issues = checks.semantic_checks(doc, live=live, known_secret_names=known_secret_names)
    if resource_check is not None:
        for slug, kinds in (doc.get("workspaces") or {}).items():
            for kind in RESOURCE_KINDS:
                for res_name, body in ((kinds or {}).get(kind) or {}).items():
                    for found in resource_check(kind, res_name, body or {}):
                        issues.append(
                            Issue(f"workspaces.{slug}.{found.path}", found.message, found.severity)
                        )
    changes = diff(live, doc)
    return Preview(
        changes=changes,
        issues=issues,
        requires_auth_confirm=checks.auth_turns_off(live, doc),
        sha=store.sha256_doc([c.as_dict() for c in changes]),
        live=live,
    )


def _write_all(
    doc: dict[str, Any],
    live: dict[str, Any],
    changes: list[Change],
    writers: ProfileWriters,
    actor: str,
    log: Callable[[str], None],
) -> None:
    touched = {c.path for c in changes}
    for slug, kinds in (doc.get("workspaces") or {}).items():
        with workspaces.use_workspace(slug):
            for kind in RESOURCE_KINDS:
                for name, body in ((kinds or {}).get(kind) or {}).items():
                    if f"workspaces.{slug}.{kind}.{name}" in touched:
                        writers.write_resource(kind, name, body, actor=actor)
                        log(f"{kind[:-1] if kind != 'addresses' else 'address'} {slug}/{name}")
    sections = {c.section for c in changes}
    if "packs" in sections:
        writers.write_packs(list((doc.get("packs") or {}).get("enabled") or []), actor=actor)
        log("packs.yaml")
    if "settings" in sections:
        writers.write_settings(effective_settings(live, doc), actor=actor)
        log("settings.json")
    if "runtime" in sections:
        writers.write_runtime(doc.get("runtime") or {}, actor=actor)
        log("environment file")


def apply(
    name: str,
    doc: Any,
    *,
    writers: ProfileWriters,
    known_secret_names: set[str],
    actor: str,
    confirm_auth_off: bool = False,
    expected_preview_sha: str | None = None,
) -> ApplyResult:
    """Apply a profile.

    Args:
        name: The profile's name (recorded as active).
        doc: The parsed profile document.
        writers: How to reach the live stores.
        known_secret_names: Stems of the secrets files the caller can see.
        actor: Who is applying (audit).
        confirm_auth_off: Explicit confirmation that sign-in may be switched off.
        expected_preview_sha: The ``sha`` of the preview the operator saw; the
            apply is refused when the live state has changed since.

    Returns:
        An :class:`ApplyResult`; ``applied`` is false when nothing was written
        (issues) or a write failed (``error``, ``rolled_back``).
    """
    store.validate_name(name)
    root = store.profiles_dir()
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".apply.lock").open("w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pre = preview(
            doc,
            known_secret_names=known_secret_names,
            resource_check=getattr(writers, "check_resource", None),
        )
        issues = list(pre.issues)
        if pre.requires_auth_confirm and not confirm_auth_off:
            issues.append(
                Issue(
                    "settings.auth.enabled",
                    "This profile switches sign-in off. Confirm that explicitly to apply it.",
                    "blocker",
                )
            )
        if expected_preview_sha is not None and expected_preview_sha != pre.sha:
            issues.append(
                Issue(
                    "<root>",
                    "The installation changed since this preview was made. Preview again.",
                    "blocker",
                )
            )
        if checks.blocking(issues):
            return ApplyResult(applied=False, changes=pre.changes, issues=issues)

        result = ApplyResult(
            applied=False,
            changes=pre.changes,
            issues=issues,
            restart=restart_needed(pre.changes),
        )
        if pre.changes:
            result.snapshot = store.write_snapshot(name, pre.live)
            try:
                _write_all(doc, pre.live, pre.changes, writers, actor, result.written.append)
            except Exception as exc:
                result.error = f"{type(exc).__name__}: {exc}"
                back = diff(_capture.capture(workspace_slugs=_workspace_slugs(doc)), pre.live)
                with suppress(Exception):
                    _write_all(pre.live, pre.live, back, writers, actor, lambda _m: None)
                    result.rolled_back = True
                with suppress(Exception):
                    writers.audit(
                        "profile.apply_failed",
                        {"profile": name, "error": result.error, "rolled_back": result.rolled_back},
                        actor=actor,
                    )
                return result
        after = _capture.capture(workspace_slugs=_workspace_slugs(doc))
        store.set_active(
            name,
            doc_sha256=store.sha256_doc(doc),
            live_sha256=store.sha256_doc(after),
            actor=actor,
        )
        writers.audit(
            "profile.applied",
            {
                "profile": name,
                "changes": len(pre.changes),
                "snapshot": result.snapshot,
                "before_hash": store.sha256_doc(pre.live),
                "after_hash": store.sha256_doc(after),
            },
            actor=actor,
        )
        result.applied = True
        return result


def drifted() -> bool | None:
    """Return whether the installation changed since the active profile was applied.

    ``None`` when no profile is active.
    """
    active = store.get_active()
    if active is None:
        return None
    doc = None
    with suppress(Exception):
        doc = store.read_profile(active.name).doc
    slugs = _workspace_slugs(doc) if isinstance(doc, dict) else None
    return store.sha256_doc(_capture.capture(workspace_slugs=slugs)) != active.live_sha256
