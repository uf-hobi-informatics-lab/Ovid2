"""Contract: the workflow pages never cut text off with dots.

Every component on ``/workflows`` (cards and thumbnails), the canvas editor
and the run view grows until its whole text fits: ``workflow_graph.js``
measures each label (``measure`` / ``textWidth``) and sizes the step, trigger
and link chip from it, and the stage scrolls when the graph is larger than the
page. Cutting a label by character count, or with ``text-overflow:
ellipsis``, brings the unreadable "pcornet_to_om…" boxes back.

The scan:

* the workflow scripts contain no ellipsis literal (``…`` / ``\\u2026`` /
  ``"..."``) and the graph module has no ``clip(`` helper;
* no ``.wf-*`` rule in ``ovid2.css`` declares ``text-overflow``;
* the canvas templates wrap the ``<svg>`` in the scrolling element the script
  sizes it for (``data-wf-scroll``), and its rule scrolls;
* the Navigator lane board (``/navigator``) follows the same rule: none of
  the parts drawn on a line (:data:`_BOARD_PARTS`) declares ``text-overflow``,
  no container query drops parts of a narrow card, a workflow's steps are
  ``max-content`` wide and ``.atlas-lanes`` scrolls sideways.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_WEB = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web"
_STATIC = _WEB / "static"
_TEMPLATES = _WEB / "templates"

_SCRIPTS = (
    "workflow_graph.js",
    "workflow_canvas.js",
    "workflow_run.js",
    "workflows.js",
    "workflow_conditions.js",
)
_CANVAS_TEMPLATES = ("workflow_editor.html", "workflow_run.html")

#: A string literal that is, or ends with, an ellipsis.
_ELLIPSIS = re.compile(r"""\\u2026|\u2026|\.\.\.["'`]""")
_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")


def _code(text: str) -> str:
    """Return ``text`` without ``/* … */`` and ``// …`` comments."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", text)


@pytest.mark.parametrize("name", _SCRIPTS)
def test_workflow_scripts_do_not_truncate(name: str) -> None:
    """No workflow script shortens a label with an ellipsis."""
    code = _code((_STATIC / name).read_text(encoding="utf-8"))
    hits = [m.group(0) for m in _ELLIPSIS.finditer(code)]
    assert not hits, (
        f"{name} cuts text with an ellipsis ({hits}); size the component from measure() instead"
    )


def test_graph_module_measures_instead_of_clipping() -> None:
    """The graph module sizes components from their text and has no clip helper."""
    code = _code((_STATIC / "workflow_graph.js").read_text(encoding="utf-8"))
    assert "function clip(" not in code
    assert "export function measure(" in code
    assert "export function textWidth(" in code


def test_workflow_css_has_no_ellipsis() -> None:
    """No ``.wf-*`` rule hides overflowing text behind dots."""
    css = _code((_STATIC / "ovid2.css").read_text(encoding="utf-8"))
    bad = [
        " ".join(sel.split())
        for sel, body in _CSS_RULE.findall(css)
        if ".wf-" in sel and "text-overflow" in body
    ]
    assert not bad, f"workflow rules must wrap or grow, not cut text: {bad}"


def test_canvas_scrolls() -> None:
    """The canvas sits in a scrolling element, so a wide workflow gets a scroll bar."""
    for name in _CANVAS_TEMPLATES:
        html = (_TEMPLATES / name).read_text(encoding="utf-8")
        assert re.search(r"data-wf-scroll>\s*<svg[^>]*data-wf-canvas", html), name
    css = _code((_STATIC / "ovid2.css").read_text(encoding="utf-8"))
    rules = {" ".join(sel.split()): body for sel, body in _CSS_RULE.findall(css)}
    assert "overflow: auto" in rules.get(".wf-scroll", "")


#: Selectors of the parts drawn on a Navigator line (not the dock).
_BOARD_PARTS = (
    ".atl-c-name",
    ".atl-bpart",
    ".atl-loc",
    ".atl-trig",
    ".atl-lane-name",
    ".atl-wf-meta",
    ".atl-wf-folded",
    ".atl-name",
    ".atl-sub",
    ".atl-past",
    ".atl-past-step",
    ".atl-past-btn",
    ".atl-empty-cell",
)


def test_navigator_board_text_is_not_cut() -> None:
    """No part of a Navigator line hides its text behind dots."""
    css = _code((_STATIC / "ovid2.css").read_text(encoding="utf-8"))
    bad = [
        " ".join(sel.split())
        for sel, body in _CSS_RULE.findall(css)
        if "text-overflow" in body
        and any(re.search(re.escape(part) + r"(?![\w-])", sel) for part in _BOARD_PARTS)
    ]
    assert not bad, f"Navigator parts must be as wide as their text: {bad}"
    assert "@container atlpipe" not in css, (
        "narrow-card rules hid parts of a line; the board scrolls instead"
    )


def test_navigator_board_scrolls_sideways() -> None:
    """The lane board scrolls horizontally and a workflow's steps keep their width."""
    css = _code((_STATIC / "ovid2.css").read_text(encoding="utf-8"))
    rules: dict[str, str] = {}
    for sel, body in _CSS_RULE.findall(css):
        key = " ".join(sel.split())
        rules[key] = rules.get(key, "") + " " + " ".join(body.split())
    assert "overflow-x: auto" in rules.get(".atlas-lanes", "")
    assert "repeat(var(--cols, 1), max-content)" in rules.get(".atl-dag", "")
    assert "position: sticky" in rules.get(".atl-wf-head", "")
    js = (_STATIC / "atlas" / "atlas.js").read_text(encoding="utf-8")
    assert "--wf-head-w" in js and "--wf-board-w" in js
