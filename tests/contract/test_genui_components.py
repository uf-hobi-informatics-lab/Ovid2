"""Generative UI stays closed: pick an existing component, never make UI.

ADR: the adr-voice-genui design note.

- Every catalogue component has a closed props schema, a partial that only
  uses the shared card / form markup, and a facts builder in ``genui_svc``.
- ``render_component``'s ``component`` enum equals the catalogue.
- ``render_component`` is a UI action: it never reaches the API, and the
  chat relay offers it in voice mode only.
- ``ovid2.genui`` is tier-neutral (stdlib + yaml + jsonschema).
- Voice mode's script (``llm_voice.js``) inserts HTML only from a checked
  component's server-rendered ``html``; the panel script never inserts it.
- There is no separate voice page: voice lives in the Agent Ovid panel.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from ovid2.agent_tools import get_tool, load_catalogue
from ovid2.genui import RENDER_TOOLS, component_ids, load_components

pytestmark = pytest.mark.contract

_SRC = Path(__file__).resolve().parents[2] / "src" / "ovid2"
_PARTIALS = _SRC / "web" / "templates" / "genui"
_STATIC = _SRC / "web" / "static"

#: Markup a partial may use: the shared card / help / table / form classes.
_ALLOWED_CLASS = re.compile(
    r"^(pl-[a-z-]+|is-[a-z]+|health-metric-[a-z]+|mono|small|button|primary|form-actions|"
    r"flash|warn|error)$"
)


def test_every_component_has_schema_partial_and_facts() -> None:
    from ovid2.web.services import genui_svc

    for comp in load_components():
        assert comp.schema.get("additionalProperties") is False, comp.id
        for name, spec in (comp.schema.get("properties") or {}).items():
            if spec.get("type") == "string" and "enum" not in spec:
                assert "maxLength" in spec and "pattern" in spec, f"{comp.id}.{name}"
        assert (_PARTIALS / f"_{comp.id}.html").is_file(), comp.id
        assert comp.id in genui_svc._FACTS, comp.id
    assert sorted(p.stem.lstrip("_") for p in _PARTIALS.glob("_*.html")) == sorted(component_ids())


def test_render_tool_enum_matches_catalogue() -> None:
    for name in RENDER_TOOLS:
        tool = get_tool(name)
        assert tool is not None and tool.ui_action, name
        assert tool.params["properties"]["component"]["enum"] == list(component_ids())


def test_render_tools_never_reach_the_api_and_only_voice_mode_offers_them() -> None:
    names = {t.name: t for t in load_catalogue()}
    for name in RENDER_TOOLS:
        tool = names[name]
        assert tool.ui_action and not tool.method and not tool.path, name
    chat = (_SRC / "web" / "services" / "llm_chat_svc.py").read_text(encoding="utf-8")
    # The relay strips render tools (and every other voice-only tool, such as
    # end_voice) unless the turn is in voice mode.
    assert "if voice_mode:" in chat and "t not in VOICE_ONLY_TOOLS" in chat
    from ovid2.web.services.llm_chat_svc import VOICE_ONLY_TOOLS

    assert set(RENDER_TOOLS) <= VOICE_ONLY_TOOLS


def test_partials_only_use_existing_markup() -> None:
    for path in sorted(_PARTIALS.glob("_*.html")):
        text = path.read_text(encoding="utf-8")
        assert "<script" not in text.lower(), path.name
        assert "style=" not in text, path.name
        assert "| safe" not in text and "|safe" not in text, path.name
        for attr in re.findall(r'class="([^"{]*)"', text):
            for cls in attr.split():
                assert _ALLOWED_CLASS.match(cls), f"{path.name}: new class '{cls}'"
        for imp in re.findall(r'{%\s*import\s+"([^"]+)"', text):
            assert imp in {"_cards.html", "_help.html", "_icons.html"}, f"{path.name}: {imp}"


def test_genui_package_is_tier_neutral() -> None:
    allowed = {
        "__future__",
        "json",
        "dataclasses",
        "functools",
        "sys",
        "importlib",
        "typing",
        "yaml",
        "jsonschema",
        "ovid2",
    }
    for path in (_SRC / "genui").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            for mod in mods:
                assert mod.split(".")[0] in allowed, f"{path.name} imports {mod}"
                if mod.startswith("ovid2."):
                    assert mod.startswith("ovid2.genui"), f"{path.name} imports {mod}"


def test_there_is_no_separate_voice_page() -> None:
    assert not (_STATIC / "voice_page.js").exists()
    assert not (_SRC / "web" / "templates" / "voice.html").exists()


def test_panel_never_inserts_component_html() -> None:
    panel = (_STATIC / "llm_panel.js").read_text(encoding="utf-8")
    # The panel keeps ev.html only to hand it to Ovid2Voice.cards().
    assert not re.search(r"innerHTML\s*=\s*[^;]*\.html\b", panel)
    assert "voiceLib().cards(" in panel


def test_voice_mode_inserts_only_checked_html() -> None:
    js_path = _STATIC / "llm_voice.js"
    js = js_path.read_text(encoding="utf-8")
    sinks = re.findall(r"\.(innerHTML|outerHTML|insertAdjacentHTML)\b", js)
    # One sink, fed by checkedHtml(): server-rendered html of a ui_component.
    assert len(sinks) == 1, sinks
    assert "checkedHtml(" in js


def test_card_actions_match_the_panel_allow_list() -> None:
    from ovid2.web.services.llm_chat_svc import CARD_ACTIONS

    js = (_STATIC / "llm_voice.js").read_text(encoding="utf-8")
    pairs = re.findall(r'\["(POST|PUT|PATCH|DELETE)",\s*/(.+?)/\]', js)
    assert pairs, "ACTIONS not found in llm_voice.js"
    for method, path in CARD_ACTIONS:
        sample = re.sub(r"\{[^}]+\}", "demo_name", path)
        assert any(m == method and re.fullmatch(p.replace("\\/", "/"), sample) for m, p in pairs), (
            method,
            path,
        )
    assert len(pairs) == len(CARD_ACTIONS)
