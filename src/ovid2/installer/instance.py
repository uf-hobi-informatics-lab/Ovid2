"""A single-user installation: where it lives, how it is set up, started and stopped.

The quick test (:mod:`ovid2.installer.trial`) always lives in a folder of its
own and always runs the sample data in-process. A single-user installation is
the real thing: it lives either in the account's standard directories or in a
folder of its own, binds where the operator chose, and runs jobs in-process or
in containers. Both share the process primitives of :mod:`ovid2.cli.dev`.

A :class:`Place` answers "which installation": every function takes one. Its
runtime settings come from the settings profile that was applied to it — the
managed block of its ``web.env`` — so ``ovid2 launch`` starts exactly what the
profile describes.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import socket
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ovid2.cli import dev
from ovid2.installer import samples
from ovid2.installer.trial import run_cli

__all__ = [
    "ENGINE",
    "InstanceError",
    "InstanceStatus",
    "Place",
    "build_profile",
    "configure",
    "port_is_free",
    "provision",
    "start",
    "status",
    "stop",
]

ENGINE = "duckdb"
LOOPBACK = "127.0.0.1"
_PASSWORD_FILE = "first-admin"  # noqa: S105 — a file name
_PROCESSES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("web", ("web",)),
    ("worker", ("web-worker",)),
)
_SERVICES = tuple(name for name, _argv in _PROCESSES)


class InstanceError(RuntimeError):
    """A step failed; the message is fit to show."""


@dataclass(frozen=True)
class Place:
    """Which installation.

    Attributes:
        name: Its name (also the name of its settings profile).
        root: Its folder, or ``None`` for the account's standard directories.
    """

    name: str
    root: Path | None = None

    @property
    def label(self) -> str:
        """Where it lives, in words."""
        return str(self.root) if self.root is not None else "your account"

    def base_env(self) -> dict[str, str]:
        """Return the environment that selects this installation (no runtime settings)."""
        if self.root is None:
            env = dict(os.environ)
            if env.get("OVID2_DEPLOYMENT") == "dev":
                del env["OVID2_DEPLOYMENT"]  # an installed Ovid2 is never a dev instance
            return env
        env = dev.instance_env(
            self.root,
            name=self.name,
            host=LOOPBACK,
            port=0,
            mcp_port=0,
            image=os.environ.get("OVID2_DOCKER_IMAGE", "ovid2:latest"),
            deployment="user",
        )
        for variable in ("OVID2_WEB_BIND", "OVID2_MCP_BIND", "OVID2_WEB_URL"):
            env.pop(variable, None)  # these come from the applied profile
        return env

    def _dir(self, kind: str) -> Path:
        if self.root is not None:
            return self.root / kind / "ovid2"
        from ovid2.config import paths

        return Path({"config": paths.config_dir, "state": paths.state_dir}[kind]())

    @property
    def config_dir(self) -> Path:
        """Its configuration directory."""
        return self._dir("config")

    @property
    def state_dir(self) -> Path:
        """Its state directory."""
        return self._dir("state")

    @property
    def control_dir(self) -> Path:
        """Where its process record and logs are kept."""
        return self.root if self.root is not None else self.state_dir / "install"

    @property
    def cwd(self) -> Path:
        """Working directory of its processes."""
        return self.root if self.root is not None else Path.home()

    def env(self) -> dict[str, str]:
        """Return the full environment: the place plus its applied runtime settings."""
        from ovid2.profiles import envfile

        env = self.base_env()
        env_file = self.config_dir / "web.env"
        if env_file.is_file():
            env.update(envfile.parse_env(env_file.read_text(encoding="utf-8")))
        return env

    @property
    def exists(self) -> bool:
        """Whether an installation has been set up here."""
        return (self.config_dir / "settings.json").is_file() or (
            self.config_dir / "secrets.d"
        ).is_dir()


@dataclass
class InstanceStatus:
    """What is known about one installation.

    Attributes:
        place: Which installation.
        bind: ``host:port`` its panel listens on (empty when never configured).
        url: Address to open.
        pids: Running processes, ``{process: pid}``.
        exists: Whether it has been set up.
    """

    place: Place
    bind: str = ""
    url: str = ""
    pids: dict[str, int] = field(default_factory=dict)
    exists: bool = False

    @property
    def running(self) -> bool:
        """Whether the panel process is alive."""
        return "web" in self.pids


def port_is_free(host: str, port: int) -> bool:
    """Tell whether ``host:port`` can be bound right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def build_profile(place: Place, answers: Mapping[str, Any]) -> dict[str, Any]:
    """Return the settings profile the installer's answers describe.

    ``settings.auth`` is left out on purpose: applying keeps sign-in exactly
    as the installation has it (on, by default).
    """
    host = LOOPBACK if answers.get("exposure", "local") == "local" else "0.0.0.0"  # noqa: S104
    port = int(str(answers.get("port", "8088")))
    shown = LOOPBACK if host == LOOPBACK else socket.getfqdn()
    in_process = answers.get("execution", "inprocess") == "inprocess"
    with_samples = in_process and answers.get("samples", True) is not False
    runtime: dict[str, Any] = {
        "web": {"bind": f"{host}:{port}", "public_url": f"http://{shown}:{port}"},
        "execution_mode": "inprocess" if in_process else "container",
    }
    resources: dict[str, Any] = {"engines": {ENGINE: {"type": "duckdb", "args": {}}}}
    if with_samples:
        layout = samples.SampleLayout(place.state_dir / "samples")
        runtime["paths"] = {"pipeline_packages_dir": str(layout.packages)}
        resources.update(samples.sample_resources(layout))
    packs = [item.strip() for item in str(answers.get("packs") or "").split(",") if item.strip()]
    install: dict[str, Any] = {"deployment": "user"}
    if place.root is not None:
        install["prefix"] = str(place.root)
    return {
        "ovid2_profile": 1,
        "name": place.name,
        "description": "Single-user installation, written by the installer.",
        "install": install,
        "runtime": runtime,
        "settings": {"defaults": {"engine": ENGINE}},
        "packs": {"enabled": packs},
        "workspaces": {"default": resources},
    }


