"""Generative-UI component catalogue loader (tier-neutral).

One YAML file, ``resources/genui/components.yaml``, lists the existing
components Agent Ovid may show in voice mode. Each component has a
JSON schema for its props (``resources/schemas/genui/<id>.v1.json``).
Both tiers read the catalogue:

- the **LLM executor** (``ovid2.llm.tool_loop``) checks a
  ``render_component`` call against the props schema before it emits a
  ``ui_component`` event, and lists the components in the voice prompt;
- the **web tier** (``ovid2.web.services.genui_svc``) checks the props
  again, then every reference against live names and the user's role,
  before it renders the existing partial.

The rule baked into the shape: the model *points* (names, ids), the server
*fills facts*. A prop is a reference or a closed value, never display
text, so the model cannot invent a status, a count or a widget.

This module imports only the stdlib, ``yaml`` and ``jsonschema`` so it
sits below both tiers (``test_llm_tier_isolation.py``,
``test_tier_import_closure.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import cache, lru_cache
from importlib import resources
from typing import Any

import yaml
from jsonschema import Draft202012Validator

__all__ = [
    "RENDER_TOOLS",
    "Component",
    "GenuiError",
    "component_ids",
    "get_component",
    "load_components",
    "prompt_block",
    "validate_props",
]


#: Agent tools that draw a component (catalogue.yaml; voice mode only).
RENDER_TOOLS: frozenset[str] = frozenset({"render_component"})


class GenuiError(ValueError):
    """A component call that must not be drawn.

    Attributes:
        code: Short machine code (``unknown_component`` / ``invalid_props`` /
            ``unknown_reference`` / ``not_allowed`` / ``not_found``).
        message: Human-readable reason (safe to show and to feed back to the
            model; it never echoes row values).
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Component:
    """One catalogue entry.

    Attributes:
        id: Component id (also the partial's name, ``genui/_<id>.html``).
        label: Short human label.
        summary: Model-facing description (when to use it).
        capability: Capability the *user's own* role must hold to see it.
        choices: Prop name → live-name source (``addresses``, ``workflows``…).
        schema: JSON schema of the props.
    """

    id: str
    label: str
    summary: str
    capability: str
    choices: dict[str, str] = field(default_factory=dict)
    schema: dict[str, Any] = field(default_factory=dict)

    @property
    def props(self) -> tuple[str, ...]:
        """Prop names the schema declares, in order."""
        return tuple((self.schema.get("properties") or {}).keys())

    @property
    def required(self) -> tuple[str, ...]:
        """Props the schema always requires."""
        return tuple(self.schema.get("required") or ())


def _resource_text(*parts: str) -> str:
    node = resources.files("ovid2.resources")
    for part in parts:
        node = node / part
    return node.read_text(encoding="utf-8")


def _schema(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_resource_text("schemas", "genui", f"{name}.v1.json"))
    return loaded


def _errors(validator: Draft202012Validator, doc: Any) -> list[str]:
    out: list[str] = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "(root)"
        out.append(f"{where}: {err.message}")
    return out


@lru_cache(maxsize=1)
def _load() -> tuple[Component, ...]:
    raw = yaml.safe_load(_resource_text("genui", "components.yaml"))
    problems = _errors(Draft202012Validator(_schema("components")), raw)
    if problems:
        raise GenuiError("bad_catalogue", "components.yaml: " + "; ".join(problems))
    comps: list[Component] = []
    seen: set[str] = set()
    for entry in raw["components"]:
        cid = str(entry["id"])
        if cid in seen:
            raise GenuiError("bad_catalogue", f"duplicate component '{cid}'")
        seen.add(cid)
        schema = _schema(cid)
        Draft202012Validator.check_schema(schema)
        if schema.get("additionalProperties") is not False:
            raise GenuiError("bad_catalogue", f"{cid}: props schema must be closed")
        choices = {str(k): str(v) for k, v in (entry.get("choices") or {}).items()}
        unknown = set(choices) - set((schema.get("properties") or {}).keys())
        if unknown:
            raise GenuiError("bad_catalogue", f"{cid}: choices for unknown props {sorted(unknown)}")
        comps.append(
            Component(
                id=cid,
                label=str(entry["label"]),
                summary=" ".join(str(entry["summary"]).split()),
                capability=str(entry["capability"]),
                choices=choices,
                schema=schema,
            )
        )
    return tuple(comps)


def load_components() -> tuple[Component, ...]:
    """Return every catalogue component (cached).

    Raises:
        GenuiError: ``bad_catalogue`` when the YAML or a schema is malformed.
    """
    return _load()


def component_ids() -> tuple[str, ...]:
    """Component ids, in catalogue order."""
    return tuple(c.id for c in load_components())


def get_component(component_id: str) -> Component | None:
    """Return the component called ``component_id`` (``None`` when unknown)."""
    for comp in load_components():
        if comp.id == component_id:
            return comp
    return None


@cache
def _validator(component_id: str) -> Draft202012Validator:
    comp = get_component(component_id)
    assert comp is not None
    return Draft202012Validator(comp.schema)


def validate_props(component_id: str, props: Any) -> tuple[Component, dict[str, Any]]:
    """Check ``props`` against the component's schema (shape only).

    Live names, capabilities and facts are the web tier's job
    (``genui_svc``); this check is the same in both tiers.

    Returns:
        ``(component, props)`` with ``props`` copied.

    Raises:
        GenuiError: ``unknown_component`` or ``invalid_props``.
    """
    comp = get_component(str(component_id or ""))
    if comp is None:
        known = ", ".join(component_ids())
        raise GenuiError(
            "unknown_component", f"unknown component '{component_id}'; use one of: {known}"
        )
    if not isinstance(props, dict):
        raise GenuiError("invalid_props", f"{comp.id}: props must be an object")
    problems = _errors(_validator(comp.id), props)
    if problems:
        raise GenuiError("invalid_props", f"{comp.id}: " + "; ".join(problems[:5]))
    return comp, dict(props)


def prompt_block() -> str:
    """Model-facing list of the components and their props (for the voice prompt)."""
    lines: list[str] = []
    for comp in load_components():
        props = []
        for name in comp.props:
            spec = (comp.schema.get("properties") or {}).get(name) or {}
            mark = "" if name in comp.required else "?"
            enum = spec.get("enum")
            props.append(f"{name}{mark}" + (f"={'|'.join(enum)}" if enum else ""))
        lines.append(f"- {comp.id}({', '.join(props)}): {comp.summary}")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.stdout.write(prompt_block() + "\n")
