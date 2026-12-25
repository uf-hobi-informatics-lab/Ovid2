"""JSON-driven engine loader (E1).

Resolves engine names into concrete :class:`ovid2.core.engines.base.BaseEngine`
instances and publishes the field-spec catalogue the web UI consumes.

**Split from the class-side registry** — this module is web-safe: it
does not import ``ovid2.core.engines.pyspark`` or any pyspark module.
That keeps ``src/ovid2/web/**`` free of pyspark-imports so
``tests/contract/test_web_no_pipeline_imports.py`` and the
implicit "web tier is install-light" invariant both hold.

Config file resolution order (identical to the connections loader):

1. ``$OVID2_ENGINES_DIR/<name>.json``
2. ``$XDG_CONFIG_HOME/ovid2/engines/<name>.json``
3. ``./engines/<name>.json`` (repo-local convenience for dev)
4. ``/etc/ovid2/engines/<name>.json``

Secret material is loaded via :mod:`ovid2.config.secrets` using the
optional ``secret_ref`` key on each engine file. Secrets stored inline
in the engine JSON are refused — the loader raises so mis-configured
files fail loudly rather than persisting plaintext credentials into
the config directory.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ovid2.config import secrets as _secrets_module

# Note: intentionally NOT importing ovid2.core.engines.* here. The web
# tier calls this module and must not force a pyspark dependency. The
# type name list is duplicated below and cross-checked by the
# ``tests/unit/core/engines/test_registry.py`` invariant test.

#: Type names known to the web layer. Mirrors
#: :data:`ovid2.core.engines.registry.ENGINE_TYPE_MAP`. A contract test
#: keeps the two in sync.
_KNOWN_TYPES: tuple[str, ...] = ("pyspark", "databricks_spark", "snowpark", "duckdb")

#: Type-name → engine family. Duplicates the ``family`` class attribute on
#: each :class:`~ovid2.core.engines.base.BaseEngine` subclass so the web
#: tier (and any other pyspark-free consumer) can consult it without
#: importing the ``ovid2.core.engines.*`` tree. The contract test
#: ``tests/unit/core/engines/test_registry.py`` keeps the two catalogues
#: in sync alongside :data:`_KNOWN_TYPES`.
_ENGINE_FAMILY: dict[str, str] = {
    "pyspark": "spark",
    "databricks_spark": "spark",
    "snowpark": "snowpark",
    "duckdb": "duckdb",
}


def engine_family(type_name: str) -> str | None:
    """Return the engine family (``'spark'`` / ``'snowpark'``) for a type.

    Web-safe helper used by the engine/driver compatibility check
    (:func:`ovid2.drivers.engine_compat.assert_engine_type_supports_drivers`).
    Returns ``None`` for unregistered type names — the caller decides
    whether to treat that as a hard error or skip the check.

    Args:
        type_name: One of :data:`_KNOWN_TYPES`.

    Returns:
        The family string, or ``None`` when unknown.
    """
    return _ENGINE_FAMILY.get(type_name)


# ---------------------------------------------------------------------------
# Field spec catalogue
# ---------------------------------------------------------------------------

_FIELD_SPECS: dict[str, dict[str, list[dict[str, Any]]]] = {
    "pyspark": {
        "args": [
            {
                "name": "app_name",
                "required": False,
                "default": "Ovid2 ETL",
                "help": "The name a run has in the Spark web page.",
            },
            {
                "name": "master_url",
                "required": False,
                "help": (
                    "Only to use another Spark: its address, for example "
                    "spark://host:7077 or local[*]."
                ),
            },
            {
                "name": "spark.driver.memory",
                "required": False,
                "default": "32g",
                "help": ("Memory of the driver, the process that plans the work, for example 32g."),
            },
            {
                "name": "spark.driver.memoryOverhead",
                "required": False,
                "default": "4g",
                "help": "Extra memory of the driver, outside Java.",
            },
            {
                "name": "spark.driver.maxResultSize",
                "required": False,
                "default": "8g",
                "help": "The most data the driver collects at once.",
            },
            {
                "name": "spark.executor.memory",
                "required": False,
                "default": "48g",
                "help": "Memory of each worker process, for example 48g.",
            },
            {
                "name": "spark.executor.memoryOverhead",
                "required": False,
                "default": "8g",
                "help": "Extra memory of each worker process, outside Java.",
            },
            {
                "name": "spark.executor.cores",
                "required": False,
                "default": "8",
                "help": "CPU cores of each worker process.",
            },
            {
                "name": "spark.sql.shuffle.partitions",
                "required": False,
                "default": "200",
                "help": "Into how many parts rows are split when tables are joined or sorted.",
            },
            {
                "name": "spark.default.parallelism",
                "required": False,
                "default": "200",
                "help": "Into how many parts other work is split.",
            },
            {
                "name": "spark.sql.autoBroadcastJoinThreshold",
                "required": False,
                "default": "200m",
                "help": (
                    "Tables up to this size are copied to every worker for a join, "
                    "for example 200m."
                ),
            },
        ],
        "secrets": [],
    },
    "databricks_spark": {
        "args": [
            {
                "name": "workspace_url",
                "required": True,
                "help": (
                    "The web address of the workspace, for example "
                    "https://<workspace>.cloud.databricks.com."
                ),
            },
            {
                "name": "cluster_id",
                "required": False,
                "help": "The cluster that runs the work. Leave it empty for serverless.",
            },
            {
                "name": "serverless",
                "required": False,
                "widget": "bool",
                "default": "false",
                "help": "Use serverless compute instead of a cluster.",
            },
        ],
        "secrets": [
            {
                "name": "token",
                "required": True,
                "help": "A personal access token of the workspace.",
            },
        ],
    },
    "snowpark": {
        "args": [
            {
                "name": "connection",
                "required": False,
                # UI rule U2: a <select> over the saved Snowflake
                # connections — the web route resolves ``choices_from``.
                "widget": "choices",
                "choices_from": "connections:snowflake",
                "help": (
                    "The Snowflake storage account whose account, user and sign-in "
                    "this engine uses (recommended). Without one, fill in the "
                    "account, the user and a password or a private key."
                ),
            },
            {
                "name": "account",
                "required": False,
                "help": "The account identifier. Needed only without a storage account.",
            },
            {
                "name": "user",
                "required": False,
                "help": "The user Ovid2 signs in as. Needed only without a storage account.",
            },
            {
                "name": "warehouse",
                "required": False,
                "help": (
                    "The warehouse that runs the queries. Leave it empty to use the "
                    "one of the storage account."
                ),
            },
            {
                "name": "database",
                "required": False,
                "help": "Leave it empty to use the one of the storage account.",
            },
            {
                "name": "schema",
                "required": False,
                "help": "Leave it empty to use the one of the storage account.",
            },
            {
                "name": "role",
                "required": False,
                "help": (
                    "The role to work with. Leave it empty to use the one of the storage account."
                ),
            },
        ],
        "secrets": [
            {
                "name": "password",
                "required": False,
                "help": "Only without a storage account, for users who sign in with a password.",
            },
            {
                "name": "private_key",
                "required": False,
                "help": "Only without a storage account: the text of the RSA private key (PEM).",
                "multiline": True,
            },
        ],
    },
    "duckdb": {
        "args": [
            {
                "name": "threads",
                "required": False,
                "help": "CPU threads a run uses. Leave it empty to use them all.",
            },
            {
                "name": "memory_limit",
                "required": False,
                "help": (
                    "Memory a run uses before it writes to disk, for example 200GB. "
                    "Leave it empty for 75% of the server's memory."
                ),
            },
            {
                "name": "temp_directory",
                "required": False,
                "help": (
                    "The folder for what does not fit into memory. Leave it empty for "
                    "a folder of its own for each run."
                ),
            },
            {
                "name": "database_path",
                "required": False,
                "help": "A database file to work in. Leave it empty to work in memory.",
            },
            {
                "name": "preserve_insertion_order",
                "required": False,
                "widget": "bool",
                "default": "false",
                "help": (
                    "Keep the rows in the order of the input. This is slower and needs more memory."
                ),
            },
        ],
        "secrets": [],
    },
}


def list_engine_types() -> list[str]:
    """Return the sorted list of registered engine type names."""
    return sorted(_KNOWN_TYPES)


def engine_field_spec(type_name: str) -> dict[str, list[dict[str, Any]]]:
    """Return the ``{args, secrets}`` field spec for an engine type.

    Args:
        type_name: One of the keys in :data:`_KNOWN_TYPES`.

    Returns:
        Deep-copied dict with two list keys ``args`` and ``secrets``.

    Raises:
        KeyError: When ``type_name`` is unknown.
    """
    if type_name not in _FIELD_SPECS:
        raise KeyError(
            f"No field spec for engine type '{type_name}'. "
            f"Registered: {sorted(_FIELD_SPECS.keys())}."
        )
    spec = _FIELD_SPECS[type_name]
    return {
        "args": [dict(f) for f in spec.get("args", [])],
        "secrets": [dict(f) for f in spec.get("secrets", [])],
    }


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------


def _search_paths() -> list[Path]:
    """Return the ordered directories searched for engine JSONs (workspace-scoped)."""
    from ovid2.workspaces import search_dirs

    return search_dirs("engines", "OVID2_ENGINES_DIR")


def engines_dir() -> Path:
    """Return the active workspace's write target for engine files."""
    from ovid2.workspaces import write_dir

    return write_dir("engines", "OVID2_ENGINES_DIR")


