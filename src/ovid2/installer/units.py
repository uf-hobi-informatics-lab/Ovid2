"""systemd units for Ovid2, and the privileged plan of a system installation.

Two scopes:

- **system** — the packaged templates (``resources/systemd/*.service.in``):
  a service account, ``/etc/ovid2``, ``/var/lib/ovid2``, hardening. Installing
  them needs root, so the installer never does it itself: it writes a *plan* —
  a closed list of operations — shows it verbatim, and root carries it out with
  ``ovid2 install apply-system --plan FILE --sha256 HEX`` (or as the shell
  script ``--print-sudo-plan`` prints).
- **user** — units under ``~/.config/systemd/user`` for one installation
  (:class:`ovid2.installer.instance.Place`), started with ``systemctl --user``.
  No root; they survive a logout only with lingering enabled.

Pure except :func:`apply_plan` and the ``systemctl`` helpers.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

__all__ = [
    "SERVICES",
    "Op",
    "PlanError",
    "apply_plan",
    "install_user_units",
    "plan_script",
    "plan_sha256",
    "remove_user_units",
    "render_system_unit",
    "render_user_unit",
    "system_plan",
    "user_unit_name",
]

SERVICES: dict[str, tuple[str, tuple[str, ...]]] = {
    "web": ("ovid2-web.service", ("web",)),
    "worker": ("ovid2-web-worker.service", ("web-worker",)),
    "mcp": ("ovid2-mcp.service", ("mcp", "--transport", "http")),
}
"""Service → ``(system unit file, ovid2 arguments)``."""

SYSTEM_ENV: dict[str, str] = {
    "XDG_CONFIG_HOME": "/etc",
    "XDG_STATE_HOME": "/var/lib",
    "XDG_RUNTIME_DIR": "/var/run",
    "XDG_CACHE_HOME": "/var/cache",
}
"""The directories the system units run with; plan steps use the same."""

_UNIT_DIR = Path("/etc/systemd/system")
_ALLOWED_ROOTS = (
    "/etc/ovid2",
    "/var/lib/ovid2",
    "/var/log/ovid2",
    "/var/run/ovid2",
    "/var/cache/ovid2",
)
_ALLOWED_COMMANDS = (("init",), ("profile", "apply"))
_ALLOWED_SYSTEMCTL = ("daemon-reload", "enable", "restart", "start")
_BREAKGLASS = "/etc/ovid2/secrets.d/auth_breakglass.json"


class PlanError(ValueError):
    """A plan is malformed, was altered, or holds an operation that is not allowed."""


def _home_bound(path: str) -> bool:
    return path.startswith(("/home/", "/root/"))


def render_system_unit(service: str, *, user: str, ovid2_bin: str) -> str:
    """Render the system unit of ``service`` (``web``, ``worker`` or ``mcp``).

    A program that lives under ``/home`` stays visible to the unit
    (``ProtectHome=read-only`` instead of ``true``).

    Raises:
        KeyError: ``service`` is unknown.
    """
    file_name = SERVICES[service][0]
    template = (resources.files("ovid2.resources.systemd") / f"{file_name}.in").read_text("utf-8")
    text = template.replace("@USER@", user).replace("@OVID2_BIN@", ovid2_bin)
    if _home_bound(ovid2_bin):
        text = text.replace("ProtectHome=true", "ProtectHome=read-only")
    return text


def user_unit_name(service: str, name: str) -> str:
    """Return the per-user unit name of ``service`` for installation ``name``."""
    return f"ovid2-{name}-{service}.service"


def render_user_unit(
    service: str,
    *,
    name: str,
    python: str,
    env_file: Path,
    environment: Mapping[str, str],
    working_dir: Path,
) -> str:
    """Render a ``systemctl --user`` unit for one installation.

    Args:
        service: ``web``, ``worker`` or ``mcp``.
        name: Installation name (part of the unit name).
        python: Interpreter that has Ovid2 installed.
        env_file: The installation's ``web.env`` (its applied runtime settings).
        environment: Variables that select the installation (XDG directories…).
        working_dir: Working directory of the process.
    """
    argv = SERVICES[service][1]
    after = "" if service == "web" else f" {user_unit_name('web', name)}"
    lines = [
        "[Unit]",
        f"Description=Ovid2 {service} ({name})",
        f"After=network-online.target{after}",
        "",
        "[Service]",
        "Type=simple",
        "Environment=PYTHONUNBUFFERED=1",
        *[f"Environment={key}={shlex.quote(value)}" for key, value in sorted(environment.items())],
        f"EnvironmentFile=-{env_file}",
        f"WorkingDirectory={working_dir}",
        f"ExecStart={python} -m ovid2.cli {' '.join(argv)}",
        "Restart=on-failure",
        "RestartSec=5s",
        "KillMode=mixed",
        "TimeoutStopSec=30",
        "NoNewPrivileges=true",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The privileged plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Op:
    """One privileged operation. The set of kinds is closed.

    Attributes:
        kind: ``user`` (create a system account), ``dir`` (create a directory),
            ``file`` (write a file), ``run_as`` (run ``ovid2 <args>`` as the
            service account) or ``systemctl``.
        target: Account name, path, or empty.
        args: Command arguments (``run_as`` / ``systemctl``).
        content: File content (``file``).
        owner: Owning account (``dir`` / ``file``; empty = root).
        mode: Octal permission string (``dir`` / ``file``).
        note: What it is for, in words.
    """

    kind: str
    target: str = ""
    args: tuple[str, ...] = ()
    content: str = ""
    owner: str = ""
    mode: str = ""
    note: str = ""


@dataclass
class Plan:
    """A privileged plan: who the service runs as, with what, and the operations."""

    user: str
    ovid2_bin: str
    ops: list[Op] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON shape written to the plan file."""
        return {
            "ovid2_system_plan": 1,
            "user": self.user,
            "ovid2_bin": self.ovid2_bin,
            "ops": [asdict(op) for op in self.ops],
        }


