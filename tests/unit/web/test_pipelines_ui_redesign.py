"""The pipeline pages on the page kit (rule U4), and the "?" help tips.

``/pipelines`` is a list of rows; ``/pipelines/new`` is one form page with
the flow (Input → Engine → Output) on top and a save bar that says what is
missing. Also covers the reusable ``_help.html`` "?" tooltip and the
removal of the spaceship theme's numbered nav items.

ADR: the adr-ui-page-kit design note.
"""

from __future__ import annotations

import importlib
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static"


def _write_disc_connection(xdg: Path, name: str, host_path: str) -> None:
    conndir = xdg / "config" / "ovid2" / "connections"
    conndir.mkdir(parents=True, exist_ok=True)
    (conndir / f"{name}.json").write_text(
        json.dumps(
            {
                "type": "disc",
                "args": {"host_path": host_path, "container_path": "/data", "mount_mode": "rw"},
            }
        )
    )


def _main(body: str) -> str:
    """Return the page itself: no menu, no side panels."""
    return body[body.index("<main") : body.index("</main>")]


# --------------------------------------------------------------------------- #
# "?" help tips
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_help_tip_is_accessible_pair(web_client: object) -> None:
    """Every rendered tip pairs a button with a role=tooltip bubble by id."""
    body = web_client.get("/pipelines/new").text  # type: ignore[attr-defined]
    buttons = re.findall(r'class="help-tip-btn"[^>]*aria-describedby="([^"]+)"', body)
    assert len(buttons) >= 6
    for tip_id in buttons:
        assert f'role="tooltip" id="{tip_id}"' in body
    assert "/static/help_tip.js" in body


@pytest.mark.unit
def test_builder_descriptions_moved_into_tips(web_client: object) -> None:
    """The bulky ``note small`` paragraphs are gone from the builder."""
    body = web_client.get("/pipelines/new").text  # type: ignore[attr-defined]
    assert '<p class="note small">' not in body
    # The guidance text survives — inside the tooltip bubbles.
    assert "immediately runnable" in body
    assert "help-tip-bubble" in body


@pytest.mark.unit
def test_help_tip_assets_served(web_client: object) -> None:
    r = web_client.get("/static/help_tip.js")  # type: ignore[attr-defined]
    assert r.status_code == 200
    assert "help-tip" in r.text
    css = (_STATIC / "ovid2.css").read_text(encoding="utf-8")
    assert ".help-tip:focus-within .help-tip-bubble" in css


@pytest.mark.unit
def test_dashboard_and_scaffold_use_help_tips(web_client: object) -> None:
    for url in ("/", "/pipeline-packages/new"):
        body = web_client.get(url).text  # type: ignore[attr-defined]
        assert 'class="help-tip-btn"' in body, url
    scaffold = web_client.get("/pipeline-packages/new").text  # type: ignore[attr-defined]
    assert '<p class="note">' not in scaffold


# --------------------------------------------------------------------------- #
# spaceship nav numbering removed
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_spaceship_nav_items_are_not_numbered() -> None:
    css = (_STATIC / "ovid2.css").read_text(encoding="utf-8")
    assert "counter(sx-nav" not in css
    assert "counter-increment: sx-nav" not in css


# --------------------------------------------------------------------------- #
# the Pipelines list
# --------------------------------------------------------------------------- #


