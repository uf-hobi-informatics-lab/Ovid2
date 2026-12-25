"""Table, line and section options of Report Studio (used by the EDC report)."""

from __future__ import annotations

from typing import Any

import pytest

from ovid2.reports import catalogue, layout
from ovid2.reports.compose import render_model
from ovid2.reports.sources import column, dataset, make_source

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def source() -> dict[str, Any]:
    rows = [
        {"name": "Group", "level": 0},
        {"name": "Sex", "level": 1, "n": 3, "pct": 4.26, "flag": "required", "note": None},
        {"name": "Race", "level": 1, "n": 900, "pct": None, "flag": None, "note": None},
    ]
    columns = [
        column("name", "text", "Name"),
        column("level", "quantitative", "Indent"),
        column("n", "quantitative", "Records", is_count=True),
        column("pct", "quantitative", "Percent", derived_from="n"),
        column("flag", "nominal", "Highlight"),
        column("note", "text", "Note"),
    ]
    months = [
        {"month": f"2025-{m:02d}-01", "n": 10 * m, "odd": m == 3, "kind": "AV"}
        for m in range(1, 13)
    ]
    month_columns = [
        column("month", "temporal", "Month"),
        column("n", "quantitative", "Records", is_count=True),
        column("odd", "boolean", "Exception"),
        column("kind", "nominal", "Kind"),
    ]
    return make_source(
        kind="health",
        key="t",
        title="Demo",
        provenance={},
        datasets={
            "facts": dataset("Facts", columns, rows),
            "months": dataset("Months", month_columns, months),
            "nothing": dataset("Nothing", columns, []),
        },
        texts={},
        templates=[],
    )


def _model(source: dict[str, Any], *blocks: dict[str, Any], **section: Any) -> dict[str, Any]:
    doc = layout.normalise(
        {
            "title": "T",
            "theme": "edc_classic",
            "options": section.pop("options", {}),
            "sections": [{"id": "s", "title": "S", "blocks": list(blocks), **section}],
        }
    )
    assert layout.validate_layout(doc, source) == []
    return render_model(doc, source)


def _table(source: dict[str, Any], *, options: Any = None, **params: Any) -> dict[str, Any]:
    params.setdefault("columns", ["name", "n", "pct"])
    block = {"id": "b", "type": "chart", "chart": "table", "dataset": "facts", "params": params}
    model = _model(source, block, options=options or {})
    return model["sections"][0]["blocks"][0]["table"]


def test_a_group_heading_has_no_blank_markers(source: dict[str, Any]) -> None:
    table = _table(source, level_by="level", blank="---")
    assert table["rows"] == [["Group", "", ""], ["Sex", "3", "4.26"], ["Race", "900", "---"]]
    assert table["levels"] == [0, 1, 1]


def test_column_options_shape_one_column(source: dict[str, Any]) -> None:
    table = _table(
        source,
        column_options=[
            {"column": "pct", "title": "%", "format": "decimals_1", "blank": ".", "flag": "flag"},
            {"column": "n", "width": 2, "align": "center"},
        ],
    )
    assert table["rows"][1:] == [["Sex", "3", "4.3"], ["Race", "900", "."]]
    assert table["columns"][2]["title"] == "%"
    assert (table["columns"][1]["width"], table["columns"][1]["align"]) == (2, "center")
    assert table["flags"] == [[1, 2, "required"]]


def test_an_empty_column_can_be_left_out(source: dict[str, Any]) -> None:
    hide = [{"column": "note", "hide_empty": True}, {"column": "n", "hide_empty": True}]
    table = _table(source, columns=["name", "n", "note"], column_options=hide)
    assert [c["name"] for c in table["columns"]] == ["name", "n"]
    kept = _table(source, columns=["name", "n", "note"])
    assert [c["name"] for c in kept["columns"]] == ["name", "n", "note"]


def test_a_title_spans_its_columns(source: dict[str, Any]) -> None:
    table = _table(source, column_groups=[{"title": "All", "columns": ["n", "pct"]}])
    assert table["header_groups"] == [{"title": "", "span": 1}, {"title": "All", "span": 2}]


def test_a_hidden_count_takes_its_percentage_along(source: dict[str, Any]) -> None:
    table = _table(source, options={"small_cell_threshold": 11})
    assert table["rows"][1][1:] == ["<suppressed>", "<suppressed>"]


def test_unknown_columns_in_the_options_are_refused(source: dict[str, Any]) -> None:
    params = {"columns": ["name"], "column_options": [{"column": "nope"}]}
    block = {"id": "b", "type": "chart", "chart": "table", "dataset": "facts", "params": params}
    doc = layout.normalise(
        {"title": "T", "sections": [{"id": "s", "title": "S", "blocks": [block]}]}
    )
    assert any("nope" in e for e in layout.validate_layout(doc, source))


def _line(source: dict[str, Any], **params: Any) -> dict[str, Any]:
    params = {"x": "month", "y": "n", **params}
    block = {"id": "b", "type": "chart", "chart": "line", "dataset": "months", "params": params}
    return _model(source, block)["sections"][0]["blocks"][0]["spec"]


def test_line_draws_zero_circles_and_a_fixed_range(source: dict[str, Any]) -> None:
    spec = _line(source, zero_line=True, circle="odd", y_min=-1, y_max=200)
    line, zero, ring = spec["layer"]
    assert line["encoding"]["y"]["scale"] == {"domainMin": -1, "domainMax": 200, "clamp": True}
    assert zero["encoding"]["y"] == {"datum": 0}
    assert ring["transform"] == [{"filter": {"field": "odd", "equal": True}}]
    assert "layer" not in _line(source)


def test_line_writes_months(source: dict[str, Any]) -> None:
    axis = _line(source, x_dates="month")["encoding"]["x"]["axis"]
    assert axis == {"format": "%b %Y", "tickCount": {"interval": "month", "step": 1}}
    assert "axis" not in _line(source)["encoding"]["x"]


def test_a_section_without_rows_can_be_hidden(source: dict[str, Any]) -> None:
    params = {"columns": ["name"]}
    block = {"id": "b", "type": "chart", "chart": "table", "dataset": "nothing", "params": params}
    assert _model(source, block, hide_when_empty=True)["sections"] == []
    assert len(_model(source, block)["sections"]) == 1


def test_every_theme_names_the_highlight_colours() -> None:
    for theme in catalogue.list_themes():
        assert {"required", "investigative", "obfuscated"} <= set(theme.highlight), theme.name