def system_plan(
    *,
    user: str,
    ovid2_bin: str,
    services: tuple[str, ...],
    profile_name: str,
    profile_yaml: str,
    env_text: str,
) -> Plan:
    """Build the plan of a system installation.

    Args:
        user: Service account the units run as (created when missing).
        ovid2_bin: Absolute path of the ``ovid2`` program the units start.
        services: Services to install and start (``web``, ``worker``, ``mcp``).
        profile_name: Name of the settings profile to apply.
        profile_yaml: The profile (never holds a secret value).
        env_text: Content of ``/etc/ovid2/web.env`` (the profile's runtime block).
    """
    plan = Plan(user=user, ovid2_bin=ovid2_bin)
    add = plan.ops.append
    add(Op("user", user, note="the service account; no login shell, no password"))
    add(Op("dir", "/etc/ovid2", owner=user, mode="0750", note="configuration"))
    add(Op("dir", "/etc/ovid2/profiles", owner=user, mode="0750", note="settings profiles"))
    add(Op("dir", "/var/lib/ovid2", owner=user, mode="0750", note="state"))
    add(Op("dir", "/var/log/ovid2", owner=user, mode="0750", note="logs"))
    add(Op("dir", "/var/cache/ovid2", owner=user, mode="0750", note="cache"))
    add(Op("dir", "/var/run/ovid2", owner=user, mode="0750", note="runtime files"))
    add(
        Op(
            "file",
            "/etc/tmpfiles.d/ovid2.conf",
            content=f"d /var/run/ovid2 0750 {user} {user} - -\n",
            mode="0644",
            note="re-create the runtime directory at boot",
        )
    )
    add(Op("file", "/etc/ovid2/web.env", content=env_text, owner=user, mode="0644",
           note="runtime settings read by the units"))  # fmt: skip
    add(Op("file", f"/etc/ovid2/profiles/{profile_name}.yaml", content=profile_yaml, owner=user,
           mode="0644", note="the settings profile"))  # fmt: skip
    add(Op("run_as", user, args=("init",),
           note="create the configuration and the first administrator (password shown once)"))  # fmt: skip
    add(Op("run_as", user, args=("profile", "apply", profile_name, "--yes"),
           note="apply the settings profile"))  # fmt: skip
    for service in services:
        unit = SERVICES[service][0]
        add(Op("file", str(_UNIT_DIR / unit), mode="0644", note=f"the {service} unit",
               content=render_system_unit(service, user=user, ovid2_bin=ovid2_bin)))  # fmt: skip
    units = tuple(SERVICES[service][0] for service in services)
    add(Op("systemctl", args=("daemon-reload",)))
    add(Op("systemctl", args=("enable", *units), note="start at boot"))
    add(Op("systemctl", args=("restart", *units), note="start now"))
    return plan


