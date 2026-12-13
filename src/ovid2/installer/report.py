"""The system report: one grouped picture of an installation.

``ovid2 doctor --full`` (and the installer's last screen). It extends the
basic doctor checks with what an operator asks after installing: is the panel
answering, is sign-in on, which engines and storage are defined, which
settings profile is active, and how the last true test went.

Called the *system check* / *system report* everywhere — "health check" in
Ovid2 means pipeline data quality (``ovid2 health``).
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ovid2.config import paths
from ovid2.config.deployment import is_loopback_host
from ovid2.installer.doctor import CheckResult, run_all_checks

_SEVERITY = {"ok": 0, "warning": 1, "error": 2}
_DISK_WARN_GB = 2.0
_DISK_FAIL_GB = 0.2

#: Doctor checks grouped under "Layout"; the rest go under "Host".
_LAYOUT_PREFIXES = ("dir:", "secret", "configs")


@dataclass
class Section:
    """One group of checks.

    Attributes:
        title: Heading.
        checks: The findings.
    """

    title: str
    checks: list[CheckResult] = field(default_factory=list)


@dataclass
class SystemReport:
    """A whole system report.

    Attributes:
        sections: The groups, in display order.
        created_at: UTC timestamp.
    """

    sections: list[Section] = field(default_factory=list)
    created_at: str = ""

    @property
    def worst(self) -> str:
        """The highest severity present (``ok`` / ``warning`` / ``error``)."""
        found = [c.severity for s in self.sections for c in s.checks]
        return max(found, key=lambda s: _SEVERITY.get(s, 0), default="ok")

    @property
    def exit_code(self) -> int:
        """``0`` all fine, ``1`` warnings, ``2`` errors."""
        return _SEVERITY.get(self.worst, 0)

    def as_dict(self) -> dict[str, Any]:
        """Return the report as plain data."""
        return {
            "created_at": self.created_at,
            "worst": self.worst,
            "sections": [
                {"title": s.title, "checks": [asdict(c) for c in s.checks]} for s in self.sections
            ],
        }


def _check(name: str, severity: str, message: str, hint: str = "") -> CheckResult:
    return CheckResult(name=name, severity=severity, message=message, hint=hint or None)


def _runtime() -> dict[str, str]:
    """Environment-driven settings: the process environment over the env file."""
    from ovid2.profiles import envfile
    from ovid2.profiles.runtime_catalogue import to_env

    merged = to_env(envfile.read_runtime())
    merged.update({k: v for k, v in os.environ.items() if k.startswith("OVID2_")})
    return merged


def _inprocess(runtime: dict[str, str]) -> bool:
    return runtime.get("OVID2_EXECUTION_MODE", "").strip().lower() == "inprocess"


def _disk() -> CheckResult:
    target = paths.state_dir()
    probe = next((p for p in (target, *target.parents) if p.exists()), Path("/"))
    free = shutil.disk_usage(probe).free / 1024**3
    message = f"{free:.1f} GB free at {probe}"
    if free < _DISK_FAIL_GB:
        return _check("disk space", "error", message, "Free some space before running pipelines.")
    if free < _DISK_WARN_GB:
        return _check("disk space", "warning", message, "Runs and logs need room to grow.")
    return _check("disk space", "ok", message)


def _deployment_flags() -> frozenset[str]:
    """Flags of the deployment recorded in the active settings profile."""
    from ovid2.installer import deployments
    from ovid2.profiles import store

    active = store.get_active()
    if active is None:
        return frozenset()
    try:
        doc = store.read_profile(active.name).doc or {}
        return deployments.get(str((doc.get("install") or {}).get("deployment"))).flags
    except (KeyError, OSError, ValueError):
        return frozenset()


def _host_and_layout(runtime: dict[str, str]) -> tuple[Section, Section]:
    host, layout = Section("Host"), Section("Layout")
    host.checks.append(_disk())
    flags = _deployment_flags()
    not_needed: dict[str, str] = {}
    if _inprocess(runtime):
        reason = "not needed here — pipelines run in-process on DuckDB"
        not_needed.update(dict.fromkeys(("docker", "image", "pyspark", "snowflake"), reason))
    if "foreground" in flags:
        not_needed["systemd"] = "not used — this installation is started by hand"
    if "samples" in flags:
        not_needed["cdm"] = "not needed for the sample data"
    for result in run_all_checks():
        lowered = result.name.lower()
        reason = next((why for word, why in not_needed.items() if word in lowered), "")
        if reason and result.severity != "ok":
            result = _check(result.name, "ok", reason)
        (layout if lowered.startswith(_LAYOUT_PREFIXES) else host).checks.append(result)
    return host, layout


def _bind(runtime: dict[str, str]) -> tuple[str, int] | None:
    raw = runtime.get("OVID2_WEB_BIND", "").strip()
    host, _, port = raw.rpartition(":")
    return (host, int(port)) if host and port.isdigit() else None


def _services(runtime: dict[str, str]) -> Section:
    section = Section("Services")
    bind = _bind(runtime)
    if bind is None:
        section.checks.append(
            _check("web panel", "warning", "no bind address is configured (OVID2_WEB_BIND)")
        )
        return section
    host, port = bind
    try:
        with socket.create_connection((host, port), timeout=2):
            section.checks.append(_check("web panel", "ok", f"answering at http://{host}:{port}"))
    except OSError:
        section.checks.append(
            _check(
                "web panel",
                "warning",
                f"not answering at http://{host}:{port}",
                "Start it with `ovid2 web` (or the installer's launcher).",
            )
        )
    return section


def _auth_enabled() -> bool | None:
    try:
        from ovid2.web.services import settings_svc
    except ImportError:
        return None
    try:
        return bool(settings_svc.get_settings().auth.effective_enabled())
    except Exception:
        return None


def _security(runtime: dict[str, str]) -> Section:
    from ovid2.config.deployment import is_dev

    section = Section("Security")
    auth = _auth_enabled()
    bind = _bind(runtime)
    exposed = bind is not None and not is_loopback_host(bind[0])
    if auth is None:
        section.checks.append(_check("sign-in", "warning", "could not read the settings"))
    elif auth:
        section.checks.append(_check("sign-in", "ok", "on"))
    else:
        section.checks.append(
            _check(
                "sign-in",
                "error" if exposed else "warning",
                "OFF — every visitor is a full administrator",
                "Turn `auth.enabled` on in the settings." if exposed else "",
            )
        )
    if bind is not None:
        section.checks.append(
            _check(
                "network exposure",
                "ok",
                f"reachable from the network ({bind[0]})" if exposed else "this machine only",
            )
        )
    section.checks.append(
        _check(
            "deployment mode",
            "warning" if is_dev() else "ok",
            "development (relaxed defaults)" if is_dev() else "production (secure defaults)",
        )
    )
    mode = runtime.get("OVID2_SECRETS_SCOPE_MODE", "").strip() or (
        "warn" if is_dev() else "enforce"
    )
    section.checks.append(_check("secrets scope", "ok" if mode == "enforce" else "warning", mode))
    return section


def _resources() -> Section:
    from ovid2.profiles.capture import capture_resources, capture_settings

    section = Section("Engines and storage")
    live = capture_resources()
    default = str((capture_settings().get("defaults") or {}).get("engine") or "pyspark")
    engines = live.get("engines") or {}
    if engines:
        listed = ", ".join(f"{n} ({b.get('type')})" for n, b in sorted(engines.items()))
        section.checks.append(_check("engines", "ok", f"{listed}; default: {default}"))
    else:
        section.checks.append(_check("engines", "ok", f"none saved; default type: {default}"))
    connections = live.get("connections") or {}
    section.checks.append(
        _check(
            "storage accounts",
            "ok" if connections else "warning",
            ", ".join(f"{n} ({b.get('type')})" for n, b in sorted(connections.items()))
            or "none defined yet",
        )
    )
    section.checks.append(_check("addresses", "ok", f"{len(live.get('addresses') or {})} defined"))
    return section


def _profile() -> Section:
    from ovid2.profiles import apply as profile_apply
    from ovid2.profiles import store

    section = Section("Settings profile")
    active = store.get_active()
    if active is None:
        section.checks.append(_check("active profile", "ok", "none applied"))
        return section
    drifted = profile_apply.drifted()
    section.checks.append(
        _check(
            "active profile",
            "warning" if drifted else "ok",
            f"{active.name} — " + ("modified since it was applied" if drifted else "unchanged"),
            f"See `ovid2 profile diff {active.name}`." if drifted else "",
        )
    )
    return section


def _true_test(run: bool) -> Section:
    from ovid2.installer import selftest

    section = Section("True test")
    if run:
        selftest.run_selftest()
    last = selftest.last_result()
    if last is None:
        section.checks.append(
            _check("sample pipeline", "ok", "not run", "Run it any time with `ovid2 selftest`.")
        )
        return section
    path = "web panel + worker" if last.get("via") == "api" else "command line only"
    rows = ", ".join(f"{t} {n}" for t, n in (last.get("tables") or {}).items())
    section.checks.append(
        _check(
            "sample pipeline",
            "ok" if last.get("ok") else "error",
            (
                f"passed in {last.get('seconds')} s via {path} on {last.get('engine')} ({rows})"
                if last.get("ok")
                else f"FAILED via {path}: {last.get('message')}"
            )
            + f" — {last.get('finished_at')}",
        )
    )
    return section


def collect_report(*, self_test: bool = False) -> SystemReport:
    """Run every check and return the grouped report.

    Args:
        self_test: Also run the true test now (otherwise its last result is shown).
    """
    runtime = _runtime()
    true_test = _true_test(self_test)  # first: it may create the sample resources
    host, layout = _host_and_layout(runtime)
    report = SystemReport(created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    report.sections = [
        host,
        layout,
        _services(runtime),
        _security(runtime),
        _resources(),
        _profile(),
        true_test,
    ]
    return report


def format_report(report: SystemReport) -> str:
    """Render the report as plain text."""
    badge = {"ok": "ok  ", "warning": "WARN", "error": "FAIL"}
    width = max((len(c.name) for s in report.sections for c in s.checks), default=10)
    lines = [f"Ovid2 system report — {report.created_at}", ""]
    for section in report.sections:
        lines.append(section.title)
        for check in section.checks:
            lines.append(
                f"  [{badge.get(check.severity, '?   ')}] {check.name:<{width}}  {check.message}"
            )
            if check.hint and check.severity != "ok":
                lines.append(f"         {'':<{width}}  → {check.hint}")
        lines.append("")
    verdict = {
        "ok": "Everything checked is fine.",
        "warning": "Usable, with warnings.",
        "error": "There are problems to fix.",
    }[report.worst]
    lines.append(f"Result: {verdict}")
    return "\n".join(lines)


def save_report(report: SystemReport) -> Path:
    """Write the report as JSON and text under the state directory.

    Returns:
        The path of the text file.
    """
    folder = paths.state_dir() / "install"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = report.created_at.replace(":", "").replace("-", "")
    text = format_report(report) + "\n"
    data = json.dumps(report.as_dict(), indent=2) + "\n"
    for stem in (f"system-report-{stamp}", "system-report-latest"):
        (folder / f"{stem}.json").write_text(data, encoding="utf-8")
        (folder / f"{stem}.txt").write_text(text, encoding="utf-8")
    return folder / "system-report-latest.txt"
