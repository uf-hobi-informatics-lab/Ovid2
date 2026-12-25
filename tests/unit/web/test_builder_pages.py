"""Unit tests — package builder and transform pages (builder B)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_STATIC = Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static"

_OWN_TRANSFORM = """\
description: Trims every text column
transforms:
  - name: trim
"""


@pytest.fixture()
def own_transform(isolated_xdg: Path) -> str:
    """Save one transform of the user's own; returns its name."""
    folder = isolated_xdg / "config" / "ovid2" / "transforms"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tidy_names.yaml").write_text(_OWN_TRANSFORM, encoding="utf-8")
    return "tidy_names"


def test_builder_page_renders_tree_and_editor(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/pipeline-packages/example_pcornet/builder")
    assert r.status_code == 200, r.text
    body = r.text
    assert 'id="spec-builder"' in body and 'data-pipeline="example_pcornet"' in body
    for doc in ("checks", "assignments", "transforms", "fixers", "settings"):
        assert f'data-doc="{doc}"' in body
    assert 'data-table="demographic"' in body
    assert 'id="pb-inspection"' in body  # initial inspection JSON
    assert 'data-tab="form"' in body and 'data-tab="yaml"' in body
    assert "/static/spec_builder.js" in body


def test_builder_page_shows_the_flow_of_a_table(web_client) -> None:  # type: ignore[no-untyped-def]
    """The stages are the shared flow boxes; the four a person can change are buttons."""
    body = web_client.get("/pipeline-packages/example_pcornet/builder").text
    boxes = re.findall(
        r'<(div|button)[^>]*class="card card--lite pg-box"[^>]*data-stage="(\w+)"', body
    )
    assert boxes == [
        ("div", "source"),
        ("button", "formatter"),
        ("button", "transform"),
        ("button", "mapper"),
        ("button", "fixers"),
        ("div", "output"),
    ]
    # The rows of a package's own transforms are drawn from this one.
    assert '<template data-row="transform">' in body


def test_builder_page_404_for_unknown_package(web_client) -> None:  # type: ignore[no-untyped-def]
    assert web_client.get("/pipeline-packages/nope_pkg/builder").status_code == 404


def test_transforms_list(web_client, own_transform: str) -> None:  # type: ignore[no-untyped-def]
    """Own transforms come first; only they can be deleted."""
    r = web_client.get("/transforms")
    assert r.status_code == 200
    body = r.text
    assert 'data-nav="transforms"' in body
    assert 'href="/transforms" class="nav-item active"' in body
    assert body.index("My transforms") < body.index("Shipped with Ovid2")
    assert f'href="/transforms?name={own_transform}"' in body
    assert "Trims every text column" in body
    assert f'data-api-delete="/transform-library/{own_transform}"' in body
    assert body.count("data-api-delete=") == 1
    assert 'href="/transforms/new"' in body


def test_transforms_list_without_own_ones(web_client) -> None:  # type: ignore[no-untyped-def]
    body = web_client.get("/transforms").text
    assert "Shipped with Ovid2" in body and "My transforms" not in body


def test_operations_tab(web_client) -> None:  # type: ignore[no-untyped-def]
    """The second tab lists what a transform is built from."""
    body = web_client.get("/transforms?tab=operations").text
    assert "Search operations" in body
    assert "derive_column" in body
    assert "data-api-delete=" not in body


def test_transform_form(web_client, own_transform: str) -> None:  # type: ignore[no-untyped-def]
    """``?name=`` opens one transform, with the packages it is used in."""
    body = web_client.get(f"/transforms?name={own_transform}").text
    assert 'data-mode="transform"' in body
    assert f'data-name="{own_transform}"' in body
    assert "data-editor-save" in body
    assert 'id="transform-name"' not in body  # a saved transform keeps its name
    assert "No package uses it yet." in body
    assert "data-use-form" in body


def test_shipped_transform_is_read_only(web_client) -> None:  # type: ignore[no-untyped-def]
    body = web_client.get("/transforms?name=clean_whitespace_and_nulls").text
    assert "Read-only" in body
    assert "data-editor-save" not in body
    assert 'href="/transforms/new?from=clean_whitespace_and_nulls"' in body


def test_new_transform_form(web_client) -> None:  # type: ignore[no-untyped-def]
    """A new one starts empty, or as a copy with a name of its own."""
    empty = web_client.get("/transforms/new").text
    assert 'id="transform-name"' in empty
    assert "Used in" not in empty
    copy = web_client.get("/transforms/new?from=clean_whitespace_and_nulls").text
    assert 'data-from="clean_whitespace_and_nulls"' in copy
    assert 'value="clean_whitespace_and_nulls_copy"' in copy


def test_unknown_transform_is_404(web_client) -> None:  # type: ignore[no-untyped-def]
    assert web_client.get("/transforms?name=nope").status_code == 404
    assert web_client.get("/transforms/new?from=nope").status_code == 404


def test_customize_links(web_client) -> None:  # type: ignore[no-untyped-def]
    body = web_client.get("/pipeline-packages").text
    assert 'href="/pipeline-packages/example_pcornet/builder"' in body
    assert "/pipelines/example_pcornet/config" not in body  # old 404 link
    hub = web_client.get("/pipeline-packages/example_pcornet").text
    assert "/pipeline-packages/example_pcornet/builder" in hub


def test_static_modules_served_and_offline(web_client) -> None:  # type: ignore[no-untyped-def]
    for name in ("spec_builder.js", "yaml_editor.js", "vendor/codemirror.bundle.js"):
        r = web_client.get(f"/static/{name}")
        assert r.status_code == 200, name
    for name in ("spec_builder.js", "yaml_editor.js", "udf_dialog.js", "pipeline_builder.js"):
        text = (_STATIC / name).read_text(encoding="utf-8")
        assert not re.search(r"""import[^;]*["']https?://""", text), f"{name} imports from a CDN"
    bundle = (_STATIC / "vendor" / "codemirror.bundle.js").read_text(encoding="utf-8")
    assert "export{" in bundle.replace(" ", "")
    assert not re.search(r"""from\s*["']https?://""", bundle)