def plan_sha256(plan: Plan | Mapping[str, Any]) -> str:
    """Return the digest that pins a plan's exact content."""
    doc = plan.as_dict() if isinstance(plan, Plan) else dict(plan)
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode("utf-8")).hexdigest()


def _check_path(path: str) -> None:
    resolved = os.path.normpath(path)
    allowed = (
        any(resolved == root or resolved.startswith(root + "/") for root in _ALLOWED_ROOTS)
        or resolved == "/etc/tmpfiles.d/ovid2.conf"
        or (resolved.startswith(str(_UNIT_DIR) + "/ovid2-") and resolved.endswith(".service"))
    )
    if not allowed or resolved != path:
        raise PlanError(f"The plan writes outside Ovid2's own paths: {path}")


def validate_plan(doc: Mapping[str, Any]) -> Plan:
    """Check a loaded plan against the closed operation list and path allow-list.

    Raises:
        PlanError: When anything in it is not allowed.
    """
    if doc.get("ovid2_system_plan") != 1:
        raise PlanError("Not an Ovid2 system plan.")
    user, binary = str(doc.get("user") or ""), str(doc.get("ovid2_bin") or "")
    if not user.replace("-", "").replace("_", "").isalnum() or user == "root":
        raise PlanError(f"Not a usable service account name: {user!r}")
    if not os.path.isabs(binary):
        raise PlanError("ovid2_bin must be an absolute path.")
    plan = Plan(user=user, ovid2_bin=binary)
    for raw in doc.get("ops") or []:
        op = Op(**{**raw, "args": tuple(raw.get("args") or ())})
        if op.kind == "user":
            if op.target != user:
                raise PlanError("The plan creates an account other than the service account.")
        elif op.kind in {"dir", "file"}:
            _check_path(op.target)
            if op.owner not in {"", user} or not (op.mode.isdigit() and len(op.mode) == 4):
                raise PlanError(f"Bad owner or mode for {op.target}")
        elif op.kind == "run_as":
            if op.target != user or not any(op.args[: len(c)] == c for c in _ALLOWED_COMMANDS):
                raise PlanError(f"The plan runs a command that is not allowed: {op.args}")
        elif op.kind == "systemctl":
            units_ok = all(a.startswith("ovid2-") and a.endswith(".service") for a in op.args[1:])
            if not op.args or op.args[0] not in _ALLOWED_SYSTEMCTL or not units_ok:
                raise PlanError(f"The plan runs a systemctl command that is not allowed: {op.args}")
        else:
            raise PlanError(f"Unknown operation: {op.kind}")
        plan.ops.append(op)
    return plan


def _run_as_argv(plan: Plan, op: Op) -> list[str]:
    env = [f"{key}={value}" for key, value in SYSTEM_ENV.items()]
    return ["runuser", "-u", plan.user, "--", "env", *env, plan.ovid2_bin, *op.args]


