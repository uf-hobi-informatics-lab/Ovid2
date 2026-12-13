"""``ovid2 dev`` — isolated per-developer Ovid2 instances on a shared host.

Several developers working on one server each need their own running
Ovid2 (web panel + job worker, optionally the MCP server) that never
touches anyone else's state. ``ovid2 dev up`` provisions one:

* **Own state tree.** Every XDG root (config, state, cache, data,
  runtime) is redirected into ``~/.local/share/ovid2-dev/<name>/`` (or
  ``$OVID2_DEV_HOME/<name>``), so ``scheduler.db``, ``settings.json``,
  ``secrets.d``, connections, engines, logs, the run work dir and the
  event archive are all private to the instance. Processes run with the
  instance root as their working directory, which neutralises the
  ``./configs`` / ``./connections`` / ``./engines`` cwd fallbacks.
* **Own ports.** A web port and the MCP port right after it are leased
  from a host-wide registry (``/var/tmp/ovid2-dev/ports`` by default,
  ``$OVID2_DEV_REGISTRY`` to override; range ``8100-8199`` by default,
  ``$OVID2_DEV_PORT_RANGE``). Leases are created with ``O_EXCL`` so two
  developers starting at the same moment can never get the same port;
  a lease whose processes are all dead is reclaimed.
* **Own Docker image tag.** ``OVID2_DOCKER_IMAGE`` defaults to
  ``ovid2:dev-<user>-<name>`` so ``ovid2 image build`` inside one dev
  instance never overwrites the shared production tag nor another
  instance's image. On first use the tag is seeded from the shared image
  with ``docker tag`` (no rebuild). An image stored in ``instance.json``
  (older instances used ``ovid2:dev-<user>``) keeps winning.
* **Own session cookie.** ``settings.auth.cookie_name`` is made unique
  per instance, since browsers do not scope cookies by port.

* **Own command (alias).** ``ovid2 dev alias <name> --set ovid2-feat``
  (or the guided ``ovid2 install``) writes a small wrapper script into
  ``~/.local/bin`` (``$OVID2_BIN_DIR``) that runs ``ovid2 dev exec <name>
  -- …`` — the ``ovid2`` CLI already pointed at that instance.

The instance runs the *current interpreter* (``sys.executable``), so a
developer's editable install — i.e. their own checkout — is the code
that runs.

Subcommands: ``up``, ``down``, ``restart``, ``ls``, ``logs``, ``env``,
``exec``, ``alias``.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import getpass
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ovid2.config.deployment import is_loopback_host

__all__ = [
    "DEFAULT_PORT_RANGE",
    "Lease",
    "acquire_lease",
    "default_host",
    "instance_env",
    "instance_root",
    "lan_host",
    "list_leases",
    "port_range",
    "registry_dir",
    "release_lease",
]

#: Default inclusive port range handed out to dev instances. Production
#: keeps its own port outside this range.
DEFAULT_PORT_RANGE: tuple[int, int] = (8100, 8199)

#: Seconds a lease without live processes is still considered "starting".
_STARTING_GRACE_S: float = 120.0

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

#: Inherited ``OVID2_*`` variables that would punch through the instance's
#: isolation (they point at someone else's state or ports). They are
#: dropped from the child environment before the instance values are set.
_LEAKY_ENV: tuple[str, ...] = (
    "OVID2_SCHEDULER_DB",
    "OVID2_SETTINGS_FILE",
    "OVID2_CONFIGS_DIR",
    "OVID2_CONNECTIONS_DIR",
    "OVID2_ROUTES_DIR",
    "OVID2_ENGINES_DIR",
    "OVID2_LLMS_DIR",
    "OVID2_TRANSFORMS_DIR",
    "OVID2_PACKS_DIR",
    "OVID2_PACKS_ENABLED",
    "OVID2_PROFILES_DIR",
    "OVID2_PIPELINES_DIR",
    "OVID2_WORKSPACE",
    "OVID2_WORKSPACE_PACKAGES_DIR",
    "OVID2_WORKFLOWS_DIR",
    "OVID2_WEB_LOG_DIR",
    "OVID2_WEB_EXPORT_DIR",
    "OVID2_REPORTS_DIR",
    "OVID2_REPORT_EXPORT_DIR",
    "OVID2_SECRETS_FILE",
    "OVID2_SECRETS_DIR",
    "OVID2_SECRETS_SCOPE_MODE",
    "OVID2_BREAKGLASS_PASSWORD_FILE",
    "OVID2_DEPLOYMENT",
    "OVID2_SEED_FILE",
    "OVID2_ARCHIVE_DIR",
    "OVID2_WORK_DIR",
    "OVID2_ACCESS_MIRROR_DIR",
    "OVID2_SPARK_LOCAL_DIR",
    "OVID2_LEGACY_SCRATCH_DIR",
    "OVID2_DUCKDB_TEMP_DIR",
    "OVID2_WEB_BIND",
    "OVID2_MCP_BIND",
    "OVID2_WEB_URL",
    "OVID2_LLM_TOOLS_API_URL",
    "OVID2_MCP_API_TOKEN",
    "OVID2_DOCKER_IMAGE",
    # Not paths, but they bind a shell to another instance's runs: an
    # inherited run id makes every run reuse the same container / network
    # names; the others redirect scratch, the MCP workspace and execution.
    "OVID2_INSTANCE_ID",
    "OVID2_DUCKDB_SCRATCH_ROOT",
    "OVID2_MCP_WORKSPACE",
    "OVID2_EXECUTION_MODE",
)

#: Web / MCP ports of a production installation (``web/settings.py``);
#: an explicit ``--port`` must never take them.
_PRODUCTION_PORTS: frozenset[int] = frozenset({8090, 8091})

#: First line after the shebang of every alias wrapper this module writes.
_ALIAS_MARKER = "# ovid2-dev-alias:"

_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

_XDG_LAYOUT: tuple[tuple[str, str], ...] = (
    ("XDG_CONFIG_HOME", "config"),
    ("XDG_STATE_HOME", "state"),
    ("XDG_CACHE_HOME", "cache"),
    ("XDG_DATA_HOME", "data"),
    ("XDG_RUNTIME_DIR", "run"),
)

_PROCESSES: tuple[str, ...] = ("web", "worker", "mcp")


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------


def current_user() -> str:
    """Return the invoking user's login name."""
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return str(os.getuid())