def provision(place: Place) -> str | None:
    """Create the installation's directories and its first administrator.

    Returns:
        The generated first-admin password when one was created now, ``None``
        when an administrator already existed (a password is never stored).

    Raises:
        InstanceError: When ``ovid2 init`` fails.
    """
    if place.root is not None:
        place.root.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(place.root, 0o700)
        for sub in ("config", "state", "cache", "data", "run", "logs"):
            (place.root / sub).mkdir(exist_ok=True)
    place.control_dir.mkdir(parents=True, exist_ok=True)
    env = place.base_env()
    if (place.config_dir / "secrets.d" / "auth_breakglass.json").is_file():
        done = run_cli(env, place.cwd, "init")
        if done.returncode != 0:
            raise InstanceError(f"ovid2 init failed:\n{done.stdout}{done.stderr}")
        return None
    password = secrets.token_urlsafe(18)
    handoff = place.control_dir / _PASSWORD_FILE
    fd = os.open(handoff, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(password + "\n")
    try:
        done = run_cli({**env, "OVID2_BREAKGLASS_PASSWORD_FILE": str(handoff)}, place.cwd, "init")
    finally:
        handoff.unlink(missing_ok=True)
    if done.returncode != 0:
        raise InstanceError(f"ovid2 init failed:\n{done.stdout}{done.stderr}")
    if place.root is not None and not (place.config_dir / "settings.json").exists():
        payload = {"auth": {"cookie_name": dev.cookie_name(place.name)}}
        (place.config_dir / "settings.json").write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
    return password if "set break-glass admin password" in done.stdout else None


def configure(place: Place, profile: Mapping[str, Any]) -> list[str]:
    """Install the sample bundle when the profile uses it, then apply the profile.

    Returns:
        The lines ``ovid2 profile apply`` printed.

    Raises:
        InstanceError: When the profile is refused.
    """
    from ovid2.profiles import yamlio

    wants_samples = bool(
        ((profile.get("runtime") or {}).get("paths") or {}).get("pipeline_packages_dir")
    )
    if wants_samples:
        samples.install_samples(place.state_dir / "samples")
    env = place.base_env()
    folder = Path(env.get("OVID2_PROFILES_DIR") or place.config_dir / "profiles")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{place.name}.yaml").write_text(yamlio.dump(dict(profile)), encoding="utf-8")
    done = run_cli(env, place.cwd, "profile", "apply", place.name, "--yes")
    if done.returncode != 0:
        raise InstanceError(f"The settings profile was refused:\n{done.stdout}{done.stderr}")
    return done.stdout.splitlines()


def _bind(place: Place) -> str:
    return place.env().get("OVID2_WEB_BIND", "")


def status(place: Place) -> InstanceStatus:
    """Return the state of the installation at ``place``."""
    meta = dev.read_meta(place.control_dir)
    env = place.env()
    return InstanceStatus(
        place=place,
        bind=env.get("OVID2_WEB_BIND", ""),
        url=env.get("OVID2_WEB_URL", ""),
        pids=dev.running_pids(meta),
        exists=place.exists,
    )


def start(
    place: Place, *, services: tuple[str, ...] = _SERVICES, timeout: float = 60.0
) -> InstanceStatus:
    """Start the panel and the worker and wait for the panel to answer.

    Raises:
        InstanceError: When nothing was configured, the port is taken, the bind
            would expose a panel without sign-in, or the panel does not come up.
    """
    env = place.env()
    bind = env.get("OVID2_WEB_BIND", "")
    host, _, port_text = bind.rpartition(":")
    if not host or not port_text.isdigit():
        raise InstanceError(
            f"No settings profile has been applied to {place.label} yet. Run `ovid2 install`."
        )
    port = int(port_text)
    current = status(place)
    if current.running:
        return current
    if not port_is_free(host, port):
        raise InstanceError(f"{bind} is already in use. Pick another port (runtime.web.bind).")
    logs = place.control_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    py = [sys.executable, "-m", "ovid2.cli"]
    pids = {
        process: dev._spawn(
            [*py, *argv, *(["--bind", bind] if process == "web" else [])],
            root=place.cwd,
            env=env,
            log=logs / f"{process}.log",
        )
        for process, argv in _PROCESSES
        if process in services
    }
    dev.write_meta(
        place.control_dir,
        {
            "name": place.name,
            "deployment": "user",
            "host": host,
            "port": port,
            "python": sys.executable,
            "pids": pids,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    )
    probe_host = LOOPBACK if host in {"0.0.0.0", ""} else host  # noqa: S104
    if "web" in pids and not dev._wait_listening(probe_host, port, pids["web"], timeout):
        tail = dev._tail(logs / "web.log")
        dev._stop_pids(pids, timeout=10)
        raise InstanceError(f"The panel did not start. Last log lines:\n{tail}")
    return status(place)


def stop(place: Place) -> InstanceStatus:
    """Stop the installation's processes (its files are left alone)."""
    meta = dev.read_meta(place.control_dir)
    live = dev.running_pids(meta)
    if live:
        dev._stop_pids(live)
    if meta:
        meta["pids"] = {}
        dev.write_meta(place.control_dir, meta)
    return status(place)
