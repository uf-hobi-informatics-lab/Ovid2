"""Contract: every page is one of four types and is built from its parts (UI rule U4).

====== ======================================== ======================
Type   Parts, in this order                      Where they live
====== ======================================== ======================
list   title row, bar, rows                      ``_cards.html``
item   title row, (flow,) facts, sections        ``_page.html``
form   title row, (flow,) fields, one save bar   ``_form.html``
tool   title row, then the tool's own surface    ``_page.html``
====== ======================================== ======================

The parts carry the classes the themes decorate, so a page built from them
looks right in all eight themes and like every other page. A page that
writes its own title or its own rows would drift, so it fails here.

Pages from before the kit were counted in the shrink-only ratchet
``pages_off_the_page_kit``. It is at zero: every page is converted.

ADR: the adr-ui-page-kit design note.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.contract._ratchet import check_ratchet

_REPO = Path(__file__).resolve().parents[2]
_WEB = _REPO / "src" / "ovid2" / "web"
_TEMPLATES = _WEB / "templates"

#: What each page is. A new page picks one of the four types here.
PAGE_TYPES: dict[str, tuple[str, ...]] = {
    "list": (
        "addresses.html",
        "cdms.html",
        "health.html",
        "llms.html",
        "packs.html",
        "pipeline_packages.html",
        "pipelines.html",
        "reports.html",
        "runs.html",
        "secrets.html",
        "settings_profiles.html",
        "storage.html",
        "transforms_library.html",
        "users.html",
        "warehouses.html",
        "workflows.html",
        "workspaces.html",
    ),
    "item": (
        "address_detail.html",
        "cdm_detail.html",
        "connection_detail.html",
        "engine_detail.html",
        "formatter_detail.html",
        "health_report.html",
        "install_image_build.html",
        "llm_detail.html",
        "mapper_detail.html",
        "pack_detail.html",
        "pipeline_config_detail.html",
        "pipeline_detail.html",
        "pipeline_file.html",
        "workflow_run.html",
        "workspace_detail.html",
    ),
    "form": (
        "address_edit.html",
        "address_new_form.html",
        "connection_edit.html",
        "engine_edit.html",
        "formatter_edit.html",
        "llm_edit.html",
        "mapper_edit.html",
        "overwrite_confirm.html",
        "pipeline_edit.html",
        "pipeline_new.html",
        "pipeline_new_config.html",
        "secret_edit.html",
        "settings.html",
        "settings_profile.html",
        "submit.html",
        "transform_edit.html",
        "workspace_new.html",
    ),
    "tool": (
        "error.html",
        "dashboard.html",
        "dataspace.html",
        "dev_ovid_mark.html",
        "install.html",
        "manual.html",
        "navigator.html",
        "pipeline_builder.html",
        "report_studio.html",
        "run.html",
        "workflow_editor.html",
    ),
}

#: The macros that draw the title row; every page calls exactly one.
_HEADERS = ("page.header(", "cards.header(", "form.page_head(")

#: What a page of each type calls besides the title row.
_PARTS: dict[str, tuple[str, ...]] = {
    "list": ("cards.rows(", "cards.row("),
    "item": ("page.facts(", "page.section("),
    "form": ("form.fields(", "form.actions("),
    "tool": (),
}


def _source(name: str) -> str:
    """Return a page's template with its includes in place, without comments."""
    text = (_TEMPLATES / name).read_text(encoding="utf-8")
    text = re.sub(r"\{#.*?#\}", "", text, flags=re.S)

    def _inline(match: re.Match[str]) -> str:
        part = _TEMPLATES / match.group(1)
        return _source(match.group(1)) if part.is_file() else ""

    return re.sub(r'\{%-?\s*include\s+"([^"]+)"[^%]*%\}', _inline, text)


def _missing(name: str, kind: str) -> list[str]:
    """Return what keeps a page from being built from the kit."""
    text = _source(name)
    out = [part for part in _PARTS[kind] if part not in text]
    if sum(text.count(h) for h in _HEADERS) != 1:
        out.append("one shared title row")
    if re.search(r"<h1[\s>]", text):
        out.append("no <h1> of its own")
    return out


_PAGES = [(name, kind) for kind, names in PAGE_TYPES.items() for name in names]


def test_every_page_has_a_type() -> None:
    """A page that extends ``base.html`` is listed once, under one type."""
    pages = {
        path.name
        for path in _TEMPLATES.glob("*.html")
        if '{% extends "base.html" %}' in path.read_text(encoding="utf-8")
    }
    listed = [name for name, _ in _PAGES]
    assert len(listed) == len(set(listed)), "a page is listed twice"
    assert pages == set(listed), sorted(pages ^ set(listed))


def test_pages_are_built_from_the_parts_of_their_type() -> None:
    """The pages not converted yet may only get fewer."""
    missing = {
        f"src/ovid2/web/templates/{name}": len(found)
        for name, kind in _PAGES
        if (found := _missing(name, kind))
    }
    check_ratchet("pages_off_the_page_kit", missing)


