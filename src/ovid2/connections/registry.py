"""Connector registry and JSON-schema-shaped field spec catalogue.

Two responsibilities:

1. Map short type names (``disc``, ``snowflake``, …) to dotted class
   paths; the loader imports lazily so a missing driver only errors
   out when the operator actually asks for that type.
2. Publish a **field spec catalogue** describing the shape of each
   connector's form: which keys go into ``args`` (non-secret) and
   which into ``secrets`` (mode-0o600). The web UI and MCP tools
   consume this to render the dynamic form and validate submissions.

The catalogue deliberately duplicates the shape information that the
concrete class also knows (e.g. that a Snowflake connection wants an
``account`` argument). That duplication is the price of keeping the
loader-side registry independent of the class-side imports: the
control-panel process must not import Spark just to enumerate the
Snowflake fields.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from ovid2.drivers._choices import (
    FILE_FORMATS,
    MOUNT_MODES,
    MSSQL_ENCRYPT,
    MSSQL_TRUST_CERT,
    POSTGRES_SSLMODES,
    S3_SIGNATURE_VERSIONS,
    SNOWFLAKE_AUTHENTICATORS,
)

if TYPE_CHECKING:
    from ovid2.connections.base import BaseConnection

# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

#: Type name → dotted class path.
CONNECTION_TYPE_MAP: dict[str, str] = {
    "disc": "ovid2.drivers.disc.DiscConnection",
    "snowflake": "ovid2.drivers.snowflake.SnowflakeConnection",
    "s3": "ovid2.drivers.s3.S3Connection",
    "azure_blob": "ovid2.drivers.azure_blob.AzureBlobConnection",
    "access": "ovid2.drivers.access.AccessConnection",
    "gcs": "ovid2.connections.gcs.GcsConnection",
    "databricks": "ovid2.connections.databricks.DatabricksConnection",
    "postgres": "ovid2.connections.postgres.PostgresConnection",
    "mssql": "ovid2.connections.mssql.MssqlConnection",
}


def load_connection_class(type_name: str) -> type[BaseConnection]:
    """Import and return the class registered under ``type_name``.

    Args:
        type_name: One of the keys in :data:`CONNECTION_TYPE_MAP`.

    Returns:
        The concrete :class:`BaseConnection` subclass.

    Raises:
        KeyError: When ``type_name`` is not registered.
    """
    if type_name not in CONNECTION_TYPE_MAP:
        raise KeyError(
            f"Unknown connection type '{type_name}'. "
            f"Registered: {sorted(CONNECTION_TYPE_MAP.keys())}."
        )
    module_path, class_name = CONNECTION_TYPE_MAP[type_name].rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, class_name)  # type: ignore[no-any-return]


def list_connection_types() -> list[str]:
    """Return the sorted list of registered connector type names."""
    return sorted(CONNECTION_TYPE_MAP.keys())


# ---------------------------------------------------------------------------
# Field spec catalogue
# ---------------------------------------------------------------------------

#: Per-type description of the form fields the UI should render.
#:
#: Each entry is a dict with keys:
#:
#: - ``args`` — list of non-secret field descriptors (dicts with
#:   ``name``, ``required``, ``default``, ``help``, optional ``multiline``).
#: - ``secrets`` — same shape but stored via :mod:`ovid2.config.secrets`.
#: - ``note`` (optional, string) — connector-level guidance rendered
#:   above the form in the UI (e.g. "leave secrets blank to use the
#:   host's managed identity").
_FIELD_SPECS: dict[str, dict[str, Any]] = {
    "disc": {
        "args": [
            {
                "name": "host_path",
                "required": True,
                "widget": "path_picker",
                "help": (
                    "The full path of the folder on this server. Runs can use this "
                    "folder and everything in it."
                ),
            },
            {
                "name": "container_path",
                "required": False,
                "help": (
                    "Where a run sees the folder. Leave it empty to use the same path "
                    "as on the server."
                ),
            },
            {
                "name": "mount_mode",
                "required": False,
                "widget": "choices",
                "choices": list(MOUNT_MODES),
                "default": "rw",
                "help": ("Read and write for outputs. Read only for input that must never change."),
            },
        ],
        "secrets": [],
        "note": (
            "Runs work inside a container. The folders of the storage accounts a run "
            "uses are made available there."
        ),
    },
    "snowflake": {
        "args": [
            {
                "name": "account",
                "required": True,
                "help": "The account identifier, for example myorg-myaccount.",
            },
            {"name": "user", "required": True, "help": "The user Ovid2 signs in as."},
            {
                "name": "warehouse",
                "required": False,
                "help": (
                    "The warehouse that runs the queries. Leave it empty to use the user's own."
                ),
            },
            {
                "name": "role",
                "required": False,
                "help": "The role to work with. Leave it empty to use the user's own.",
            },
            {
                "name": "authenticator",
                "required": False,
                "widget": "choices",
                "choices": list(SNOWFLAKE_AUTHENTICATORS),
                "help": "How to sign in. Leave it empty for Snowflake's default.",
            },
            {
                "name": "credentials_dir",
                "required": False,
                "default": "/usr/include/rsa",
                "help": "The folder with the private key and its passphrase.",
            },
            {
                "name": "private_key_file",
                "required": False,
                "default": "rsa_key.p8",
                "help": "The name of the private key file (.p8) in that folder.",
            },
            {
                "name": "private_key_passphrase_file",
                "required": False,
                "default": "credentials",
                "help": (
                    "The name of the file with the key's passphrase in that folder. "
                    "Leave it empty when the key has none."
                ),
            },
        ],
        "secrets": [
            {
                "name": "password",
                "required": False,
                "help": (
                    "Only for users who sign in with a password. Leave it empty when you use a key."
                ),
            },
        ],
    },
    "s3": {
        "args": [
            {
                "name": "region",
                "required": True,
                "help": "The AWS region of the buckets, for example us-east-1.",
            },
            {
                "name": "endpoint_url",
                "required": False,
                "help": (
                    "Only for a service that is not Amazon's own but works like S3: "
                    "its web address."
                ),
            },
            {
                "name": "bucket_default",
                "required": False,
                "help": "Used when a location does not name a bucket.",
            },
            {
                "name": "signature_version",
                "required": False,
                "widget": "choices",
                "choices": list(S3_SIGNATURE_VERSIONS),
                "help": (
                    "How requests are signed: s3v4 for AWS, s3 for old services that work like S3."
                ),
            },
        ],
        "secrets": [
            {"name": "aws_access_key_id", "required": True, "help": "The ID of the access key."},
            {
                "name": "aws_secret_access_key",
                "required": True,
                "help": "The secret part of the access key.",
            },
            {"name": "aws_session_token", "required": False, "help": "Only for temporary keys."},
        ],
    },
    "azure_blob": {
        "args": [
            {
                "name": "account_name",
                "required": False,
                "help": (
                    "The name of the storage account in Azure. Needed unless you give "
                    "a connection string."
                ),
            },
            {
                "name": "container_default",
                "required": False,
                "help": (
                    "Used when a location does not name a container. The test also looks into it."
                ),
            },
            {
                "name": "endpoint_suffix",
                "required": False,
                "help": (
                    "Only for national clouds, for example core.usgovcloudapi.net. "
                    "Leave it empty for core.windows.net."
                ),
            },
        ],
        "secrets": [
            {
                "name": "connection_string",
                "required": False,
                "help": "The whole connection string from the Azure portal (Access keys).",
            },
            {
                "name": "account_key",
                "required": False,
                "help": "A key of the storage account from the Azure portal (Access keys).",
            },
            {
                "name": "sas_token",
                "required": False,
                "help": (
                    "A shared access signature, with or without the question mark at its start."
                ),
            },
            {
                "name": "tenant_id",
                "required": False,
                "help": "The Azure tenant. It goes with the client ID and the client secret.",
            },
            {
                "name": "client_id",
                "required": False,
                "help": (
                    "The ID of the app that signs in. It goes with the tenant ID and "
                    "the client secret."
                ),
            },
            {
                "name": "client_secret",
                "required": False,
                "help": "The secret of that app.",
            },
        ],
        "note": (
            "Fill in one way to sign in. With none, Ovid2 uses the managed identity "
            "of this server. With several, the first of these is used: connection "
            "string, account key, SAS token, client secret."
        ),
    },
    "access": {
        "args": [
            {
                "name": "host_path",
                "required": True,
                "widget": "path_picker",
                "help": "The full path of the folder with the Access files on this server.",
            },
            {
                "name": "container_path",
                "required": False,
                "help": (
                    "Where a run sees the folder. Leave it empty to use the same path "
                    "as on the server."
                ),
            },
            {
                "name": "mount_mode",
                "required": False,
                "widget": "choices",
                "choices": list(MOUNT_MODES),
                "default": "ro",
                "help": "Read only is enough, because Ovid2 never writes to Access files.",
            },
        ],
        "secrets": [],
        "note": (
            "Reads Microsoft Access files (.accdb and .mdb). Each table a person made "
            "in a file becomes a table; the tables Access keeps for itself are left "
            "out."
        ),
    },
    "gcs": {
        "args": [
            {"name": "project_id", "required": True, "help": "The ID of the Google Cloud project."},
            {
                "name": "bucket_default",
                "required": False,
                "help": "Used when a location does not name a bucket.",
            },
        ],
        "secrets": [
            {
                "name": "service_account_json",
                "required": True,
                "help": "The whole JSON key of the service account.",
                "multiline": True,
            },
        ],
    },
    "databricks": {
        "args": [
            {
                "name": "host",
                "required": True,
                "help": "The web address of the workspace, starting with https://.",
            },
            {
                "name": "http_path",
                "required": True,
                "help": (
                    "The HTTP path of the SQL warehouse. Databricks shows it under "
                    "Connection details."
                ),
            },
            {
                "name": "catalog",
                "required": False,
                "help": "Used when a location does not name a catalog.",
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
    "postgres": {
        "args": [
            {
                "name": "host",
                "required": True,
                "help": "The name or address of the database server.",
            },
            {
                "name": "port",
                "required": False,
                "default": 5432,
                "help": "The port of the server. Leave it empty for 5432.",
            },
            {
                "name": "database",
                "required": True,
                "help": "Used when a location does not name a database.",
            },
            {"name": "user", "required": True, "help": "The user Ovid2 signs in as."},
            {
                "name": "sslmode",
                "required": False,
                "widget": "choices",
                "choices": list(POSTGRES_SSLMODES),
                "help": (
                    "How strictly the connection is encrypted. Leave it empty for "
                    "prefer, which encrypts when the server can."
                ),
            },
        ],
        "secrets": [
            {"name": "password", "required": True, "help": "The password of that user."},
        ],
    },
    "mssql": {
        "args": [
            {
                "name": "host",
                "required": True,
                "help": "The name or address of the database server.",
            },
            {
                "name": "port",
                "required": False,
                "default": 1433,
                "help": "The port of the server. Leave it empty for 1433.",
            },
            {
                "name": "database",
                "required": True,
                "help": "Used when a location does not name a database.",
            },
            {"name": "user", "required": True, "help": "The user Ovid2 signs in as."},
            {
                "name": "encrypt",
                "required": False,
                "widget": "choices",
                "choices": list(MSSQL_ENCRYPT),
                "help": "Whether the connection is encrypted. Leave it empty for yes.",
            },
            {
                "name": "trust_server_certificate",
                "required": False,
                "widget": "choices",
                "choices": list(MSSQL_TRUST_CERT),
                "help": "Accept a certificate that cannot be checked. Leave it empty for no.",
            },
        ],
        "secrets": [
            {"name": "password", "required": True, "help": "The password of that user."},
        ],
    },
}


def connection_field_spec(type_name: str) -> dict[str, Any]:
    """Return the ``{args, secrets, note}`` field spec for a connector type.

    Args:
        type_name: One of the keys in :data:`CONNECTION_TYPE_MAP`.

    Returns:
        A dict with three keys:

        - ``args`` — list of non-secret field descriptors.
        - ``secrets`` — list of secret field descriptors (values live in
          ``secrets.d/*.json`` on-disk, mode ``0o600``).
        - ``note`` — optional connector-level guidance string, ``None``
          when the connector has no top-level note.

    Raises:
        KeyError: When ``type_name`` is not registered.
    """
    if type_name not in _FIELD_SPECS:
        raise KeyError(
            f"No field spec for connection type '{type_name}'. "
            f"Registered: {sorted(_FIELD_SPECS.keys())}."
        )
    # Shallow copy so callers cannot mutate the module-level catalogue.
    spec = _FIELD_SPECS[type_name]
    args_field = spec.get("args", [])
    secrets_field = spec.get("secrets", [])
    note_field = spec.get("note")
    return {
        "args": [dict(f) for f in args_field] if isinstance(args_field, list) else [],
        "secrets": [dict(f) for f in secrets_field] if isinstance(secrets_field, list) else [],
        "note": str(note_field) if isinstance(note_field, str) else None,
    }


# ---------------------------------------------------------------------------
# Location field spec catalogue
# ---------------------------------------------------------------------------

#: Per-type description of the *location* fields — the small payload a
#: W7 address carries on top of a connection ("the point in the
#: dimension"). Mirrors the shape of :data:`_FIELD_SPECS` but with a
#: single ``fields`` list per type, since locations never carry
#: secrets: credentials always live on the connection.
#:
#: Each field descriptor is a dict with keys:
#:
#: - ``name`` — payload key stored under ``location`` in the JSON.
#: - ``required`` — whether the field must be non-empty.
#: - ``type`` (optional) — ``str`` (default), ``bool``, or ``int``.
#:   Consumed by the HTML form renderer to pick the input widget.
#: - ``default`` (optional) — placeholder / initial value.
#: - ``help`` — one-line description shown next to the input.
_LOCATION_SPECS: dict[str, list[dict[str, Any]]] = {
    "disc": [
        {
            "name": "path",
            "required": False,
            "type": "str",
            "help": (
                "The folder below the storage account's own folder. Leave it empty to "
                "use that folder itself."
            ),
        },
        {
            "name": "format",
            "required": False,
            "type": "str",
            "widget": "choices",
            "choices": list(FILE_FORMATS),
            "default": "parquet",
            "help": "How the files are stored.",
        },
        {
            "name": "lowercase_columns",
            "required": False,
            "type": "bool",
            "help": "Read every column name in lower case.",
        },
        {
            "name": "single_file",
            "required": False,
            "type": "bool",
            "default": True,
            "help": "Only for CSV: write each table as one file instead of many parts.",
        },
    ],
    "snowflake": [
        {
            "name": "database",
            "required": True,
            "type": "str",
            "help": "The database with the tables.",
        },
        {
            "name": "schema",
            "required": False,
            "type": "str",
            "help": "The schema with the tables. Leave it empty to use the default one.",
        },
    ],
    "s3": [
        {
            "name": "bucket",
            "required": False,
            "type": "str",
            "help": "Leave it empty to use the default bucket of the storage account.",
        },
        {
            "name": "path",
            "required": False,
            "type": "str",
            "help": "The folder in the bucket. Leave it empty to use all of it.",
        },
        {
            "name": "format",
            "required": False,
            "type": "str",
            "widget": "choices",
            "choices": list(FILE_FORMATS),
            "default": "parquet",
            "help": "How the files are stored.",
        },
        {
            "name": "single_file",
            "required": False,
            "type": "bool",
            "default": False,
            "help": "Only for CSV: write each table as one file instead of many parts.",
        },
    ],
    "azure_blob": [
        {
            "name": "container",
            "required": False,
            "type": "str",
            "help": "Leave it empty to use the default container of the storage account.",
        },
        {
            "name": "path",
            "required": False,
            "type": "str",
            "help": "The folder in the container. Leave it empty to use all of it.",
        },
        {
            "name": "format",
            "required": False,
            "type": "str",
            "widget": "choices",
            "choices": list(FILE_FORMATS),
            "default": "parquet",
            "help": "How the files are stored.",
        },
        {
            "name": "single_file",
            "required": False,
            "type": "bool",
            "default": False,
            "help": "Only for CSV: write each table as one file instead of many parts.",
        },
    ],
    "access": [
        {
            "name": "path",
            "required": True,
            "type": "str",
            "help": "The Access file (.accdb or .mdb), below the storage account's folder.",
        },
        {
            "name": "tables",
            "required": False,
            "type": "str",
            "help": "Only these tables, separated by commas. Leave it empty to read them all.",
        },
        {
            "name": "exclude_tables",
            "required": False,
            "type": "str",
            "help": "Leave these tables out, separated by commas.",
        },
        {
            "name": "lowercase_columns",
            "required": False,
            "type": "bool",
            "help": "Read every column name in lower case.",
        },
    ],
    "gcs": [
        {
            "name": "bucket",
            "required": False,
            "type": "str",
            "help": "Leave it empty to use the default bucket of the storage account.",
        },
        {
            "name": "path",
            "required": False,
            "type": "str",
            "help": "The folder in the bucket. Leave it empty to use all of it.",
        },
        {
            "name": "format",
            "required": False,
            "type": "str",
            "widget": "choices",
            "choices": list(FILE_FORMATS),
            "default": "parquet",
            "help": "How the files are stored.",
        },
        {
            "name": "single_file",
            "required": False,
            "type": "bool",
            "default": False,
            "help": (
                "Only for CSV: write each table as one file instead of many parts. "
                "Only Snowpark can do this here."
            ),
        },
    ],
    "databricks": [
        {
            "name": "catalog",
            "required": False,
            "type": "str",
            "help": "Leave it empty to use the catalog of the storage account.",
        },
        {
            "name": "schema",
            "required": False,
            "type": "str",
            "help": "The schema with the tables. Leave it empty to use the default one.",
        },
    ],
    "postgres": [
        {
            "name": "database",
            "required": False,
            "type": "str",
            "help": "Leave it empty to use the database of the storage account.",
        },
        {
            "name": "schema",
            "required": False,
            "type": "str",
            "help": "The schema with the tables. Leave it empty to use the default one.",
        },
    ],
    "mssql": [
        {
            "name": "database",
            "required": False,
            "type": "str",
            "help": "Leave it empty to use the database of the storage account.",
        },
        {
            "name": "schema",
            "required": False,
            "type": "str",
            "help": "The schema with the tables. Leave it empty to use the default one.",
        },
    ],
}


def location_field_spec(type_name: str) -> list[dict[str, Any]]:
    """Return the location-field descriptors for a connector type.

    The list describes what the *address* form should ask the operator
    for when the underlying connection is of ``type_name``. Locations
    never carry credentials — every secret lives on the connection.

    Args:
        type_name: One of the keys in :data:`CONNECTION_TYPE_MAP`.

    Returns:
        A shallow-copied list of field descriptor dicts. Never
        ``None`` — connectors with no per-address knobs return an
        empty list.

    Raises:
        KeyError: When ``type_name`` is not registered.
    """
    if type_name not in _LOCATION_SPECS:
        raise KeyError(
            f"No location spec for connection type '{type_name}'. "
            f"Registered: {sorted(_LOCATION_SPECS.keys())}."
        )
    return [dict(f) for f in _LOCATION_SPECS[type_name]]
