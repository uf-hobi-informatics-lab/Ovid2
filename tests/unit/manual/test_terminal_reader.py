"""The terminal manual reader: rendering, search parity with the browser, navigation."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ovid2.manual.loader import Manual, Page, load_manual
from ovid2.manual.terminal import (
    Reader,
    breadcrumbs,
    render_page,
    resolve_topic,
    score_doc,
    search,
    to_terminal_markdown,
    tokenize,
)

_ROOT = Path(__file__).resolve().parents[3]
_CASES = json.loads((_ROOT / "tests/fixtures/manual/search_cases.json").read_text("utf-8"))
_MANUAL_JS = _ROOT / "src/ovid2/web/static/manual.js"


@pytest.fixture(scope="module")
def manual() -> Manual:
    return load_manual()


def _page(body: str) -> Page:
    return Page(
        key="08-operations/demo",
        chapter_slug="08-operations",
        slug="demo",
        title="Demo",
        summary="",
        audience=(),
        body=body,
        path=Path("demo.md"),
        generated=False,
    )


# -- search ------------------------------------------------------------------


@pytest.mark.parametrize("case", _CASES["cases"], ids=lambda c: c["query"] or "<empty>")
def test_python_scoring_matches_the_shared_fixture(case: dict[str, Any]) -> None:
    terms = tokenize(case["query"])
    assert terms == case["terms"]
    scores = [round(score_doc(doc, terms), 4) if terms else 0 for doc in _CASES["docs"]]
    assert scores == case["scores"]


def _js_runtime() -> str | None:
    for name in ("node", "bun"):
        exe = shutil.which(name)
        if exe:
            return exe
    bun = Path.home() / ".bun" / "bin" / "bun"
    return str(bun) if bun.exists() else None


def _js_function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    end = source.index("\n  }\n", start) + len("\n  }\n")
    return source[start:end]


def test_browser_scoring_matches_the_shared_fixture(tmp_path: Path) -> None:
    """``manual.js`` and the terminal reader rank the same way."""
    exe = _js_runtime()
    if exe is None:
        pytest.skip("no node / bun to run static/manual.js")
    source = _MANUAL_JS.read_text("utf-8")
    probe = tmp_path / "probe.mjs"
    probe.write_text(
        _js_function(source, "tokenize")
        + _js_function(source, "scoreDoc")
        + f"const data = {json.dumps(_CASES)};\n"
        "const docs = data.docs.map((d) => ({...d, _t: d.t.toLowerCase(),"
        " _h: d.h.toLowerCase(), _x: d.x.toLowerCase()}));\n"
        "console.log(JSON.stringify(data.cases.map((c) => { const terms = tokenize(c.query);"
        " return {terms, scores: docs.map((d) => terms.length ?"
        " Math.round(scoreDoc(d, terms) * 1e4) / 1e4 : 0)}; })));\n",
        encoding="utf-8",
    )
    out = subprocess.run([exe, str(probe)], capture_output=True, text=True, timeout=60, check=True)
    got = json.loads(out.stdout.strip().splitlines()[-1])
    want = [{"terms": c["terms"], "scores": c["scores"]} for c in _CASES["cases"]]
    assert got == want


def test_search_finds_real_pages(manual: Manual) -> None:
    hits = search(manual, "profile apply")
    assert hits and hits[0].key == "08-operations/profiles"
    assert [hit.score for hit in hits] == sorted((hit.score for hit in hits), reverse=True)
    assert search(manual, "zzqqxx") == []
    assert search(manual, "a") == []


# -- topics --------------------------------------------------------------------


def test_topics_resolve_by_key_slug_title_and_words(manual: Manual) -> None:
    assert resolve_topic(manual, "08-operations/profiles")[0].key == "08-operations/profiles"  # type: ignore[union-attr]
    assert resolve_topic(manual, "08-operations/profiles.md#commands")[1] == "commands"
    assert resolve_topic(manual, "08-operations")[0].slug == "index"  # type: ignore[union-attr]
    assert resolve_topic(manual, "quick-test")[0].key == "01-getting-started/quick-test"  # type: ignore[union-attr]
    assert resolve_topic(manual, "Settings profiles")[0].key == "08-operations/profiles"  # type: ignore[union-attr]
    assert resolve_topic(manual, "quick test")[0].key == "01-getting-started/quick-test"  # type: ignore[union-attr]
    page, anchor, hits = resolve_topic(manual, "test installer")
    assert page is not None and page.key == "01-getting-started/quick-test"
    assert anchor == "" and hits  # words in the title open the page, not a section
    assert resolve_topic(manual, "")[0] is not None
    assert resolve_topic(manual, "zzqqxx") == (None, "", [])


def test_breadcrumbs(manual: Manual) -> None:
    page = manual.page("08-operations/profiles")
    assert page is not None
    assert breadcrumbs(manual, page).endswith("› Settings profiles")  # noqa: RUF001
    assert breadcrumbs(manual, page).startswith(manual.title)


# -- rendering -------------------------------------------------------------------


def test_links_are_numbered_and_resolved() -> None:
    text, links = to_terminal_markdown(
        _page(
            "See [Secrets](secrets.md#files), [`ovid2 profile`](../10-reference/cli.md), "
            "[here](#commands), [Secrets](secrets.md#files) and [site](https://example.org/x).\n"
        )
    )
    assert "Secrets [1]" in text and "`ovid2 profile` [2]" in text and "here [3]" in text
    assert text.count("[1]") == 2  # the same target keeps its number
    assert [(link.key, link.anchor, link.url) for link in links] == [
        ("08-operations/secrets", "files", ""),
        ("10-reference/cli", "", ""),
        ("08-operations/demo", "commands", ""),
        ("", "", "https://example.org/x"),
    ]


def test_code_is_left_alone_and_html_is_dropped() -> None:
    text, links = to_terminal_markdown(
        _page(
            "Inline `[x](y.md)` stays.\n\n```bash\necho '[a](b.md)' <b>\n```\n\n"
            "> [!WARNING]\n> Careful.\n\n"
            '<div class="cards">\n<a class="card" href="secrets.md"><strong>Secrets</strong>'
            "<span>Where they live</span></a>\n</div>\n"
        )
    )
    assert "`[x](y.md)`" in text and "echo '[a](b.md)' <b>" in text
    assert "> **Warning**" in text
    assert "- Secrets [1] — Where they live" in text and "<div" not in text
    assert [link.key for link in links] == ["08-operations/secrets"]


def test_every_page_renders_plain_and_within_width(manual: Manual) -> None:
    for page in manual.ordered_pages():
        lines, links = render_page(page, manual, width=80)
        assert lines[0] == breadcrumbs(manual, page)[: len(lines[0])]
        assert max(len(line) for line in lines) <= 80 or page.generated
        assert not any("\x1b" in line for line in lines), page.key
        assert [link.number for link in links] == list(range(1, len(links) + 1))


def test_colour_only_when_asked(manual: Manual) -> None:
    page = manual.page("08-operations/profiles")
    assert page is not None
    coloured, _ = render_page(page, manual, color=True)
    assert any("\x1b[" in line for line in coloured)
    plain = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in coloured]
    assert plain[0] == breadcrumbs(manual, page)


# -- navigation --------------------------------------------------------------------


def test_reader_walks_links_search_contents_and_back(manual: Manual) -> None:
    reader = Reader(manual, width=80)
    first = reader.open("quick-test")
    assert reader.page is not None and reader.page.key == "01-getting-started/quick-test"
    assert first.lines[0].endswith("Quick test with the installer")

    reader.command("1")  # follow the first link
    assert reader.page.key != "01-getting-started/quick-test"
    reader.command("b")
    assert reader.page.key == "01-getting-started/quick-test"
    assert reader.command("b").message == "Nothing to go back to."

    results = reader.command("/profile apply")
    assert results.lines[0] == "Search: profile apply" and "[1]" in results.lines[2]
    opened = reader.command("1")
    assert reader.page.key == "08-operations/profiles"
    assert "What an apply does" in opened.message

    contents = reader.command("t")
    assert contents.lines[0] == "Contents"
    reader.command("2")
    assert reader.page.chapter_slug == manual.chapters[0].slug

    before = reader.page.key
    reader.command("n")
    assert reader.page.key == manual.page(before).next_key  # type: ignore[union-attr]
    reader.command("p")
    assert reader.page.key == before

    assert reader.command("a").lines[0] == "Where to start"
    assert reader.command("999").message == "There is no [999] here."
    assert "search" in "\n".join(reader.command("h").lines)
    assert reader.command("zzqqxx").message.startswith("Nothing in the manual matches")
    assert reader.command("q").done


def test_installer_help_keys_open_a_page(manual: Manual) -> None:
    """``?`` in the installer points at ``ovid2 help <key>``; the key must exist."""
    from ovid2.installer.deployments import DEPLOYMENTS
    from ovid2.installer.flow.questions import QUESTIONS

    specs = DEPLOYMENTS.values() if isinstance(DEPLOYMENTS, dict) else DEPLOYMENTS
    keys = {question.help_key for question in QUESTIONS} | {spec.help_key for spec in specs}
    assert keys and all(manual.page(key) is not None for key in keys), keys