@pytest.mark.parametrize("name", [name for name, _ in _PAGES])
def test_every_page_keeps_its_layout(name: str) -> None:
    """No part is missing, no styling of its own, nothing left of the old look."""
    kind = next(k for n, k in _PAGES if n == name)
    assert _missing(name, kind) == []
    text = _source(name)
    assert 'style="' not in text, "sizes and colours belong in ovid2.css"
    # The parts of the older pages: stat boxes, tiles, wizard steps.
    assert not re.search(r'class="[^"]*\b(pl-stat|pl-card|pl-grid|wz-|kv-table)', text)


def test_the_kit_carries_the_classes_the_themes_decorate() -> None:
    """Title rows, boxes, buttons and states are what every theme styles."""
    kit = "".join(
        (_TEMPLATES / name).read_text(encoding="utf-8")
        for name in ("_page.html", "_cards.html", "_form.html")
    )
    for needed in (
        '<div class="page-header">',
        'class="card card--lite pg-row',
        'class="card card--lite pg-box',
        'class="card card--lite pg-fact',
        'class="card pg-section',
        'class="button primary"',
        'class="badge',
    ):
        assert needed in kit, needed


def test_browsers_accept_every_rule_for_a_field() -> None:
    """A browser ignores a ``pattern`` it cannot read, without a word.

    It reads the rule with the ``v`` flag, where a "-" in a list of
    characters must be a range or have a backslash. Names went unchecked on
    every form because of one missing backslash.
    """
    wrong = [
        f"{path.name}: {rule}"
        for path in (*_TEMPLATES.rglob("*.html"), *(_WEB / "static").rglob("*.js"))
        if "vendor" not in path.parts
        for rule in re.findall(
            r'(?:pattern|name_rule|NAME_RULE)\s*=\s*"([^"]+)"', path.read_text(encoding="utf-8")
        )
        if re.search(r"[^\\\[]-\]|\[-", rule)
    ]
    assert not wrong, wrong


def _kit_css() -> str:
    """Return the page kit's own styles (the last block of ``ovid2.css``)."""
    css = (_WEB / "static" / "ovid2.css").read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", css[css.index("* 16. The page kit") - 200 :], flags=re.S)


def test_the_kit_takes_its_sizes_and_colours_from_the_theme() -> None:
    """One text scale and one palette per theme: the parts add none."""
    kit = _kit_css()
    sizes = set(re.findall(r"font-size:\s*([^;]+);", kit))
    assert {s for s in sizes if not re.fullmatch(r"var\(--fs-(xs|sm|md|lg|xl)\)", s)} == set()
    assert "font-family" not in kit
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", kit):
        if "[data-theme=" not in selector:
            assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(", body), selector.strip()


def test_the_kit_works_without_a_theme() -> None:
    """The theme is set by a script, so with scripts off a page has none.

    A rule that asks for "any theme" is lost there. It once held each row's
    link inside its row, so without scripts every click opened the last row.
    """
    assert not re.search(r"\[data-theme\]", _kit_css())


#: Where each entry of the left menu leads (``data-nav``) and the page's title,
#: when it is not simply the entry's own words.
_MENU_ELSEWHERE = {"manual": "the manual draws its own titles", "api": "not a page of the panel"}


def test_page_titles_equal_the_menu_labels() -> None:
    """ "Packages" in the menu opens a page called "Packages"."""
    base = (_TEMPLATES / "base.html").read_text(encoding="utf-8")
    menu = re.findall(r'data-nav="([a-z]+)".*?<span class="nav-label">([^<]+)</span>', base, re.S)
    assert len(menu) >= 23
    titles = set()
    for name, _ in _PAGES:
        text = _source(name)
        for macro in _HEADERS:
            titles.update(re.findall(re.escape(macro) + r'(?:here or )?"([^"]+)"', text))
    wrong = [
        label
        for nav, label in menu
        if nav not in _MENU_ELSEWHERE and label not in titles and label != "Workspace members"
    ]
    assert wrong == []


def _rules() -> list[tuple[str, str]]:
    """Return ``(selector, body)`` of every rule in ``ovid2.css``."""
    css = (_WEB / "static" / "ovid2.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


#: Class prefixes that belong to one page or one tool.
_OF_ONE_PAGE = re.compile(r"\.(wf|rs|pb|nw|sb|nv|atl|dash|tx)-[a-z]")


def test_themes_only_style_the_shared_parts() -> None:
    """A theme that restyles one page's own class makes that page look different."""
    found = [sel for sel, _ in _rules() if "data-theme=" in sel and _OF_ONE_PAGE.search(sel)]
    assert found == []


def test_text_sizes_come_from_the_tokens() -> None:
    """Sizes written as numbers may only become fewer (``--fs-*`` are the sizes)."""
    fixed = sum(
        1
        for _, body in _rules()
        for size in re.findall(r"(?<![\w-])font-size:\s*([^;}]+)", body)
        if "var(" not in size and size.strip() not in {"inherit", "0", "1em", "100%"}
    )
    check_ratchet("fixed_text_sizes", {"src/ovid2/web/static/ovid2.css": fixed} if fixed else {})
