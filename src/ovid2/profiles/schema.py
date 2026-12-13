"""The profile JSON schema: build it, load it, validate a document against it.

The checked-in file ``resources/schemas/settings_profile.v1.json`` is
*generated* by :func:`build_schema` (``ovid2 profile schema --write``): the
``settings`` part comes from the ``GlobalSettings`` model and the ``runtime``
part from :mod:`ovid2.profiles.runtime_catalogue`, so neither is maintained by
hand. ``tests/contract/test_profiles_contract.py`` fails when the file is
stale. Both editors (web form, terminal form) are drawn from this schema.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

from ovid2.profiles.model import Issue
from ovid2.profiles.runtime_catalogue import RUNTIME_FIELDS

SCHEMA_FILE = "settings_profile.v1.json"
PROFILE_VERSION = 1
NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"

#: Deployment types the installer assists (``ovid2.installer.deployments``).
DEPLOYMENTS: tuple[str, ...] = ("trial", "user", "system", "dev")
SERVICE_MODES: tuple[str, ...] = ("systemd", "foreground", "off")

#: ``GlobalSettings`` fields no server code reads yet (the matching ``OVID2_*``
#: variable is used instead). Editors label them so nobody wonders why a
#: change had no effect. ``{model name: (field, ...)}``.
INERT_SETTINGS: dict[str, tuple[str, ...]] = {
    "SettingsUi": ("dashboard_poll_ms", "run_events_poll_ms"),
    "SettingsNotifications": ("smtp_host", "smtp_port", "smtp_from", "smtp_to", "smtp_secret_ref"),
    "SettingsRetention": ("event_log_days", "web_jobs_days"),
    "SettingsDefaults": ("workers",),
    "SettingsWorker": ("poll_interval_seconds",),
}

_JSON_TYPES = {"str": "string", "path": "string", "int": "integer", "choice": "string"}


def _strict(node: Any) -> None:
    """Forbid unknown keys on every object schema that lists its properties."""
    if isinstance(node, dict):
        if "properties" in node and "additionalProperties" not in node:
            node["additionalProperties"] = False
        for value in node.values():
            _strict(value)
    elif isinstance(node, list):
        for value in node:
            _strict(value)


def _runtime_schema() -> dict[str, Any]:
    root: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}
    for spec in RUNTIME_FIELDS:
        node = root
        parts = spec.path.split(".")
        for part in parts[:-1]:
            node = node["properties"].setdefault(
                part, {"type": "object", "properties": {}, "additionalProperties": False}
            )
        leaf: dict[str, Any] = {
            "type": [_JSON_TYPES[spec.type], "null"],
            "description": spec.help,
            "x-ovid2-env": spec.env,
            "x-ovid2-restart": list(spec.restart),
        }
        if spec.choices:
            leaf["enum"] = [*spec.choices, None]
        node["properties"][parts[-1]] = leaf
    return root


def _resource_schema(type_key: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    props: dict[str, Any] = {
        type_key: {"type": "string"},
        "args": {"type": "object"},
        "secret_ref": {
            "type": ["string", "null"],
            "description": "Name of the secrets file that holds this resource's credentials.",
        },
    }
    props.update(extra or {})
    return {
        "type": "object",
        "additionalProperties": {
            "type": "object",
            "required": [type_key],
            "properties": props,
            "additionalProperties": False,
        },
    }


def build_schema() -> dict[str, Any]:
    """Generate the profile schema from the live models and catalogues.

    Imports ``ovid2.web.models`` lazily (pydantic only), so merely importing
    this module stays tier-neutral.
    """
    from ovid2.web.models import GlobalSettings

    settings = GlobalSettings.model_json_schema()
    defs: dict[str, Any] = settings.pop("$defs", {})
    for model, fields in INERT_SETTINGS.items():
        for name in fields:
            prop = defs.get(model, {}).get("properties", {}).get(name)
            if isinstance(prop, dict):
                prop["x-ovid2-status"] = "inert"
    settings.pop("title", None)
    settings["description"] = "Global settings (settings.json). Omit `auth` to keep it as it is."
    defs["GlobalSettings"] = settings
    _strict(defs)

    services = {
        name: {"enum": list(SERVICE_MODES)} for name in ("web", "worker", "mcp", "scheduler")
    }
    schema: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_FILE,
        "title": "Ovid2 settings profile",
        "description": "One document for a whole installation. Never holds secret values.",
        "type": "object",
        "required": ["ovid2_profile"],
        "additionalProperties": False,
        "patternProperties": {"^x-": {}},
        "properties": {
            "ovid2_profile": {"const": PROFILE_VERSION},
            "name": {"type": "string", "pattern": NAME_PATTERN},
            "description": {"type": "string"},
            "install": {
                "type": "object",
                "description": "How this installation was set up (written by the installer).",
                "additionalProperties": False,
                "properties": {
                    "deployment": {"enum": list(DEPLOYMENTS)},
                    "service_user": {"type": "string"},
                    "prefix": {"type": "string"},
                    "run_selftest": {"type": "boolean"},
                    "services": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": services,
                    },
                },
            },
            "runtime": {
                **_runtime_schema(),
                "description": "Environment-driven settings. A change needs a restart.",
            },
            "settings": {"$ref": "#/$defs/GlobalSettings"},
            "packs": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"enabled": {"type": "array", "items": {"type": "string"}}},
            },
            "workspaces": {
                "type": "object",
                "description": "Per-workspace resources. Listed items are created or updated.",
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "connections": _resource_schema("type"),
                        "addresses": {"type": "object", "additionalProperties": {"type": "object"}},
                        "engines": _resource_schema("type"),
                        "llms": _resource_schema("provider", {"role": {"type": "string"}}),
                    },
                },
            },
        },
        "$defs": defs,
    }
    return schema


def render_schema() -> str:
    """Return the canonical text of the generated schema file."""
    return json.dumps(build_schema(), indent=2, sort_keys=True) + "\n"


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    """Load the checked-in schema (no model imports)."""
    ref = resources.files("ovid2.resources.schemas") / SCHEMA_FILE
    loaded: dict[str, Any] = json.loads(ref.read_text(encoding="utf-8"))
    return loaded


def format_path(parts: Any) -> str:
    """Join a jsonschema error path into the dotted form the editors use."""
    return ".".join(str(p) for p in parts) or "<root>"


def validate_doc(doc: Any) -> list[Issue]:
    """Validate a parsed profile against the schema.

    Returns:
        One ``error`` :class:`Issue` per violation, ordered by path.
    """
    from jsonschema import Draft202012Validator

    if not isinstance(doc, dict):
        return [Issue("<root>", "A profile is a YAML mapping.")]
    errors = sorted(
        Draft202012Validator(load_schema()).iter_errors(doc), key=lambda e: list(e.path)
    )
    return [Issue(format_path(e.path), str(e.message)) for e in errors]
