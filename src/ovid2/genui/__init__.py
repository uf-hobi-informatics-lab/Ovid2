"""Generative UI: the closed catalogue of existing components the voice assistant may show.

Tier-neutral (stdlib + ``yaml`` + ``jsonschema``). See :mod:`ovid2.genui.catalogue`.
"""

from __future__ import annotations

from ovid2.genui.catalogue import (
    RENDER_TOOLS,
    Component,
    GenuiError,
    component_ids,
    get_component,
    load_components,
    prompt_block,
    validate_props,
)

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