def _slug(value: str) -> str:
    """Return ``value`` reduced to ``[a-z0-9_.-]`` (Docker-tag / cookie safe)."""
    slug = re.sub(r"[^a-z0-9_.-]+", "-", value.lower()).strip(".-_")
    return slug or "user"


def validate_name(name: str) -> str:
    """Return ``name`` if it is a valid instance name, else raise ``ValueError``."""
    if not _NAME_RE.match(name):
        raise ValueError(
            f"invalid instance name {name!r}: use 1-32 chars of a-z, 0-9, '-', '_' "
            "starting with a letter or digit"
        )
    return name


def instances_home() -> Path:
    """Return the directory holding every dev instance of the current user.

    Deliberately *not* derived from ``$XDG_DATA_HOME``: inside an
    activated instance (``eval "$(ovid2 dev env)"``) that variable points
    into the instance itself, and instances must not nest.
    """
    override = os.environ.get("OVID2_DEV_HOME")
    if override:
        return Path(override)
    return Path.home() / ".local" / "share" / "ovid2-dev"


def instance_root(name: str) -> Path:
    """Return the root directory of instance ``name``."""
    return instances_home() / validate_name(name)


def registry_dir() -> Path:
    """Return the host-wide port-lease registry shared by all developers."""
    override = os.environ.get("OVID2_DEV_REGISTRY")
    if override:
        return Path(override)
    return Path("/var/tmp/ovid2-dev")  # noqa: S108 — shared, sticky, host-wide registry


def port_range() -> tuple[int, int]:
    """Return the inclusive ``(low, high)`` port range for dev instances.

    Read from ``$OVID2_DEV_PORT_RANGE`` (``"LOW-HIGH"``), falling back to
    :data:`DEFAULT_PORT_RANGE`.

    Raises:
        ValueError: When the env value is malformed.
    """
    raw = os.environ.get("OVID2_DEV_PORT_RANGE", "").strip()
    if not raw:
        return DEFAULT_PORT_RANGE
    low_s, sep, high_s = raw.partition("-")
    if not sep:
        raise ValueError(f"OVID2_DEV_PORT_RANGE={raw!r}: expected LOW-HIGH")
    low, high = int(low_s), int(high_s)
    if not 1024 <= low < high <= 65535:
        raise ValueError(f"OVID2_DEV_PORT_RANGE={raw!r}: need 1024 <= LOW < HIGH <= 65535")
    return low, high


def default_host() -> str:
    """Return the address dev instances bind to.

    ``$OVID2_DEV_HOST`` wins; otherwise **loopback** (``127.0.0.1``).
    Dev instances run with sign-in off, so a LAN bind would make every
    visitor a full admin — expose one deliberately with ``--host <ip>``
    after enabling auth (or with ``--insecure-allow-network-without-auth``).
    """
    override = os.environ.get("OVID2_DEV_HOST", "").strip()
    if override:
        return override
    return "127.0.0.1"


def lan_host() -> str | None:
    """Return the host's primary LAN address, or ``None`` when undiscoverable.

    Asks the kernel which source address it would use for an outbound UDP
    datagram (nothing is sent — UDP ``connect`` only selects a route).
    """
    with (
        contextlib.suppress(OSError),
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe,
    ):
        probe.connect(("192.0.2.1", 9))  # TEST-NET-1; route lookup only
        addr = str(probe.getsockname()[0])
        if addr and not addr.startswith("0."):
            return addr
    return None


def default_image(name: str | None = None) -> str:
    """Return the Docker image tag a dev instance uses by default.

    Args:
        name: Instance name. With a name the tag is per instance
            (``ovid2:dev-<user>-<name>``), so rebuilding the image in one
            instance never changes another; without one it is the older
            per-user tag (``ovid2:dev-<user>``).
    """
    user = _slug(current_user())
    return f"ovid2:dev-{user}-{_slug(name)}" if name else f"ovid2:dev-{user}"


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def instance_env(
    root: Path,
    *,
    name: str,
    host: str,
    port: int,
    mcp_port: int,
    image: str,
    base: Mapping[str, str] | None = None,
    deployment: str = "dev",
) -> dict[str, str]:
    """Return the full child environment for an instance.

    Args:
        root: Instance root directory.
        name: Instance name.
        host: Bind address.
        port: Web port.
        mcp_port: MCP HTTP port.
        image: Docker image tag used for runs and ``ovid2 image build``.
        base: Environment to start from (defaults to ``os.environ``).
        deployment: ``dev`` marks the instance as a development one (sign-in
            off by default). Anything else leaves ``OVID2_DEPLOYMENT`` unset —
            production mode, used by the installer's quick-test deployment.

    Returns:
        A new mapping; ``base`` is not mutated.
    """
    env = dict(os.environ if base is None else base)
    for key in _LEAKY_ENV:
        env.pop(key, None)
    for var, sub in _XDG_LAYOUT:
        env[var] = str(root / sub)
    if deployment == "dev":
        # Secure defaults key off this: auth off by default and
        # secrets-scope ``warn`` apply only to explicit dev instances.
        env.update(
            {"OVID2_DEPLOYMENT": "dev", "OVID2_DEV_INSTANCE": name, "OVID2_DEV_ROOT": str(root)}
        )
    env.update(
        {
            "OVID2_WORK_DIR": str(root / "run" / "ovid2"),
            "OVID2_ARCHIVE_DIR": str(root / "state" / "ovid2" / "archive"),
            "OVID2_ACCESS_MIRROR_DIR": str(root / "cache" / "ovid2" / "access_mirror"),
            "OVID2_SPARK_LOCAL_DIR": str(root / "cache" / "ovid2" / "spark-local"),
            "OVID2_LEGACY_SCRATCH_DIR": str(root / "cache" / "ovid2" / "legacy-scratch"),
            "OVID2_WEB_BIND": f"{host}:{port}",
            "OVID2_MCP_BIND": f"{host}:{mcp_port}",
            "OVID2_WEB_URL": f"http://{host}:{port}",
            "OVID2_DOCKER_IMAGE": image,
            "PYTHONUNBUFFERED": "1",
        }
    )
    return env