@pytest.fixture
def temp_pipelines_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Scaffold into a throwaway dir that is on the ``ovid2_pipelines`` path."""
    root = tmp_path / "pipelines_out"
    root.mkdir()
    monkeypatch.setattr("ovid2.tools.new_pipeline._pipelines_root", lambda: root)
    pkg = importlib.import_module("ovid2_pipelines")
    original = list(pkg.__path__)
    pkg.__path__.append(str(root))
    yield root
    pkg.__path__[:] = original


@pytest.fixture
def one_pipeline(
    web_client: object, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> str:
    root = tmp_path / "disc_cards"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "cards", str(root))
    r = web_client.post(  # type: ignore[attr-defined]
        "/pipelines",
        data={
            "name": "cardme",
            "kind": "etl",
            "template": "pcornet_etl",
            "input_open": "1",
            "output_connection": "cards",
            "output_location": "out",
            "trigger_type": "manual",
            "enabled": "on",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    return "cardme"


@pytest.mark.unit
def test_pipelines_page_is_a_list_of_rows(web_client: object, one_pipeline: str) -> None:
    body = web_client.get("/pipelines").text  # type: ignore[attr-defined]
    row = re.search(r'<li class="card card--lite pg-row pipeline-row".*?</li>', body, re.DOTALL)
    assert row is not None
    html = row.group(0)
    assert 'data-name="cardme"' in html
    assert 'class="pg-flowline"' in html
    # An open input reads "choose at run time" in the flow, and Run asks for it.
    assert '<em class="pg-flowline-side">choose at run time</em>' in html
    assert 'data-run-pipeline="cardme" data-run-asks="input"' in html
    # No number boxes, no table; what a pipeline is stands behind the "?".
    assert "pl-stats" not in body and "<th" not in body
    assert "persisted, named job template" in body
    # One primary button: "New pipeline" (the Run window has its own).
    assert _main(body).split("<dialog", 1)[0].count("button primary") == 1


@pytest.mark.unit
def test_pipelines_empty_state_has_cta(web_client: object, isolated_xdg: Path) -> None:
    body = web_client.get("/pipelines").text  # type: ignore[attr-defined]
    assert "No pipelines yet" in body
    assert '<a href="/pipelines/new" class="button primary">' in body
    assert "Create your first pipeline" in body


# --------------------------------------------------------------------------- #
# the New pipeline form
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_new_pipeline_is_one_form_with_the_flow_on_top(web_client: object) -> None:
    """Three boxes, their panels, then groups of fields, then the save bar."""
    body = web_client.get("/pipelines/new").text  # type: ignore[attr-defined]
    order = [
        'data-flow-box="input"',
        '<select id="engine" name="engine"',
        'data-flow-box="output"',
        'data-flow-panel="input"',
        'data-flow-panel="output"',
        "<legend>Basics",
        "<legend>Schedule",
        "<legend>Tables",
        "<legend>Names to match",
        'class="form-actions"',
    ]
    places = [body.find(part) for part in order]
    assert -1 not in places, order[places.index(-1)]
    assert places == sorted(places)
    # Each box opens its own panel, by id.
    for role in ("input", "output"):
        assert f'data-flow-open="{role}"' in body
        assert f'aria-controls="{role}-panel"' in body and f'id="{role}-panel"' in body
    # Every type is a choice of one posted select.
    select = re.search(r'<select id="kind" name="kind".*?</select>', body, re.DOTALL)
    assert select
    for kind in ("etl", "analysis", "dq_checks", "copy", "move"):
        assert f'<option value="{kind}"' in select.group(0)
    # One save bar: what is missing at the left, one primary button.
    assert body.count('class="form-actions"') == 1 and "data-form-todo" in body
    assert re.search(r'<button type="submit" class="button primary" id="builder-save">Create', body)
    assert _main(body).count("button primary") == 1


@pytest.mark.unit
def test_new_pipeline_says_what_is_missing() -> None:
    js = (_STATIC / "pipeline_builder.js").read_text(encoding="utf-8")
    shared = (_STATIC / "pipeline_form.js").read_text(encoding="utf-8")
    assert "extends PipelineForm" in js and "new FlowForm(root)" in shared
    for label in ("Template", "Tables", "Engine", "Package", "Report cycles"):
        assert f'add("{label}"' in js, label
    # The three pipeline forms ask for these in the same words.
    for ask in ("needName", "needSide", "needStart"):
        assert f"this.{ask}(add" in js and f"{ask}(add" in shared, ask
    # What a type needs comes from its registry flags, never from its name.
    assert 'this.value("kind") ==' not in js and "create_flow ===" in js


@pytest.mark.unit
def test_new_pipeline_shows_what_the_template_brings(web_client: object) -> None:
    """The template's tables, the names to match, the files it reads."""
    body = web_client.get("/pipelines/new").text  # type: ignore[attr-defined]
    assert "data-provides-tables" in body
    assert 'name="etl_tables_mode"' in body
    assert 'id="identity-fields"' in body and 'id="identity-bindings"' in body
    assert 'id="source-match"' in body
    # Only types that copy a template show these parts (registry flag, U1).
    for part in ("template-provides", "template-names", "template-block"):
        tag = re.search(rf'<[^>]*id="{part}"[^>]*>', body)
        assert tag, part
        assert 'data-show-kind-flag="create_flow=scaffold_package"' in tag.group(0), part
    # An engine option says which engine it is; the page never guesses.
    assert re.search(r'<option value="duckdb" data-type="duckdb" data-family="duckdb"', body)
    js = (_STATIC / "pipeline_builder.js").read_text(encoding="utf-8")
    assert "/api/v1/pipeline-templates/" in js
    assert "identity__" in js


@pytest.mark.unit
def test_new_pipeline_preselect_kind(web_client: object) -> None:
    body = web_client.get("/pipelines/new?kind=copy").text  # type: ignore[attr-defined]
    assert 'data-kind="copy"' in body
    assert '<option value="copy" title=' in body and "selected" in body
