"""The closed catalogue of runtime (environment-variable) profile fields.

Runtime settings are read from ``OVID2_*`` variables when a process starts, so
a change only takes effect after the named services restart. Every field a
profile may carry under ``runtime`` is listed here with the variable it maps
to; nothing else is accepted. ``OVID2_DEPLOYMENT`` is deliberately **not** a
field: a profile must never be able to switch an installation to dev mode
(sign-in off). Pinned by ``tests/contract/test_profile_runtime_catalogue.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

FieldType = Literal["str", "int", "path", "choice"]


@dataclass(frozen=True)
class RuntimeField:
    """One runtime setting.

    Attributes:
        path: Dotted path under ``runtime`` (``web.bind``).
        env: The environment variable it is rendered to.
        type: Value type; ``choice`` fields list ``choices``.
        help: One-line explanation shown under the editor's "?" tip.
        restart: Services that read the variable at start-up.
        choices: Allowed values for ``choice`` fields.
    """

    path: str
    env: str
    type: FieldType
    help: str
    restart: tuple[str, ...]
    choices: tuple[str, ...] = ()


RUNTIME_FIELDS: tuple[RuntimeField, ...] = (
    RuntimeField(
        "web.bind", "OVID2_WEB_BIND", "str", "Address and port the web panel listens on.", ("web",)
    ),
    RuntimeField(
        "web.public_url",
        "OVID2_WEB_URL",
        "str",
        "The URL people use to reach the panel (links in notifications, MCP upstream).",
        ("web", "worker", "mcp"),
    ),
    RuntimeField(
        "web.max_parallel_jobs",
        "OVID2_WEB_MAX_PARALLEL_JOBS",
        "int",
        "How many jobs the worker runs at the same time.",
        ("worker",),
    ),
    RuntimeField(
        "mcp.bind", "OVID2_MCP_BIND", "str", "Address and port the MCP server listens on.", ("mcp",)
    ),
    RuntimeField(
        "paths.data_dir",
        "OVID2_DATA_DIR",
        "path",
        "Root folder of pipeline data on this host.",
        ("web", "worker"),
    ),
    RuntimeField(
        "paths.material_dir",
        "OVID2_MATERIAL_DIR",
        "path",
        "Reference material: CDM files, vocabularies, lists.",
        ("web", "worker"),
    ),
    RuntimeField(
        "paths.credentials_dir",
        "OVID2_CREDENTIALS_DIR",
        "path",
        "Folder of credential files mounted into runs.",
        ("worker",),
    ),
    RuntimeField(
        "paths.work_dir",
        "OVID2_WORK_DIR",
        "path",
        "Scratch folder for run state and event logs.",
        ("web", "worker"),
    ),
    RuntimeField(
        "paths.pipeline_packages_dir",
        "OVID2_PIPELINE_PACKAGES_DIR",
        "path",
        "Folder holding the ovid2_pipelines package tree.",
        ("web", "worker"),
    ),
    RuntimeField(
        "image.ref",
        "OVID2_DOCKER_IMAGE",
        "str",
        "Docker image that runs jobs in container mode.",
        ("worker",),
    ),
    RuntimeField(
        "execution_mode",
        "OVID2_EXECUTION_MODE",
        "choice",
        "Run ETL jobs in a container, or in the worker's own process (no Docker).",
        ("worker",),
        ("container", "inprocess"),
    ),
    RuntimeField(
        "secrets_scope_mode",
        "OVID2_SECRETS_SCOPE_MODE",
        "choice",
        "Whether a run that reads a secret outside its scope is refused or only logged.",
        ("web", "worker"),
        ("enforce", "warn"),
    ),
    RuntimeField(
        "sizing.spark_mode",
        "OVID2_SPARK_MODE",
        "choice",
        "Spark layout for container runs.",
        ("worker",),
        ("cluster", "local"),
    ),
)

_BY_PATH: dict[str, RuntimeField] = {f.path: f for f in RUNTIME_FIELDS}


def field_for(path: str) -> RuntimeField | None:
    """Return the catalogue entry for a dotted ``runtime`` path, if any."""
    return _BY_PATH.get(path)


def flatten(runtime: dict[str, Any] | None) -> dict[str, Any]:
    """Flatten a nested ``runtime`` mapping to ``{dotted path: value}``.

    Nesting stops at catalogue paths, so unknown keys surface under their own
    dotted path for the schema / checks to reject.
    """
    out: dict[str, Any] = {}

    def walk(prefix: str, node: Any) -> None:
        if isinstance(node, dict) and prefix not in _BY_PATH:
            for key, value in node.items():
                walk(f"{prefix}.{key}" if prefix else str(key), value)
        elif prefix:
            out[prefix] = node

    walk("", runtime or {})
    return out


def nest(flat: dict[str, Any]) -> dict[str, Any]:
    """Inverse of :func:`flatten`."""
    out: dict[str, Any] = {}
    for path, value in flat.items():
        node = out
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return out


def to_env(runtime: dict[str, Any] | None) -> dict[str, str]:
    """Render a ``runtime`` mapping to ``{ENV_NAME: value}`` (set fields only)."""
    env: dict[str, str] = {}
    for path, value in flatten(runtime).items():
        spec = _BY_PATH.get(path)
        if spec is None or value is None or value == "":
            continue
        env[spec.env] = str(value)
    return env


def from_env(environ: dict[str, str]) -> dict[str, Any]:
    """Build the nested ``runtime`` mapping from the variables that are set."""
    flat: dict[str, Any] = {}
    for spec in RUNTIME_FIELDS:
        raw = environ.get(spec.env)
        if raw is None or raw == "":
            continue
        if spec.type == "int":
            try:
                flat[spec.path] = int(raw)
            except ValueError:
                flat[spec.path] = raw
        else:
            flat[spec.path] = raw
    return nest(flat)