def meta_env(
    root: Path,
    name: str,
    meta: Mapping[str, Any],
    *,
    host: str | None = None,
    port: int | None = None,
    mcp_port: int | None = None,
    image: str | None = None,
    base: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return the dev environment of instance ``name`` from its ``instance.json``.

    Explicit arguments win over the recorded values. When the instance
    records a ``material_dir`` (the guided installer always does), it
    decides ``OVID2_MATERIAL_DIR``: a path shares that folder, an empty
    value gives the instance its own (``<root>/data/ovid2/...``). Older
    instances without the key keep inheriting it from the shell.

    Args:
        root: Instance root.
        name: Instance name.
        meta: The instance's ``instance.json``.
        host: Bind address override.
        port: Web port override.
        mcp_port: MCP port override.
        image: Docker image override.
        base: Environment to start from (defaults to ``os.environ``).

    Returns:
        A new environment mapping.
    """
    web_port = port if port is not None else int(meta.get("port") or 0)
    env = instance_env(
        root,
        name=name,
        host=host or str(meta.get("host") or default_host()),
        port=web_port,
        mcp_port=mcp_port if mcp_port is not None else int(meta.get("mcp_port") or 0),
        image=image or str(meta.get("image") or default_image(name)),
        base=base,
    )
    if "material_dir" in meta:
        material = str(meta.get("material_dir") or "")
        if material:
            env["OVID2_MATERIAL_DIR"] = material
        else:
            env.pop("OVID2_MATERIAL_DIR", None)
    return env


def cookie_name(name: str) -> str:
    """Return the instance-unique session-cookie name."""
    return f"ovid2_session_{_slug(current_user()).replace('.', '_')}_{name}".replace("-", "_")


# ---------------------------------------------------------------------------
# Port leases
# ---------------------------------------------------------------------------


@dataclass
class Lease:
    """A claimed (web, mcp) port pair in the shared registry."""

    port: int
    mcp_port: int
    user: str
    uid: int
    name: str
    root: str
    pids: list[int] = field(default_factory=list)
    created: float = field(default_factory=time.time)

    @property
    def path(self) -> Path:
        """Return the lease file path."""
        return _ports_dir() / f"{self.port}.json"

    def to_json(self) -> str:
        """Serialise the lease."""
        return json.dumps(self.__dict__, indent=2, sort_keys=True) + "\n"

    @classmethod
    def from_file(cls, path: Path) -> Lease | None:
        """Load a lease file, returning ``None`` when unreadable or malformed."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(**data)
        except (OSError, ValueError, TypeError):
            return None

    def alive(self) -> bool:
        """Return ``True`` while any leased process lives (or startup is in progress).

        A recorded PID only counts while it still looks like an ovid2
        process, so a PID reused by an unrelated program after a crash does
        not keep the port pair blocked forever.
        """
        if any(_pid_alive(pid) and _is_ovid2_process(pid) for pid in self.pids):
            return True
        return time.time() - self.created < _STARTING_GRACE_S and not self.pids


def _ports_dir() -> Path:
    """Return (creating if needed) the sticky, world-writable lease directory."""
    ports = registry_dir() / "ports"
    for directory in (registry_dir(), ports):
        if not directory.is_dir():
            directory.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(directory, 0o1777)  # noqa: S103 — sticky, like /tmp
    return ports


def _pid_alive(pid: int) -> bool:
    """Return ``True`` when ``pid`` exists (owned by anyone)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _port_bindable(host: str, port: int) -> bool:
    """Return ``True`` when nothing is listening on ``host:port``.

    ``SO_REUSEADDR`` matches what the web server itself sets, so connections
    still in ``TIME_WAIT`` after a stop do not make a just-freed port look
    taken (a listener still refuses the bind).
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def list_leases() -> list[Lease]:
    """Return every lease in the registry, sorted by port."""
    ports = registry_dir() / "ports"
    if not ports.is_dir():
        return []
    leases = [Lease.from_file(p) for p in sorted(ports.glob("*.json"))]
    return sorted((lease for lease in leases if lease), key=lambda lease: lease.port)


@contextlib.contextmanager
def _registry_lock() -> Iterator[None]:
    """Hold the host-wide registry ``flock`` (serialises claim / reclaim)."""
    lock = _ports_dir() / ".lock"
    # O_RDONLY is enough for flock and works whoever created the file.
    fd = os.open(lock, os.O_RDONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _try_claim(lease: Lease) -> bool:
    """Create the lease file, reclaiming a stale one; call under the lock.

    The file is written to a private temp name first and published with
    ``os.link`` (atomic, fails if the target exists), so readers never
    observe a half-written lease.
    """
    path = lease.path
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(lease.to_json(), encoding="utf-8")
    try:
        for _ in range(2):
            try:
                os.link(tmp, path)
            except FileExistsError:
                existing = Lease.from_file(path)
                if existing is not None and existing.alive():
                    return False
                try:
                    path.unlink()  # stale; the sticky dir only lets its owner delete
                except OSError:
                    return False
                continue
            return True
        return False
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


def acquire_lease(
    *,
    name: str,
    root: Path,
    host: str,
    port: int | None = None,
    preferred: int | None = None,
) -> Lease:
    """Claim a (web, mcp) port pair.

    Args:
        name: Instance name recorded in the lease.
        root: Instance root recorded in the lease.
        host: Address the ports must be bindable on.
        port: Exact web port to claim (``--port``); no fallback.
        preferred: Port to try first (the instance's previous port).

    Returns:
        The claimed :class:`Lease`.

    Raises:
        RuntimeError: When the requested port (or every port in range) is taken.
    """
    low, high = port_range()
    if port is not None:
        candidates = [port]
    else:
        candidates = list(range(low + (low % 2), high, 2))  # even web, odd mcp
        if preferred in candidates:
            candidates.remove(preferred)
            candidates.insert(0, preferred)
    for candidate in candidates:
        if not (_port_bindable(host, candidate) and _port_bindable(host, candidate + 1)):
            continue
        lease = Lease(
            port=candidate,
            mcp_port=candidate + 1,
            user=current_user(),
            uid=os.getuid(),
            name=name,
            root=str(root),
        )
        with _registry_lock():
            if _try_claim(lease):
                return lease
    if port is not None:
        raise RuntimeError(f"port {port} (or {port + 1}) is in use or leased by someone else")
    raise RuntimeError(f"no free port pair left in {low}-{high}; see `ovid2 dev ls --all`")


def reclaim_own_lease(port: int, *, name: str, root: Path, host: str) -> Lease | None:
    """Keep this instance's previous port pair without ever letting go of it.

    ``up`` used to release its old lease and then claim a new one, leaving
    a moment in which another instance could take the port. Instead, when
    the lease on ``port`` still belongs to this user and this instance and
    both ports are free to bind, it is refreshed in place (under the
    registry lock).

    Returns:
        The refreshed lease, or ``None`` when it cannot be kept (the caller
        then claims a new pair and releases the old one afterwards).
    """
    if not (_port_bindable(host, port) and _port_bindable(host, port + 1)):
        return None
    with _registry_lock():
        path = _ports_dir() / f"{port}.json"
        existing = Lease.from_file(path)
        if existing is None or existing.uid != os.getuid():
            return None
        if existing.name != name or existing.root != str(root):
            return None
        existing.pids = []
        existing.created = time.time()
        update_lease(existing)
        return existing


def update_lease(lease: Lease) -> None:
    """Rewrite an owned lease (e.g. with the child PIDs)."""
    lease.path.write_text(lease.to_json(), encoding="utf-8")


def release_lease(port: int) -> None:
    """Delete the lease for ``port`` if it belongs to the current user."""
    path = _ports_dir() / f"{port}.json"
    existing = Lease.from_file(path)
    if existing is not None and existing.uid == os.getuid():
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


# ---------------------------------------------------------------------------
# Instance metadata
# ---------------------------------------------------------------------------


def _meta_path(root: Path) -> Path:
    return root / "instance.json"


def read_meta(root: Path) -> dict[str, Any]:
    """Return the instance's ``instance.json`` (empty dict when absent)."""
    try:
        data = json.loads(_meta_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_meta(root: Path, meta: Mapping[str, Any]) -> None:
    """Persist ``instance.json``."""
    _meta_path(root).write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", "utf-8")


def _is_ovid2_process(pid: int) -> bool:
    """Guard against PID reuse: only signal processes that look like ovid2."""
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except FileNotFoundError:
        return False
    except OSError:
        return True  # no /proc: trust the recorded PID
    return b"ovid2" in cmdline


def running_pids(meta: Mapping[str, Any]) -> dict[str, int]:
    """Return ``{process: pid}`` for the instance processes still alive."""
    pids = meta.get("pids") or {}
    return {
        proc: int(pid)
        for proc, pid in pids.items()
        if isinstance(pid, int) and _pid_alive(pid) and _is_ovid2_process(pid)
    }


def iter_instances() -> Iterator[tuple[str, Path]]:
    """Yield ``(name, root)`` for every instance of the current user."""
    home = instances_home()
    if not home.is_dir():
        return
    for child in sorted(home.iterdir()):
        if _meta_path(child).is_file():
            yield child.name, child


# ---------------------------------------------------------------------------
# Alias wrappers
# ---------------------------------------------------------------------------


def bin_dir() -> Path:
    """Return the folder alias wrappers go in (``$OVID2_BIN_DIR`` or ``~/.local/bin``)."""
    override = os.environ.get("OVID2_BIN_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "bin"


def bin_dir_on_path() -> bool:
    """Tell whether :func:`bin_dir` is on ``$PATH`` (so an alias is callable by name)."""
    wanted = bin_dir().expanduser().resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and Path(entry).expanduser().resolve() == wanted:
            return True
    return False


def alias_owner(path: Path) -> tuple[str, str] | None:
    """Return ``(instance, dev_home)`` of a wrapper written by this module, else ``None``.

    Only the marker line counts; a file without it is someone else's and is
    never changed or deleted.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            head = [handle.readline() for _ in range(3)]
    except OSError:
        return None
    for line in head:
        if line.startswith(_ALIAS_MARKER):
            fields = dict(
                part.split("=", 1) for part in line[len(_ALIAS_MARKER) :].split() if "=" in part
            )
            if "instance" in fields:
                return fields["instance"], fields.get("home", "")
    return None


def _owned_by(path: Path, name: str) -> bool:
    owner = alias_owner(path)
    return owner is not None and owner == (name, str(instances_home()))


def check_alias(alias: str, name: str) -> str | None:
    """Return why ``alias`` cannot be the command of instance ``name``, or ``None``.

    The alias must be a plain command name, must not shadow ``ovid2`` or any
    other command already on ``PATH`` (our own wrapper for this very
    instance excepted), and must not belong to another instance.
    """
    if not _ALIAS_RE.match(alias):
        return (
            "Use 1-32 lower-case letters, digits, '-' or '_', starting with a letter "
            "(for example ovid2-feat)."
        )
    if alias == "ovid2":
        return "'ovid2' is the main command; pick a name of its own, such as ovid2-feat."
    target = bin_dir() / alias
    if target.exists() and not _owned_by(target, name):
        owner = alias_owner(target)
        if owner is not None:
            return f"'{alias}' already calls the dev instance '{owner[0]}'."
        return f"{target} already exists and is not an Ovid2 alias."
    found = shutil.which(alias)
    if found and Path(found).resolve() != target.resolve():
        return f"'{alias}' is already a command ({found}); pick another name."
    for other, root in iter_instances():
        if other != name and read_meta(root).get("alias") == alias:
            return f"'{alias}' is already the alias of the dev instance '{other}'."
    return None


def write_alias(alias: str, name: str, python: str | None = None) -> Path:
    """Write the wrapper ``<bin_dir>/<alias>`` that runs ``ovid2 dev exec <name>``.

    Args:
        alias: Command name (validated with :func:`check_alias`).
        name: Instance the command is pointed at.
        python: Interpreter that runs ``ovid2 dev exec`` (defaults to the
            current one); the instance's own recorded interpreter then runs
            the command itself.

    Returns:
        The wrapper path.

    Raises:
        ValueError: When the alias is not usable.
    """
    problem = check_alias(alias, name)
    if problem:
        raise ValueError(problem)
    target = bin_dir() / alias
    target.parent.mkdir(parents=True, exist_ok=True)
    home = str(instances_home())
    body = (
        "#!/bin/sh\n"
        f"{_ALIAS_MARKER} instance={name} home={home}\n"
        "# Written by `ovid2 dev`; removed by `ovid2 dev alias "
        f"{name} --remove` or `ovid2 dev down {name} --purge`.\n"
        f"export OVID2_DEV_HOME={shlex.quote(home)}\n"
        f"exec {shlex.quote(python or sys.executable)} -m ovid2.cli dev exec "
        f'{shlex.quote(name)} -- "$@"\n'
    )
    tmp = target.with_name(f".{alias}.{os.getpid()}")
    tmp.write_text(body, encoding="utf-8")
    os.chmod(tmp, 0o755)  # noqa: S103 — an executable command, like any in ~/.local/bin
    os.replace(tmp, target)
    return target


def remove_alias(alias: str, name: str) -> bool:
    """Delete ``<bin_dir>/<alias>`` if it is this instance's wrapper; return whether it was."""
    target = bin_dir() / alias
    if not _owned_by(target, name):
        return False
    target.unlink()
    return True


# ---------------------------------------------------------------------------
# Provisioning
# ---------------------------------------------------------------------------


def provision(
    root: Path, name: str, env: Mapping[str, str], *, python: str | None = None
) -> list[str]:
    """Create the instance tree on first use; idempotent afterwards.

    Runs ``ovid2 init`` under the instance environment (fresh XDG tree +
    sample address configs) and writes a ``settings.json`` carrying an
    instance-unique session-cookie name.

    Args:
        root: Instance root.
        name: Instance name.
        env: The instance environment.
        python: Interpreter that runs ``ovid2 init`` (default: the current one).

    Returns:
        Human-readable log lines.
    """
    log: list[str] = []
    fresh = not root.exists()
    root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    for _, sub in _XDG_LAYOUT:
        (root / sub).mkdir(exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    if fresh or not (root / "config" / "ovid2").is_dir():
        result = subprocess.run(
            [python or sys.executable, "-m", "ovid2.cli", "init"],
            cwd=root,
            env=dict(env),
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"ovid2 init failed:\n{result.stdout}{result.stderr}")
        log.append(f"initialised fresh instance tree at {root}")
    settings = root / "config" / "ovid2" / "settings.json"
    if not settings.exists():
        settings.parent.mkdir(parents=True, exist_ok=True)
        payload = {"auth": {"cookie_name": cookie_name(name)}}
        settings.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        log.append(f"wrote {settings} (cookie {cookie_name(name)})")
    return log


def _ensure_image(image: str) -> str | None:
    """Seed the per-dev image tag from the shared one; return a warning or ``None``."""
    docker = shutil.which("docker")
    if docker is None:
        return "docker not found on PATH — container runs will not work"
    probe = subprocess.run([docker, "image", "inspect", image], capture_output=True, check=False)
    if probe.returncode == 0:
        return None
    shared_image = os.environ.get("OVID2_DEV_BASE_IMAGE", "ovid2:latest")
    if shared_image == image:
        return f"image {image} not found — build it with `ovid2 image build`"
    tagged = subprocess.run(
        [docker, "tag", shared_image, image], capture_output=True, text=True, check=False
    )
    if tagged.returncode == 0:
        print(f"[ovid2 dev] seeded image {image} from {shared_image}")
        return None
    return (
        f"image {image} not found and could not tag it from {shared_image}; "
        f'run `eval "$(ovid2 dev env)" && ovid2 image build`'
    )


def _spawn(argv: list[str], *, root: Path, env: Mapping[str, str], log: Path) -> int:
    """Start a detached child process and return its PID."""
    with open(log, "ab") as handle:
        handle.write(f"\n===== {time.strftime('%F %T')} {' '.join(argv)}\n".encode())
        handle.flush()
        process = subprocess.Popen(
            argv,
            cwd=root,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return process.pid


def _wait_listening(host: str, port: int, pid: int, timeout: float) -> bool:
    """Poll until ``host:port`` accepts connections or ``pid`` dies."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return False
        with contextlib.suppress(OSError), socket.create_connection((host, port), timeout=1):
            return True
        time.sleep(0.5)
    return False


def _tail(path: Path, lines: int = 30) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def _stop_pids(pids: Mapping[str, int], timeout: float = 40.0) -> None:
    """SIGTERM each process group, then SIGKILL stragglers after ``timeout``."""
    for pid in pids.values():
        with contextlib.suppress(ProcessLookupError, PermissionError):
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(_pid_alive(p) for p in pids.values()):
        time.sleep(0.25)
    for pid in pids.values():
        if _pid_alive(pid):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)


# ---------------------------------------------------------------------------
# Subcommand entries
# ---------------------------------------------------------------------------


def _url(meta: Mapping[str, Any]) -> str:
    return f"http://{meta.get('host')}:{meta.get('port')}"


def _instance_auth_enabled(root: Path) -> bool:
    """Return whether the instance's ``settings.json`` explicitly enables auth.

    Dev instances default to auth **off**, so only an explicit
    ``"auth": {"enabled": true}`` counts.
    """
    path = root / "config" / "ovid2" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    auth = data.get("auth") if isinstance(data, dict) else None
    return isinstance(auth, dict) and auth.get("enabled") is True


def _cmd_up(args: argparse.Namespace) -> int:
    name = validate_name(args.name)
    root = instance_root(name)
    meta = read_meta(root)
    live = running_pids(meta)
    if live:
        print(f"[ovid2 dev] '{name}' already running at {_url(meta)} (pids {live})")
        return 0

    # A previously stored host is reused only when it is loopback: an old
    # instance that used to bind the LAN must be re-exposed deliberately.
    stored = str(meta.get("host") or "")
    host = args.host or (stored if stored and is_loopback_host(stored) else default_host())
    image = args.image or meta.get("image") or default_image(name)
    if (
        not is_loopback_host(host)
        and not getattr(args, "insecure_network", False)
        and not _instance_auth_enabled(root)
    ):
        print(
            f"[ovid2 dev] refusing to bind '{name}' to {host}: sign-in is off for this "
            "instance, so anyone on the network would be a full admin. Use the default "
            "(127.0.0.1) with an SSH tunnel, or enable auth first "
            f'(eval "$(ovid2 dev env {name})"; ovid2 web reset-break-glass; set '
            '"auth": {"enabled": true} in its settings.json).',
            file=sys.stderr,
        )
        return 2
    if args.port is not None and {args.port, args.port + 1} & _PRODUCTION_PORTS:
        print(
            f"[ovid2 dev] refusing --port {args.port}: 8090/8091 belong to a production "
            "installation. Leave --port out to get a free pair from the dev range.",
            file=sys.stderr,
        )
        return 2
    previous = int(meta.get("port") or 0)
    lease: Lease | None = None
    if previous and args.port in (None, previous):
        lease = reclaim_own_lease(previous, name=name, root=root, host=host)
    if lease is None:
        try:
            lease = acquire_lease(
                name=name, root=root, host=host, port=args.port, preferred=previous or None
            )
        except (RuntimeError, ValueError) as exc:
            print(f"[ovid2 dev] {exc}", file=sys.stderr)
            return 1
        if previous and previous != lease.port:
            release_lease(previous)

    env = meta_env(
        root, name, meta, host=host, port=lease.port, mcp_port=lease.mcp_port, image=image
    )
    try:
        for line in provision(root, name, env):
            print(f"[ovid2 dev] {line}")
    except RuntimeError as exc:
        release_lease(lease.port)
        print(f"[ovid2 dev] {exc}", file=sys.stderr)
        return 1
    warning = _ensure_image(image)

    logs = root / "logs"
    py = [sys.executable, "-m", "ovid2.cli"]
    pids: dict[str, int] = {
        "web": _spawn(
            [
                *py,
                "web",
                "--bind",
                f"{host}:{lease.port}",
                *(
                    ["--insecure-allow-network-without-auth"]
                    if getattr(args, "insecure_network", False)
                    else []
                ),
            ],
            root=root,
            env=env,
            log=logs / "web.log",
        )
    }
    if not args.no_worker:
        pids["worker"] = _spawn([*py, "web-worker"], root=root, env=env, log=logs / "worker.log")
    if args.mcp or meta.get("mcp"):
        pids["mcp"] = _spawn(
            [
                *py,
                "mcp",
                "--transport",
                "http",
                "--bind",
                f"{host}:{lease.mcp_port}",
                *(["--insecure-allow-network"] if getattr(args, "insecure_network", False) else []),
            ],
            root=root,
            env=env,
            log=logs / "mcp.log",
        )
    lease.pids = list(pids.values())
    update_lease(lease)
    meta = {
        **meta,
        "name": name,
        "host": host,
        "port": lease.port,
        "mcp_port": lease.mcp_port,
        "image": image,
        "python": sys.executable,
        "pids": pids,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    write_meta(root, meta)

    if not _wait_listening(host, lease.port, pids["web"], args.timeout):
        print("[ovid2 dev] web server did not come up; last log lines:", file=sys.stderr)
        print(_tail(logs / "web.log"), file=sys.stderr)
        _stop_pids(pids, timeout=10)
        release_lease(lease.port)
        return 1

    print(f"[ovid2 dev] '{name}' is up")
    print(f"  web     {_url(meta)}")
    if "mcp" in pids:
        print(f"  mcp     http://{host}:{lease.mcp_port}")
    print(f"  worker  {'pid ' + str(pids['worker']) if 'worker' in pids else 'not started'}")
    print(f"  state   {root}")
    print(f"  image   {image}")
    print(f"  logs    ovid2 dev logs {name} -f")
    alias = str(meta.get("alias") or "")
    if alias:
        print(f"  command {alias} …   # the ovid2 CLI, pointed at this instance")
    else:
        print(f'  shell   eval "$(ovid2 dev env {name})"   # run ovid2 CLI against this instance')
    if warning:
        print(f"[ovid2 dev] WARNING: {warning}")
    if not is_loopback_host(host):
        print(
            f"[ovid2 dev] NOTE: '{name}' is reachable from the network at {host}. "
            "Make sure sign-in is enabled for this instance."
        )
    return 0


def _cmd_down(args: argparse.Namespace) -> int:
    name = validate_name(args.name)
    root = instance_root(name)
    meta = read_meta(root)
    if not meta:
        print(f"[ovid2 dev] no instance named '{name}'", file=sys.stderr)
        return 1
    live = running_pids(meta)
    if live:
        print(f"[ovid2 dev] stopping '{name}' (pids {live}) …")
        _stop_pids(live)
    if meta.get("port") and not getattr(args, "keep_lease", False):
        release_lease(int(meta["port"]))
    meta["pids"] = {}
    write_meta(root, meta)
    print(f"[ovid2 dev] '{name}' stopped")
    if args.purge:
        if not args.yes:
            answer = input(f"Delete {root} and all its state? [y/N] ").strip().lower()
            if answer not in {"y", "yes"}:
                print("[ovid2 dev] kept instance directory")
                return 0
        alias = str(meta.get("alias") or "")
        if alias and remove_alias(alias, name):
            print(f"[ovid2 dev] removed the command {bin_dir() / alias}")
        shutil.rmtree(root)
        print(f"[ovid2 dev] removed {root}")
    return 0


def _cmd_restart(args: argparse.Namespace) -> int:
    args.purge = False
    # Keep the port lease across the stop, so `up` reclaims the same pair and
    # no other instance can take it in between.
    args.keep_lease = True
    if read_meta(instance_root(validate_name(args.name))):
        _cmd_down(args)
    return _cmd_up(args)


def _cmd_ls(args: argparse.Namespace) -> int:
    if args.all:
        leases = list_leases()
        if not leases:
            print("[ovid2 dev] no dev instances on this host")
            return 0
        print(f"{'PORT':<6} {'MCP':<6} {'USER':<24} {'NAME':<16} STATUS")
        for lease in leases:
            status = "running" if lease.alive() else "stale"
            print(f"{lease.port:<6} {lease.mcp_port:<6} {lease.user:<24} {lease.name:<16} {status}")
        return 0
    found = False
    print(f"{'NAME':<16} {'STATUS':<8} {'URL':<28} {'COMMAND':<18} ROOT")
    for name, root in iter_instances():
        found = True
        meta = read_meta(root)
        live = running_pids(meta)
        status = "up" if "web" in live else ("partial" if live else "down")
        url = _url(meta) if live else "-"
        alias = str(meta.get("alias") or "-")
        print(f"{name:<16} {status:<8} {url:<28} {alias:<18} {root}")
    if not found:
        print("(none — create one with `ovid2 dev up`)")
    return 0


def _cmd_logs(args: argparse.Namespace) -> int:
    root = instance_root(validate_name(args.name))
    path = root / "logs" / f"{args.process}.log"
    if not path.exists():
        print(f"[ovid2 dev] no log at {path}", file=sys.stderr)
        return 1
    print(_tail(path, args.lines))
    if not args.follow:
        return 0
    with open(path, encoding="utf-8", errors="replace") as handle:
        handle.seek(0, os.SEEK_END)
        try:
            while True:
                chunk = handle.read()
                if chunk:
                    sys.stdout.write(chunk)
                    sys.stdout.flush()
                else:
                    time.sleep(0.5)
        except KeyboardInterrupt:
            return 0


def _cmd_env(args: argparse.Namespace) -> int:
    name = validate_name(args.name)
    root = instance_root(name)
    meta = read_meta(root)
    if not meta:
        print(f"[ovid2 dev] no instance named '{name}'; run `ovid2 dev up {name}`", file=sys.stderr)
        return 1
    env = meta_env(root, name, meta, base={})
    for key in (*_LEAKY_ENV, *(("OVID2_MATERIAL_DIR",) if "material_dir" in meta else ())):
        if key not in env:
            print(f"unset {key}")
    for key in sorted(env):
        print(f"export {key}={shlex.quote(env[key])}")
    return 0


def _cmd_exec(args: argparse.Namespace) -> int:
    """Run ``ovid2 <command…>`` inside instance ``name`` (what an alias calls)."""
    name = validate_name(args.name)
    root = instance_root(name)
    meta = read_meta(root)
    if not meta:
        print(
            f"[ovid2 dev] no instance named '{name}' under {instances_home()}; "
            f"create it with `ovid2 install` or `ovid2 dev up {name}`",
            file=sys.stderr,
        )
        return 1
    command = list(args.command)
    if command[:1] == ["--"]:
        command = command[1:]
    env = meta_env(root, name, meta)
    recorded = str(meta.get("python") or "")
    python = recorded if recorded and os.access(recorded, os.X_OK) else sys.executable
    os.execve(python, [python, "-m", "ovid2.cli", *command], env)  # noqa: S606 — fixed argv
    return 0  # pragma: no cover — execve does not return


def _cmd_alias(args: argparse.Namespace) -> int:
    """Show, set or remove the command (alias) of an instance."""
    name = validate_name(args.name)
    root = instance_root(name)
    meta = read_meta(root)
    if not meta:
        print(f"[ovid2 dev] no instance named '{name}'", file=sys.stderr)
        return 1
    current = str(meta.get("alias") or "")
    if args.set is None and not args.remove:
        if not current:
            print(f"[ovid2 dev] '{name}' has no command; add one with --set NAME")
        else:
            print(f"{current}\t{bin_dir() / current}")
        return 0
    if current and (args.remove or args.set != current) and remove_alias(current, name):
        print(f"[ovid2 dev] removed {bin_dir() / current}")
    if args.remove:
        meta["alias"] = None
        write_meta(root, meta)
        return 0
    recorded = str(meta.get("python") or "")
    try:
        path = write_alias(args.set, name, recorded or None)
    except ValueError as exc:
        print(f"[ovid2 dev] {exc}", file=sys.stderr)
        return 2
    meta["alias"] = args.set
    write_meta(root, meta)
    print(f"[ovid2 dev] {args.set} → ovid2 for '{name}' ({path})")
    if not bin_dir_on_path():
        print(
            f"[ovid2 dev] {bin_dir()} is not on your PATH; add this line to your shell's "
            f'rc file:  export PATH="{bin_dir()}:$PATH"'
        )
    return 0


# ---------------------------------------------------------------------------
# CLI wiring
# ---------------------------------------------------------------------------


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``dev`` subcommand group."""
    parser = subparsers.add_parser(
        "dev",
        help="Run isolated per-developer Ovid2 instances on a shared host.",
        description=(
            "Start/stop private Ovid2 instances (web + worker [+ mcp]) with their own "
            "ports, state tree, session cookie and Docker image tag."
        ),
    )
    action = parser.add_subparsers(dest="dev_action", metavar="ACTION", required=True)

    def _named(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("name", nargs="?", default="default", help="Instance name.")

    starters = (
        ("up", "Start (and on first use, create) an instance.", _cmd_up),
        ("restart", "Stop then start an instance.", _cmd_restart),
    )
    for verb, help_text, entry in starters:
        sub = action.add_parser(verb, help=help_text)
        _named(sub)
        sub.add_argument("--port", type=int, default=None, help="Exact web port (MCP = +1).")
        sub.add_argument(
            "--host",
            default=None,
            help=(
                "Bind address (default: 127.0.0.1). A LAN address needs sign-in enabled "
                "for the instance, or --insecure-allow-network-without-auth."
            ),
        )
        sub.add_argument(
            "--insecure-allow-network-without-auth",
            action="store_true",
            dest="insecure_network",
            help="Allow a non-loopback --host while sign-in is off (anyone can admin it).",
        )
        sub.add_argument("--image", default=None, help="Docker image tag for runs.")
        sub.add_argument("--no-worker", action="store_true", help="Do not start web-worker.")
        sub.add_argument("--mcp", action="store_true", help="Also start the MCP HTTP server.")
        sub.add_argument("--timeout", type=float, default=60.0, help="Startup wait (s).")
        sub.set_defaults(_command="dev", _entry=entry)

    down = action.add_parser("down", help="Stop an instance and release its ports.")
    _named(down)
    down.add_argument("--purge", action="store_true", help="Also delete its state tree.")
    down.add_argument("-y", "--yes", action="store_true", help="Do not ask before --purge.")
    down.set_defaults(_command="dev", _entry=_cmd_down)

    ls = action.add_parser("ls", help="List your instances (or everyone's with --all).")
    ls.add_argument("--all", action="store_true", help="Show every lease on this host.")
    ls.set_defaults(_command="dev", _entry=_cmd_ls)

    logs = action.add_parser("logs", help="Show an instance log.")
    _named(logs)
    logs.add_argument("process", nargs="?", default="web", choices=_PROCESSES)
    logs.add_argument("-f", "--follow", action="store_true", help="Follow the log.")
    logs.add_argument("-n", "--lines", type=int, default=50, help="Lines to show.")
    logs.set_defaults(_command="dev", _entry=_cmd_logs)

    env = action.add_parser("env", help="Print shell exports for an instance.")
    _named(env)
    env.set_defaults(_command="dev", _entry=_cmd_env)

    run = action.add_parser(
        "exec",
        help="Run an ovid2 command inside an instance (what its alias calls).",
        description="ovid2 dev exec NAME -- doctor   ≡   the instance's alias + doctor",
    )
    run.add_argument("name", help="Instance name.")
    run.add_argument("command", nargs=argparse.REMAINDER, help="ovid2 arguments, after --.")
    run.set_defaults(_command="dev", _entry=_cmd_exec)

    alias = action.add_parser(
        "alias", help="Show, set or remove the command (alias) that calls an instance."
    )
    _named(alias)
    which = alias.add_mutually_exclusive_group()
    which.add_argument("--set", default=None, metavar="COMMAND", help="New command name.")
    which.add_argument("--remove", action="store_true", help="Remove the command.")
    alias.set_defaults(_command="dev", _entry=_cmd_alias)


if __name__ == "__main__":
    raise SystemExit("run via `ovid2 dev …`")
