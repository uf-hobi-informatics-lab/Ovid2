"""Contract: one wording for states, types, dates and lengths of time (UI rule U4).

``ovid2.web.words`` decides the words, ``static/words.js`` is its browser
copy. A page drawn by the server and one drawn by a script must call a state
or a type the same thing, so the tables have to stay equal, and every page
has to load the browser copy.

ADR: the adr-ui-page-kit design note.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ovid2.config.engines import _KNOWN_TYPES as ENGINE_TYPES
from ovid2.config.llms import _KNOWN_PROVIDERS as LLM_PROVIDERS
from ovid2.connections.registry import CONNECTION_TYPE_MAP
from ovid2.web import words

_WEB = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web"


def _js_table() -> dict[str, tuple[str, str]]:
    """Return ``RUN_STATUSES`` as written in ``static/words.js``."""
    js = (_WEB / "static" / "words.js").read_text(encoding="utf-8")
    block = re.search(r"var RUN_STATUSES = \{(.*?)\n  \};", js, re.S)
    assert block, "RUN_STATUSES not found in words.js"
    rows = re.findall(r'^\s*(\w+): \["([^"]+)", "([^"]+)"\],$', block.group(1), re.M)
    # Every line of the table was read (a new form of line must not hide one).
    assert len(rows) == len([ln for ln in block.group(1).splitlines() if ln.strip()])
    return {raw: (key, label) for raw, key, label in rows}


def test_the_browser_uses_the_same_status_words() -> None:
    assert _js_table() == {raw: tuple(s) for raw, s in words.RUN_STATUSES.items()}


@pytest.mark.parametrize(
    ("name", "table"),
    [
        ("TYPE_NAMES", words.TYPE_NAMES),
        ("LABELS", words._LABELS),
        ("PLAIN_WORDS", words._PLAIN_WORDS),
        ("UNITS", words._UNITS),
    ],
)
def test_the_browser_uses_the_same_names(name: str, table: dict[str, str]) -> None:
    js = (_WEB / "static" / "words.js").read_text(encoding="utf-8")
    block = re.search(rf"var {name} = \{{(.*?)\n  \}};", js, re.S)
    assert block, f"{name} not found in words.js"
    rows = re.findall(r'^\s*(\w+): "([^"]+)",$', block.group(1), re.M)
    assert len(rows) == len([ln for ln in block.group(1).splitlines() if ln.strip()])
    assert dict(rows) == table


def test_the_browser_writes_the_same_words_in_capitals() -> None:
    js = (_WEB / "static" / "words.js").read_text(encoding="utf-8")
    block = re.search(r"var CAPITALS = \[(.*?)\];", js, re.S)
    assert block, "CAPITALS not found in words.js"
    assert set(re.findall(r'"(\w+)"', block.group(1))) == words._CAPITALS


def test_every_registered_type_has_a_name() -> None:
    """A new driver, engine or model provider is named here, in words."""
    registered = {*CONNECTION_TYPE_MAP, *ENGINE_TYPES, *LLM_PROVIDERS}
    assert registered == set(words.TYPE_NAMES)


def test_no_page_script_names_the_types_itself() -> None:
    """``Ovid2Words.typeName`` is the one table (scripts drew three of them)."""
    for path in (_WEB / "static").rglob("*.js"):
        if path.name != "words.js":
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"\bpostgres: \"PostgreSQL", text), path.name


def test_every_status_word_has_a_decorated_class() -> None:
    """Each word sits on a ``status-*`` class the stylesheet knows."""
    css = (_WEB / "static" / "ovid2.css").read_text(encoding="utf-8")
    for status in words.RUN_STATUSES.values():
        assert re.search(rf"\.status-{re.escape(status.key)}\b", css), status.key


def test_every_page_loads_the_words() -> None:
    base = (_WEB / "templates" / "base.html").read_text(encoding="utf-8")
    assert '<script src="/static/words.js" defer></script>' in base
    assert "data-display-tz=" in base


def test_the_two_copies_name_each_other() -> None:
    assert "static/words.js" in (words.__doc__ or "")
    assert "web/words.py" in (_WEB / "static" / "words.js").read_text(encoding="utf-8")