def plan_script(plan: Plan) -> str:
    """Return the plan as a shell script an administrator can read and run."""
    out = ["#!/bin/sh", "# Ovid2 system installation — run as root.", "set -eu", ""]
    for op in plan.ops:
        if op.note:
            out.append(f"# {op.note}")
        if op.kind == "user":
            out.append(
                f"id -u {op.target} >/dev/null 2>&1 || "
                f"useradd --system --user-group --no-create-home --shell /usr/sbin/nologin {op.target}"
            )
        elif op.kind == "dir":
            out.append(f"install -d -m {op.mode} -o {op.owner or 'root'} "
                       f"-g {op.owner or 'root'} {shlex.quote(op.target)}")  # fmt: skip
        elif op.kind == "file":
            out.append(f"install -m {op.mode} -o {op.owner or 'root'} -g {op.owner or 'root'} "
                       f"-D /dev/stdin {shlex.quote(op.target)} <<'OVID2_EOF'")  # fmt: skip
            out.append(op.content.rstrip("\n"))
            out.append("OVID2_EOF")
        elif op.kind == "run_as":
            out.append(" ".join(shlex.quote(part) for part in _run_as_argv(plan, op)))
        elif op.kind == "systemctl":
            out.append("systemctl " + " ".join(op.args))
        out.append("")
    return "\n".join(out)


def _run(argv: list[str]) -> str:
    """Run a command built from a validated plan; raise :class:`PlanError` on failure."""
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise PlanError(f"{' '.join(argv)} failed:\n{done.stdout}{done.stderr}".strip())
    return done.stdout


def _owner_ids(owner: str) -> tuple[int, int]:
    import pwd

    if not owner:
        return 0, 0
    entry = pwd.getpwnam(owner)
    return entry.pw_uid, entry.pw_gid


def _apply_user(op: Op) -> str:
    import pwd

    try:
        pwd.getpwnam(op.target)
    except KeyError:
        _run(["useradd", "--system", "--user-group", "--no-create-home",
              "--shell", "/usr/sbin/nologin", op.target])  # fmt: skip
        return f"created account {op.target}"
    return f"account {op.target} exists"


def _apply_dir(op: Op) -> str:
    os.makedirs(op.target, exist_ok=True)
    os.chown(op.target, *_owner_ids(op.owner))
    os.chmod(op.target, int(op.mode, 8))
    return f"directory {op.target}"


def _apply_file(op: Op) -> str:
    os.makedirs(os.path.dirname(op.target), mode=0o755, exist_ok=True)
    tmp = f"{op.target}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(op.content)
    os.chown(tmp, *_owner_ids(op.owner))
    os.chmod(tmp, int(op.mode, 8))
    os.replace(tmp, op.target)
    return f"wrote {op.target}"