def locate_engine(name: str) -> Path | None:
    """Return the on-disk path of an engine JSON, or ``None`` when absent."""
    for directory in _search_paths():
        candidate = directory / f"{name}.json"
        if candidate.is_file():
            return candidate
    return None


def list_available_engines() -> list[str]:
    """Return every engine name discoverable on the search path."""
    seen: set[str] = set()
    for directory in _search_paths():
        if not directory.is_dir():
            continue
        for entry in directory.iterdir():
            if entry.is_file() and entry.suffix == ".json" and not entry.stem.endswith("_sample"):
                seen.add(entry.stem)
    return sorted(seen)


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------


def engine_uses_workers(name: str | None) -> bool:
    """Return ``True`` when a run on engine ``name`` is sized by *Workers*.

    Only Spark-family engines start a Spark cluster sized by the job's
    *Workers* field. DuckDB (one host-sized container) and Snowpark
    (remote warehouse) have no worker count; every engine runs tables one
    at a time. Web-safe (no engine import). ``name`` is an engine config
    name or a bare type; ``None`` / ``""`` is the ``pyspark`` default. An
    unresolvable name keeps the historical Spark behaviour (``True``),
    matching ``ovid2 etl``'s cluster decision.
    """
    engine_type = resolve_engine_type(name)
    return engine_type is None or engine_family(engine_type) == "spark"


