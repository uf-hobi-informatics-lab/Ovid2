"""Contract: UI rules U4 / U5 (``AGENTS.md`` → "UI rules").

U4 — **one look.** Every resource index page in the drawer uses the shared
     card language (``templates/_cards.html`` / the ``pl-*`` classes: a
     ``pl-page`` with a stats strip and ``pl-card`` components), never a
     bare ``runs-table`` as its main list. Every create / edit form uses
     the shared skeleton (``templates/_form.html``: ``form.page_head`` +
     sections + one ``form.actions`` bar).

U5 — **one way to pick input and output.** The two sides of a run are
     called *Input* and *Output* everywhere (never Source / Target /
     Destination), an unbound side is *Choose at run time*, and every form
     picks a location through the shared picker
     (``static/location_picker.js`` via ``templates/_io.html``). The old
     per-page pickers (``storage_tree.js``, ``browse.js``) stay deleted.

ADR: the adr-ui-uniform-pages design note.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_WEB = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web"
_TEMPLATES = _WEB / "templates"
_STATIC = _WEB / "static"

#: Resource index pages (drawer entries that list things).
INDEX_PAGES = (
    "pipelines.html",
    "workflows.html",
    "pipeline_packages.html",
    "storage.html",
    "addresses.html",
    "warehouses.html",
    "llms.html",
    "secrets.html",
    "cdms.html",
    "packs.html",
    "users.html",
    "workspaces.html",
    "health.html",
    "dashboard.html",
)

#: Create / edit forms on the shared skeleton.
FORM_PAGES = (
    "connection_edit.html",
    "engine_edit.html",
    "llm_edit.html",
    "secret_edit.html",
    "address_new_form.html",
    "address_edit.html",
    "formatter_edit.html",
    "mapper_edit.html",
    "pipeline_edit.html",
    "settings.html",
    "install.html",
)

#: Pages that choose a run's input / output: each mounts the shared picker.
PICKER_PAGES = ("submit.html", "pipeline_new_config.html", "pipelines.html", "pipeline_edit.html")

#: Run-side labels that must not come back (U5). Matched as visible label
#: text: ``>Source<``, ``"Source"`` / ``"Target"`` titles, and the old
#: wizard / modal headings.
_BANNED_IO_LABELS = (
    re.compile(r">\s*(Source|Target|Destination)\s*(<|\{\{)"),
    re.compile(r"title:\s*\"(Source|Target|Destination)\""),
    re.compile(r"\b(Input|Output) storage\b"),
    re.compile(r"\b(Input|Output) address\b"),
    re.compile(r"Keep open"),
)

#: Files whose prose legitimately says "source" / "target" about other
#: things (formatter source code, report sources, CDM "target data models").
_IO_LABEL_SCAN = PICKER_PAGES + ("workflow_editor.html",)
_IO_LABEL_JS = (
    "submit_builder.js",
    "pipeline_builder.js",
    "job_graph.js",
    "workflow_canvas.js",
    "pipeline_run.js",
)


def _read(path: Path) -> str:
    """Template text without Jinja comments, with ``{% include %}`` partials inlined."""
    text = re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.S)
    for inc in re.findall(r'\{%\s*include\s+"([^"]+)"', text):
        part = path.parent / inc
        if part.is_file():
            text += "\n" + re.sub(r"\{#.*?#\}", "", part.read_text(encoding="utf-8"), flags=re.S)
    return text


@pytest.mark.parametrize("name", INDEX_PAGES)
def test_index_pages_use_the_card_language(name: str) -> None:
    """U4: index pages are ``pl-page`` card pages with a stats strip."""
    text = _read(_TEMPLATES / name)
    assert '"_cards.html"' in text or 'class="page pl-page' in text, name
    assert "pl-page" in text, f"{name}: not a pl-page"
    uses_cards = (
        "cards.card(" in text or "pl-card" in text or "wf-card" in text or "cards.stats(" in text
    )
    assert uses_cards, f"{name}: no card components"
    assert 'class="runs-table"' not in text, (
        f"{name}: a bare runs-table is not an index layout (U4)"
    )


@pytest.mark.parametrize("name", FORM_PAGES)
def test_form_pages_use_the_shared_skeleton(name: str) -> None:
    """U4: create / edit pages use ``_form.html`` (header, sections, one action bar)."""
    text = _read(_TEMPLATES / name)
    assert '"_form.html"' in text, f"{name}: does not import _form.html"
    assert "form.page_head(" in text, f"{name}: no shared page header"
    assert "form.section(" in text or 'class="form-section"' in text, f"{name}: no form sections"


@pytest.mark.parametrize("name", PICKER_PAGES)
def test_io_pages_mount_the_shared_picker(name: str) -> None:
    """U5: every input / output chooser is the shared location picker."""
    text = _read(_TEMPLATES / name)
    assert '"_io.html"' in text, f"{name}: does not import _io.html"
    assert "/static/location_picker.js" in text, f"{name}: does not load location_picker.js"
    assert 'data-storage-picker="run-' not in text and "data-tree-role" not in text, name


def test_old_pickers_stay_deleted() -> None:
    """U5: one picker implementation (plus the navigator tree it reuses)."""
    for gone in ("storage_tree.js", "browse.js"):
        assert not (_STATIC / gone).exists(), f"{gone} is back — use location_picker.js"
    for path in _TEMPLATES.glob("*.html"):
        text = path.read_text(encoding="utf-8")
        assert "/static/browse.js" not in text and "/static/storage_tree.js" not in text, path.name


def test_run_sides_are_called_input_and_output() -> None:
    """U5: no Source / Target / Destination / "Keep open" on run-side choosers."""
    offenders: list[str] = []
    files = [_TEMPLATES / n for n in _IO_LABEL_SCAN] + [_STATIC / n for n in _IO_LABEL_JS]
    for path in files:
        text = _read(path)
        for lineno, line in enumerate(text.splitlines(), 1):
            if "Source files" in line or "Source tables" in line:
                continue  # formatter input files / copy source tables are not run sides
            for pat in _BANNED_IO_LABELS:
                if pat.search(line):
                    offenders.append(f"{path.name}:{lineno}: {line.strip()[:100]}")
    assert not offenders, "Use Input / Output / Choose at run time (U5):\n" + "\n".join(offenders)


def test_picker_reads_the_server_pick_rules() -> None:
    """U5: the picker gets accounts + pick rules from one API, not per page."""
    js = (_STATIC / "location_picker.js").read_text(encoding="utf-8")
    assert '"/addresses:options"' in js
    assert 'from "/static/atlas/picker.js"' in js  # the navigator tree, shared
