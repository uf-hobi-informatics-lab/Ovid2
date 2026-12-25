"""The ``edc`` report source: datasets worked out from a run's own numbers."""

from __future__ import annotations

from typing import Any

import pytest

from ovid2.reports import catalogue, layout
from ovid2.reports.compose import render_model
from ovid2.reports.samples import edc_report
from ovid2.reports.sources import ADAPTERS, SourceError, edc

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def source() -> dict[str, Any]:
    return ADAPTERS["edc"].build(edc_report())


def _rows(source: dict[str, Any], name: str, key: str) -> dict[Any, dict[str, Any]]:
    return {r[key]: r for r in source["datasets"][name]["rows"]}


def test_a_run_without_its_numbers_is_refused() -> None:
    report = edc_report()
    report["characterization"]["complete"] = False
    with pytest.raises(SourceError):
        ADAPTERS["edc"].build(report)
    del report["characterization"]
    with pytest.raises(SourceError):
        ADAPTERS["edc"].build(report)


def test_the_title_names_datamart_and_refresh(source: dict[str, Any]) -> None:
    assert source["title"] == "PCORnet EDC report — DEMO, refresh 2025-12-31"


def test_records_by_encounter_type(source: dict[str, Any]) -> None:
    rows = [r for r in source["datasets"]["by_encounter_type"]["rows"] if r["encounter"]]
    found = {r["encounter_type"][:2]: (r["encounter"], r["encounter_pct"]) for r in rows}
    assert found["AV"][0] == 42000
    assert found["AV"][1] == pytest.approx(100 * 700 / 950)
    assert found["To"][0] == 57000


def test_trends_cover_five_years_and_are_standardised(source: dict[str, Any]) -> None:
    rows = [r for r in source["datasets"]["trend_encounter"]["rows"] if r["code"] == "AV"]
    assert (rows[0]["month"], rows[-1]["month"], len(rows)) == ("2021-01-01", "2025-12-01", 60)
    scores = [r["z_score"] for r in rows]
    assert sum(scores) == pytest.approx(0, abs=1e-9)
    assert sum(z * z for z in scores) / 59 == pytest.approx(1)


def test_an_exception_is_highlighted_as_its_check_says(source: dict[str, Any]) -> None:
    checks = source["datasets"]["check_summary"]["rows"]
    assert any(r["check"].startswith("DC 2.01") for r in checks)
    future = source["datasets"]["future_dates"]["rows"]
    assert [r["flag"] for r in future] == ["investigative"]


def test_the_network_column_is_optional(
    source: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The network's percentages are not part of the public copy."""
    monkeypatch.setattr(edc, "network_results", lambda: {})
    bare = ADAPTERS["edc"].build(edc_report())
    assert not any(r.get("network") for r in bare["datasets"]["check_summary"]["rows"])
    template = catalogue.get_template("edc.edc_report")
    assert template is not None
    doc = layout.normalise(template.layout)
    assert layout.validate_layout(doc, bare) == []
    model = render_model(doc, bare)
    tables = [b["table"] for s in model["sections"] for b in s["blocks"] if b.get("table")]
    assert "network" not in {c["name"] for t in tables for c in t["columns"]}


def test_sections_without_data_are_left_out(source: dict[str, Any]) -> None:
    template = catalogue.get_template("edc.edc_report")
    assert template is not None
    shown = {s["id"] for s in render_model(layout.normalise(template.layout), source)["sections"]}
    assert {"toc", "table_ia", "chart_ia", "chart_ib"} <= shown
    assert "chart_id" not in shown  # no lab results in the sample
