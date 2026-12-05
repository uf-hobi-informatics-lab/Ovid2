"""Contract: every pipeline run kind and engine type has a pipeline-card look.

The Atlas pipeline card draws a run config as a box-plot beam whose box
*shape* is the run kind and whose *fill* is the engine type
(``static/atlas/beam.js``). A new kind in ``ovid2.run_kinds`` needs an entry
in ``RUN_KIND_SHAPE`` (and a ``.shp-<shape>`` rule in ``ovid2.css``); a new
engine in ``config/engines.py::_KNOWN_TYPES`` needs an ``ENGINE_FILL``
entry whose variable is declared in the Atlas tokens.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

_STATIC = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web" / "static"
_BEAM_JS = _STATIC / "atlas" / "beam.js"
_CSS = _STATIC / "ovid2.css"


def _js_map(name: str) -> dict[str, str]:
    text = _BEAM_JS.read_text(encoding="utf-8")
    block = text[text.index(f"export const {name} = {{") :]
    block = block[: block.index("\n};")]
    return dict(re.findall(r'^\s{2}(\w+):\s*"([^"]+)"', block, re.M))


def test_every_run_kind_has_a_shape() -> None:
    """Each configurable run kind maps to a shape that has a CSS rule."""
    from ovid2.run_kinds import all_kinds

    shapes = _js_map("RUN_KIND_SHAPE")
    css = _CSS.read_text(encoding="utf-8")
    for kind in all_kinds():
        assert kind in shapes, f"beam.js RUN_KIND_SHAPE has no shape for run kind {kind!r}"
        assert f".atl-shp.shp-{shapes[kind]}" in css, f"ovid2.css has no .shp-{shapes[kind]} rule"
    assert ".atl-shp.shp-box" in css  # the fallback for an unregistered kind


def test_every_engine_type_has_a_fill() -> None:
    """Each registered engine type maps to a declared --atl-e-* fill."""
    from ovid2.config.engines import _KNOWN_TYPES

    fills = _js_map("ENGINE_FILL")
    css = _CSS.read_text(encoding="utf-8")
    for engine_type in _KNOWN_TYPES:
        assert engine_type in fills, f"beam.js ENGINE_FILL has no fill for engine {engine_type!r}"
        assert f"{fills[engine_type]}:" in css, f"{fills[engine_type]} is not declared in ovid2.css"
    assert "--atl-e-none:" in css