def resolve_engine_type(name: str | None) -> str | None:
    """Return the engine *type* a run's ``engine`` field resolves to.

    Mirrors :func:`ovid2.core.loaders.load_engine`'s lookup order
    (a named JSON config first, then a bare type name) without
    instantiating anything — safe for the web tier.

    Args:
        name: Engine config name or bare type (``None`` / ``""`` →
            ``pyspark``, the run default).

    Returns:
        The engine type (e.g. ``"snowpark"``), or ``None`` when the
        name is neither a readable config nor a known type.
    """
    engine_name = (name or "").strip() or "pyspark"
    try:
        return str(load_engine_config(engine_name)["type"])
    except (FileNotFoundError, ValueError, OSError, KeyError):
        pass
    return engine_name if engine_name in _KNOWN_TYPES else None


def load_engine_config(name: str) -> dict[str, Any]:
    """Load a JSON engine config by name.

    Args:
        name: Filename stem (no ``.json``).

    Returns:
        Parsed dict guaranteed to have ``type`` and ``args``.

    Raises:
        FileNotFoundError: When no candidate directory contains the file.
        ValueError: When the JSON body is invalid or missing required keys.
    """
    for directory in _search_paths():
        candidate = directory / f"{name}.json"
        if candidate.is_file():
            with candidate.open(encoding="utf-8") as fh:
                config = json.load(fh)
            break
    else:
        tried = ", ".join(str(d) for d in _search_paths())
        raise FileNotFoundError(f"Engine config '{name}.json' not found in any of: {tried}")

    if not isinstance(config, dict):
        raise ValueError(f"Engine config '{name}' must be a JSON object.")
    if "type" not in config:
        raise ValueError(f"Engine config '{name}' missing 'type'.")
    if config["type"] not in _KNOWN_TYPES:
        raise ValueError(
            f"Unknown engine type '{config['type']}' in '{name}'. "
            f"Registered: {sorted(_KNOWN_TYPES)}."
        )
    config.setdefault("args", {})
    if not isinstance(config["args"], dict):
        raise ValueError(f"Engine '{name}' has non-object 'args'.")

    # Refuse inline secrets — the whole point of the split is that the
    # engine file itself never carries credential material.
    secret_field_names = {f["name"] for f in engine_field_spec(config["type"])["secrets"]}
    inline = sorted(set(config["args"]) & secret_field_names)
    if inline:
        raise ValueError(
            f"Engine '{name}' has secret fields inline in 'args': "
            f"{inline}. Move them into a secret file and set 'secret_ref'."
        )
    return config


def resolve_secrets(config: dict[str, Any]) -> dict[str, Any]:
    """Return the secret payload referenced by ``config['secret_ref']``.

    Empty dict when the config has no ``secret_ref``. Raises when the
    reference exists but the file is missing.
    """
    ref = config.get("secret_ref")
    if not ref:
        return {}
    return _secrets_module.load_secret(str(ref))


__all__ = [
    "engine_field_spec",
    "engine_uses_workers",
    "engines_dir",
    "list_available_engines",
    "list_engine_types",
    "load_engine_config",
    "locate_engine",
    "resolve_secrets",
]
