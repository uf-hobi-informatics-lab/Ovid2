"""Agent Ovid fills forms and presses view controls; only a person saves.

No assistant browser code may submit a form or forge a submit event:
``llm_panel.js`` (UI actions), ``assistant_form.js`` (fill_form),
``assistant_draft.js`` (draft mode), ``assistant_plan.js`` and
``assistant_controls.js`` (press_control). The one place a control is
activated is ``activate()`` in ``assistant_controls.js``: a single
synthetic click, only on a ``type="button"`` button, a checkbox / radio or
a tab, and only on controls the page marks ``data-assistant-control``
(Save / Run / Delete are marked off — test_assistant_control_coverage.py). The server side of the
rule is the ``human_saves`` refusal and its pre-check
(``operations.yaml: form_precheck``).

ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web" / "static"
_FILES = (
    "llm_panel.js",
    "assistant_form.js",
    "assistant_draft.js",
    "assistant_plan.js",
    "assistant_controls.js",
)
_FORBIDDEN = (
    re.compile(r"\.submit\s*\("),
    re.compile(r"\.requestSubmit\s*\("),
    re.compile(r"new\s+(Submit)?Event\s*\(\s*[\"']submit[\"']"),
    re.compile(r"\.click\s*\("),
)


def _code(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", text)


@pytest.mark.contract
@pytest.mark.parametrize("name", _FILES)
def test_assistant_code_never_submits(name: str) -> None:
    code = _code(_STATIC / name)
    hits = [p.pattern for p in _FORBIDDEN if p.search(code)]
    assert not hits, f"{name} may not submit or click on the user's behalf: {hits}"


@pytest.mark.contract
def test_save_is_refused_while_a_form_is_open() -> None:
    from ovid2.agent_tools.operations import REFUSAL_CODES, load_operations, precheck

    assert "human_saves" in REFUSAL_CODES
    fp = load_operations().form_precheck
    assert fp is not None and fp.code == "human_saves"
    for text in ("save", "Save it.", "ok, press save", "submit the form"):
        assert precheck(text, form_open=True) == "human_saves", text
        assert precheck(text) is None, text


@pytest.mark.contract
def test_one_activation_point_never_a_submit_button() -> None:
    """Only assistant_controls.js activates, once, and never a submit button."""
    for name in _FILES:
        code = _code(_STATIC / name)
        hits = len(re.findall(r"new\s+(Mouse|Pointer)Event\s*\(", code))
        if name == "assistant_controls.js":
            assert hits == 1, f"{name}: exactly one synthetic click (activate), found {hits}"
        else:
            assert hits == 0, f"{name} may not synthesise clicks"
    code = _code(_STATIC / "assistant_controls.js")
    body = re.search(r"function activate\(el\) \{(.*?)\n  \}", code, re.S)
    assert body, "activate() not found"
    assert 'el.type === "button"' in body.group(1) and "new MouseEvent(" in body.group(1)
    assert 'throw new Error("not a button")' in body.group(1)