def _apply_run_as(plan: Plan, op: Op) -> list[str]:
    """Run ``ovid2 <args>`` as the service account.

    ``init`` on an installation with no administrator gets a generated
    first-admin password through a 0600 hand-off file, deleted straight after.
    """
    import secrets

    argv = _run_as_argv(plan, op)
    password, handoff = "", Path("/var/run/ovid2/first-admin")
    if op.args[:1] == ("init",) and not os.path.exists(_BREAKGLASS):
        password = secrets.token_urlsafe(18)
        fd = os.open(handoff, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(password + "\n")
        os.chown(handoff, *_owner_ids(plan.user))
        at = argv.index("env") + 1
        argv[at:at] = [f"OVID2_BREAKGLASS_PASSWORD_FILE={handoff}"]
    try:
        out = _run(argv)
    finally:
        if password:
            handoff.unlink(missing_ok=True)
    lines = [f"ran ovid2 {' '.join(op.args)}"]
    if password and "set break-glass admin password" in out:
        lines.append(f"FIRST-ADMIN PASSWORD (shown once, stored nowhere): {password}")
    return lines


def apply_plan(plan: Plan, *, dry_run: bool = False) -> list[str]:
    """Carry out a validated plan. Must run as root unless ``dry_run``.

    Returns:
        One line per operation, fit to print. The line after ``ovid2 init``
        carries the generated first-admin password, which is stored nowhere.

    Raises:
        PlanError: When not root, or an operation fails.
    """
    if not dry_run and os.geteuid() != 0:
        raise PlanError("Applying a system plan needs root: run it with sudo.")
    report: list[str] = []
    for op in plan.ops:
        label = f"{op.kind} {op.target} {' '.join(op.args)}".strip()
        if dry_run:
            report.append(f"would: {label}")
            continue
        try:
            if op.kind == "user":
                report.append(_apply_user(op))
            elif op.kind == "dir":
                report.append(_apply_dir(op))
            elif op.kind == "file":
                report.append(_apply_file(op))
            elif op.kind == "run_as":
                report.extend(_apply_run_as(plan, op))
            elif op.kind == "systemctl":
                _run(["systemctl", *op.args])
                report.append(f"systemctl {' '.join(op.args)}")
        except OSError as exc:
            raise PlanError(f"{label} failed: {exc}") from exc
    return report


# ---------------------------------------------------------------------------
# systemctl --user
# ---------------------------------------------------------------------------


def user_unit_dir() -> Path:
    """Return the directory of per-user units."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user"


def systemctl_user(*args: str) -> subprocess.CompletedProcess[str]:
    """Run ``systemctl --user <args>`` and return the finished process."""
    return subprocess.run(
        ["systemctl", "--user", *args], capture_output=True, text=True, check=False
    )


def install_user_units(place: Any, services: tuple[str, ...] = ("web", "worker")) -> list[str]:
    """Write, enable and start the per-user units of ``place``.

    Args:
        place: An :class:`ovid2.installer.instance.Place`.
        services: Which services.

    Returns:
        The unit names, in start order.

    Raises:
        PlanError: When ``systemctl --user`` is not usable or a unit fails to start.
    """
    import sys

    if systemctl_user("show-environment").returncode != 0:
        raise PlanError("`systemctl --user` is not available in this session.")
    folder = user_unit_dir()
    folder.mkdir(parents=True, exist_ok=True)
    base = place.base_env()
    keep = {key: value for key, value in base.items() if key.startswith(("XDG_", "OVID2_"))}
    if place.root is None:
        keep = {key: value for key, value in keep.items() if key.startswith("OVID2_")}
    names = []
    for service in services:
        unit = user_unit_name(service, place.name)
        (folder / unit).write_text(
            render_user_unit(
                service,
                name=place.name,
                python=sys.executable,
                env_file=place.config_dir / "web.env",
                environment=keep,
                working_dir=place.cwd,
            ),
            encoding="utf-8",
        )
        names.append(unit)
    for args in (("daemon-reload",), ("enable", *names), ("restart", *names)):
        done = systemctl_user(*args)
        if done.returncode != 0:
            raise PlanError(f"systemctl --user {' '.join(args)} failed: {done.stderr.strip()}")
    return names


def remove_user_units(name: str, services: tuple[str, ...] = ("web", "worker")) -> list[str]:
    """Stop, disable and delete the per-user units of installation ``name``."""
    names = [user_unit_name(service, name) for service in services]
    present = [unit for unit in names if (user_unit_dir() / unit).is_file()]
    if present:
        systemctl_user("disable", "--now", *present)
        for unit in present:
            (user_unit_dir() / unit).unlink(missing_ok=True)
        systemctl_user("daemon-reload")
    return present


def user_units_active(name: str, services: tuple[str, ...] = ("web", "worker")) -> dict[str, str]:
    """Return ``{service: state}`` (``active``, ``inactive``, ``failed`` …) of the units."""
    return {
        service: systemctl_user("is-active", user_unit_name(service, name)).stdout.strip() or "?"
        for service in services
        if (user_unit_dir() / user_unit_name(service, name)).is_file()
    }
