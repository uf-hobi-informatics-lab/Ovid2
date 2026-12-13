"""The quick-test deployment: a complete Ovid2 in one folder.

Everything lives under one root (configuration, state, logs, sample data), so
removing the folder removes the installation. Pipelines run in-process on
DuckDB — no Docker, Java or Spark — and the panel listens on this machine only.

Unlike a developer instance it runs in **production mode**: sign-in stays on,
with a generated first-admin password shown once. (A developer instance has
sign-in off, which on a shared server would make every local user an admin.)

The settings are written the same way as for any other installation: a
generated settings profile applied through :mod:`ovid2.profiles`.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ovid2.cli import dev
from ovid2.installer import samples

LOOPBACK = "127.0.0.1"
ENGINE = "trial_duckdb"
_PASSWORD_FILE = "first-admin"  # noqa: S105 — a file name
_PROCESSES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("web", ("web",)),
    ("worker", ("web-worker",)),
)


class TrialError(RuntimeError):
    """A quick-test step failed; the message is fit to show."""


@dataclass
class TrialStatus:
    """What is known about one quick-test installation.

    Attributes:
        name: Its name.
        root: Its folder.
        url: Address of the panel (empty when it never started).
        pids: Running processes, ``{process: pid}``.
        exists: Whether the folder holds an installation.
    """

    name: str
    root: Path
    url: str = ""
    pids: dict[str, int] = field(default_factory=dict)
    exists: bool = False

    @property
    def running(self) -> bool:
        """Whether the panel process is alive."""
        return "web" in self.pids


def trials_home() -> Path:
    """Return the directory holding quick-test installations.

    Not derived from ``$XDG_DATA_HOME``: inside an activated installation that
    variable points into the installation itself.
    """
    return Path.home() / ".local" / "share" / "ovid2" / "trials"


def trial_root(name: str, root: Path | None = None) -> Path:
    """Return the folder of installation ``name``."""
    return root if root is not None else trials_home() / dev.validate_name(name)


def sample_layout(root: Path) -> samples.SampleLayout:
    """Return where the sample bundle of the installation at ``root`` lives."""
    return samples.SampleLayout(root / "state" / "ovid2" / "samples")


def trial_env(root: Path, *, name: str, port: int, mcp_port: int) -> dict[str, str]:
    """Return the environment of every process of the installation at ``root``."""
    env = dev.instance_env(
        root,
        name=name,
        host=LOOPBACK,
        port=port,
        mcp_port=mcp_port,
        image="ovid2:latest",
        deployment="trial",
    )
    env["OVID2_EXECUTION_MODE"] = "inprocess"
    env["OVID2_PIPELINE_PACKAGES_DIR"] = str(sample_layout(root).packages)
    return env


def build_profile(name: str, root: Path, port: int) -> dict[str, Any]:
    """Return the settings profile of a quick-test installation."""
    resources = samples.sample_resources(sample_layout(root))
    return {
        "ovid2_profile": 1,
        "name": name,
        "description": "Quick test — in-process DuckDB with the sample data.",
        "install": {"deployment": "trial"},
        "runtime": {
            "web": {"bind": f"{LOOPBACK}:{port}", "public_url": f"http://{LOOPBACK}:{port}"},
            "execution_mode": "inprocess",
        },
        "settings": {"defaults": {"engine": ENGINE}},
        "workspaces": {
            "default": {"engines": {ENGINE: {"type": "duckdb", "args": {}}}, **resources}
        },
    }


def run_cli(
    env: Mapping[str, str], root: Path, *argv: str, timeout: int = 300
) -> subprocess.CompletedProcess[str]:
    """Run ``ovid2 <argv>`` inside the installation's environment."""
    return subprocess.run(
        [sys.executable, "-m", "ovid2.cli", *argv],
        cwd=root,
        env=dict(env),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def provision(root: Path, name: str, env: Mapping[str, str]) -> str | None:
    """Create the installation's tree on first use.

    Returns:
        The generated first-admin password when the tree was created now,
        ``None`` when it already existed (the password is never stored).

    Raises:
        TrialError: When ``ovid2 init`` fails.
    """
    root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    for sub in ("config", "state", "cache", "data", "run", "logs"):
        (root / sub).mkdir(exist_ok=True)
    if (root / "config" / "ovid2").is_dir():
        return None
    password = secrets.token_urlsafe(18)
    handoff = root / "run" / _PASSWORD_FILE
    fd = os.open(handoff, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(password + "\n")
    try:
        done = run_cli({**env, "OVID2_BREAKGLASS_PASSWORD_FILE": str(handoff)}, root, "init")
    finally:
        handoff.unlink(missing_ok=True)
    if done.returncode != 0:
        shutil.rmtree(root / "config" / "ovid2", ignore_errors=True)
        raise TrialError(f"ovid2 init failed:\n{done.stdout}{done.stderr}")
    settings = root / "config" / "ovid2" / "settings.json"
    if not settings.exists():
        payload = {"auth": {"cookie_name": dev.cookie_name(name)}}
        settings.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return password if "set break-glass admin password" in done.stdout else None


def configure(root: Path, name: str, env: Mapping[str, str], port: int) -> list[str]:
    """Install the sample bundle and apply the installation's settings profile.

    Returns:
        The lines ``ovid2 profile apply`` printed.

    Raises:
        TrialError: When the profile is refused.
    """
    from ovid2.profiles import yamlio

    samples.install_samples(sample_layout(root).root)
    profiles = root / "config" / "ovid2" / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    (profiles / f"{name}.yaml").write_text(
        yamlio.dump(build_profile(name, root, port)), encoding="utf-8"
    )
    done = run_cli(env, root, "profile", "apply", name, "--yes")
    if done.returncode != 0:
        raise TrialError(f"The settings profile was refused:\n{done.stdout}{done.stderr}")
    return done.stdout.splitlines()


def status(name: str, root: Path | None = None) -> TrialStatus:
    """Return the state of installation ``name``."""
    where = trial_root(name, root)
    meta = dev.read_meta(where)
    url = f"http://{meta['host']}:{meta['port']}" if meta.get("port") else ""
    return TrialStatus(
        name=name,
        root=where,
        url=url,
        pids=dev.running_pids(meta),
        exists=(where / "config" / "ovid2").is_dir(),
    )


def stored_env(name: str, root: Path | None = None) -> dict[str, str]:
    """Return the environment of an installation that was started before.

    Raises:
        TrialError: When the installation does not exist.
    """
    where = trial_root(name, root)
    meta = dev.read_meta(where)
    if not meta.get("port"):
        raise TrialError(f"There is no quick-test installation named '{name}' at {where}.")
    return trial_env(where, name=name, port=int(meta["port"]), mcp_port=int(meta["mcp_port"]))


def reserve(name: str, root: Path | None = None) -> tuple[dev.Lease, dict[str, str]]:
    """Reserve the installation's port and return ``(lease, environment)``.

    Raises:
        TrialError: When no port is free.
    """
    where = trial_root(name, root)
    meta = dev.read_meta(where)
    if meta.get("port") and not dev.running_pids(meta):
        dev.release_lease(int(meta["port"]))
    try:
        lease = dev.acquire_lease(
            name=f"trial-{name}", root=where, host=LOOPBACK, preferred=meta.get("port")
        )
    except (RuntimeError, ValueError) as exc:
        raise TrialError(str(exc)) from exc
    return lease, trial_env(where, name=name, port=lease.port, mcp_port=lease.mcp_port)


def start(
    name: str, lease: dev.Lease, env: Mapping[str, str], *, timeout: float = 60.0
) -> TrialStatus:
    """Start the panel and the worker and wait for the panel to answer.

    Raises:
        TrialError: When the panel does not come up.
    """
    root = Path(lease.root)
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    py = [sys.executable, "-m", "ovid2.cli"]
    pids = {
        process: dev._spawn(
            [*py, *argv, *(["--bind", f"{LOOPBACK}:{lease.port}"] if process == "web" else [])],
            root=root,
            env=env,
            log=logs / f"{process}.log",
        )
        for process, argv in _PROCESSES
    }
    lease.pids = list(pids.values())
    dev.update_lease(lease)
    dev.write_meta(
        root,
        {
            "name": name,
            "deployment": "trial",
            "host": LOOPBACK,
            "port": lease.port,
            "mcp_port": lease.mcp_port,
            "python": sys.executable,
            "pids": pids,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    )
    if not dev._wait_listening(LOOPBACK, lease.port, pids["web"], timeout):
        tail = dev._tail(logs / "web.log")
        dev._stop_pids(pids, timeout=10)
        dev.release_lease(lease.port)
        raise TrialError(f"The panel did not start. Last log lines:\n{tail}")
    return status(name, root)


def stop(name: str, root: Path | None = None, *, purge: bool = False) -> TrialStatus:
    """Stop the installation's processes; with ``purge`` delete its folder too.

    Raises:
        TrialError: When the installation does not exist.
    """
    where = trial_root(name, root)
    meta = dev.read_meta(where)
    if not meta and not where.is_dir():
        raise TrialError(f"There is no quick-test installation named '{name}' at {where}.")
    live = dev.running_pids(meta)
    if live:
        dev._stop_pids(live)
    if meta.get("port"):
        dev.release_lease(int(meta["port"]))
    if purge:
        shutil.rmtree(where, ignore_errors=True)
    elif meta:
        meta["pids"] = {}
        dev.write_meta(where, meta)
    return status(name, where)


def list_trials() -> list[TrialStatus]:
    """Return every quick-test installation under :func:`trials_home`."""
    home = trials_home()
    if not home.is_dir():
        return []
    return [status(child.name) for child in sorted(home.iterdir()) if child.is_dir()]
