"""The EDC checks: rules over the characterization, and the run that saves it.

The rules (``edc_*`` operators) are tested on hand-made characterization rows;
the numbers themselves on the invented ``edc_small`` dataset with DuckDB. The
conformance suite runs every check on every engine.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from ovid2.cdm.registry import get_cdm
from ovid2.core.engines.dsl import use_engine
from ovid2.core.engines.registry import load_engine_class
from ovid2.core.events import EventBus
from ovid2.transformations.quality.characterization import (
    DEFAULT_SPEC,
    MISSING,
    SCHEMA,
    Characterization,
    CharacterizationRow,
    load_spec,
)
from ovid2.transformations.quality.characterize import (
    Characterizer,
    add_months,
    read_characterization,
)
from ovid2.transformations.quality.ops import OpContext, fetch_rows, get_operator
from ovid2.transformations.quality.registry import (
    characterization_of,
    get_spec,
    select_specs,
)
from ovid2.transformations.quality.report import build_report
from ovid2.transformations.quality.results import CheckNotApplicable
from ovid2.transformations.quality.runner import HealthCheckRunner, all_candidate_tables

DATASET = Path(__file__).resolve().parents[2] / "fixtures/algorithms/_datasets/edc_small.yaml"


# --------------------------------------------------------------------------- #
# Rules over hand-made numbers                                                 #
# --------------------------------------------------------------------------- #


def _row(dataset: str, table: str, statistic: str, number: float | None = None, **more: str):
    return CharacterizationRow(
        dataset=dataset, table=table, statistic=statistic, number=number, **more
    )


def _facts(rows: list[CharacterizationRow], as_of: date = date(2026, 10, 20)) -> Characterization:
    facts = Characterization(as_of=as_of, spec_id=DEFAULT_SPEC, complete=True)
    facts.extend(rows)
    return facts


class _Given:
    """A characterizer that already knows the answer."""

    def __init__(self, facts: Characterization) -> None:
        self.facts = facts

    def ensure(self, _tables: Any, *, cohorts: bool = False) -> Characterization:
        return self.facts


def _check(check_id: str, rows: list[CharacterizationRow], previous=None, **changes: Any):
    spec = get_spec(check_id)
    assert spec is not None
    spec = replace(spec, **changes)
    ctx = OpContext(
        session=None,
        cdm=get_cdm("pcornet_7_0"),
        available_tables=frozenset(),
        count_fn=len,
        functions=object(),
        run_date=date(2026, 10, 20),
        characterizer=_Given(_facts(rows)),  # type: ignore[arg-type]
        prior_characterization=previous,
    )
    operator = get_operator(spec.operator)
    assert operator is not None
    return operator(ctx, spec)


def _months(first: tuple[int, int], count: int) -> list[str]:
    day = date(*first, 1)
    return [add_months(day, i).strftime("%Y_%m") for i in range(count)]


def test_a_share_is_judged_after_rounding() -> None:
    """The official report rounds first: 5.04 % prints 5.0 and passes."""
    known = _row("ENC_L3_N", "ENCOUNTER", "DISTINCT_N", 10_000, variable="PATID")
    label = {"variable": "DATE_COMPARISON", "category": "ADMIT_DATE < BIRTH_DATE"}

    def flagged(patients: int) -> bool:
        rows = _check(
            "2.03",
            [known, _row("XTBL_L3_DATE_LOGIC", "XTBL", "DISTINCT_PATID_N", patients, **label)],
        )
        assert rows[0].details["denominator"] == 10_000
        return rows[0].exception_flag

    assert not flagged(504)
    assert flagged(506)


def test_nothing_at_all_fails_a_coverage_check() -> None:
    rows = [
        _row("LAB_L3_RECORDC", "LAB_RESULT_CM", "ALL_N", 0, variable="KNOWN_TEST_RESULT"),
        _row("LAB_L3_N", "LAB_RESULT_CM", "ALL_N", 50, variable="PATID"),
        _row("LAB_L3_N", "LAB_RESULT_CM", "NULL_N", 0, variable="PATID"),
    ]
    (only,) = _check("3.09", rows)
    assert only.exception_flag and only.value_num == 0.0


def test_recent_month_compares_with_the_same_year_before() -> None:
    """Month -2 of a query in October 2026 is August 2026; the baseline ends in November 2025."""
    months = _months((2024, 11), 12)
    rows = [
        _row("ENC_L3_ENCTYPE_ADATE_YM", "ENCOUNTER", "RECORD_N", 100, category="AV",
             cross_category=m) for m in months
    ]  # fmt: skip
    august = _row(
        "ENC_L3_ENCTYPE_ADATE_YM",
        "ENCOUNTER",
        "RECORD_N",
        74,
        category="IP",
        cross_category="2026_08",
    )
    (short,) = [r for r in _check("3.07", [*rows, august]) if r.source_table == "ENCOUNTER"]
    assert (short.value_num, short.exception_flag) == (74.0, True)
    (enough,) = [
        r
        for r in _check("3.07", [*rows, replace(august, number=75.0)])
        if r.source_table == "ENCOUNTER"
    ]
    assert not enough.exception_flag


def _volume(changes: dict[str, float]):
    rows = [_row("XTBL_L3_DATES", "VITAL", "P5", text="2021_01", variable="MEASURE_DATE")]
    for i, month in enumerate(_months((2021, 1), 60)):
        number = changes.get(month, 1000.0 + (i % 3))
        rows.append(_row("VIT_L3_MDATE_YM", "VITAL", "RECORD_N", number, category=month))
    return [r for r in _check("2.08", rows) if r.metric == "MONTHLY_VOLUME_OUTLIER"]


def test_a_collapsed_month_is_an_outlier() -> None:
    (found,) = _volume({"2024_06": 400.0})
    assert found.value_str == "2024_06" and found.exception_flag


def test_recent_and_pandemic_months_are_not_judged() -> None:
    assert _volume({"2025_12": 0.0}) == []  # within the last 11 months
    assert _volume({}) == []


def test_small_series_are_not_judged() -> None:
    rows = [_row("XTBL_L3_DATES", "VITAL", "P5", text="2021_01", variable="MEASURE_DATE")]
    rows += [
        _row(
            "VIT_L3_MDATE_YM",
            "VITAL",
            "RECORD_N",
            0.0 if m == "2024_06" else 300.0 + i % 2,
            category=m,
        )
        for i, m in enumerate(_months((2021, 1), 60))
    ]
    assert not any(r.exception_flag for r in _check("2.08", rows))


def _deaths(records: float, patients: float) -> list[CharacterizationRow]:
    return [
        _row("DEATH_L3_N", "DEATH", "ALL_N", records, variable="PATID"),
        _row("DEATH_L3_N", "DEATH", "DISTINCT_N", patients, variable="PATID"),
    ]


def test_change_since_the_previous_refresh() -> None:
    rows = _check("4.01", _deaths(94, 96), previous=_facts(_deaths(100, 100)))
    by_metric = {r.metric: r for r in rows}
    assert by_metric["RECORDS_CHANGE_PCT"].value_num == -6.0
    assert by_metric["RECORDS_CHANGE_PCT"].exception_flag
    assert not by_metric["PATIENTS_CHANGE_PCT"].exception_flag
    assert by_metric["PATIENTS_CHANGE_PCT"].details["previous"] == 100


def test_a_table_that_emptied_is_a_full_decrease() -> None:
    rows = _check("4.01", _deaths(0, 0), previous=_facts(_deaths(10, 10)))
    assert {(r.value_num, r.exception_flag) for r in rows} == {(-100.0, True)}


def test_no_previous_refresh_is_not_applicable() -> None:
    with pytest.raises(CheckNotApplicable, match="previous refresh"):
        _check("4.01", _deaths(1, 1))


def test_missing_reads_dates_before_counts() -> None:
    facts = _facts(
        [
            _row("DEATH_L3_SOURCE", "DEATH", "RECORD_N", 4, variable="DEATH_SOURCE", category="L"),
            _row("DEATH_L3_SOURCE", "DEATH", "RECORD_N", 1, variable="DEATH_SOURCE", category="NI"),
            _row(
                "DEATH_L3_SOURCE", "DEATH", "RECORD_N", 2, variable="DEATH_SOURCE", category=MISSING
            ),
            _row("DEATH_L3_YM", "DEATH", "RECORD_N", 9, variable="DEATH_DATE", category="2020_01"),
            _row("XTBL_L3_DATES", "DEATH", "N", 5, variable="DEATH_DATE"),
            _row("XTBL_L3_DATES", "DEATH", "NMISS", 2, variable="DEATH_DATE"),
        ]
    )
    assert facts.missing("DEATH", "DEATH_SOURCE") == (2.0, 7.0, "DEATH_L3_SOURCE")
    assert facts.missing("DEATH", "DEATH_SOURCE", flavours=["NI"]) == (3.0, 7.0, "DEATH_L3_SOURCE")
    assert facts.missing("DEATH", "DEATH_DATE") == (2.0, 7.0, "XTBL_L3_DATES")
    assert facts.missing("DEATH", "DEATH_CAUSE") is None


# --------------------------------------------------------------------------- #
# The numbers, and the run that saves them                                     #
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def small() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(DATASET.read_text(encoding="utf-8"))
    return loaded


@pytest.fixture(scope="module")
def duck() -> Any:
    return load_engine_class("duckdb")({})


def _frames(engine: Any, tables: dict[str, Any]) -> dict[str, Any]:
    return {
        name: engine.create_typed_dataframe(
            [tuple(None if v is None else str(v) for v in r) for r in t["rows"]],
            [(c, "string") for c in t["columns"]],
        )
        for name, t in tables.items()
    }


class _Seen(EventBus):
    def __init__(self) -> None:
        self.events: list[Any] = []

    def emit(self, event: Any) -> None:
        self.events.append(event)


def _runner(engine: Any, small: dict[str, Any], bus: EventBus | None = None) -> HealthCheckRunner:
    runner = HealthCheckRunner(
        session=engine.get_session(),
        cdm=get_cdm("pcornet_7_0"),
        pipeline="demo",
        batch_id="b",
        instance_id="20260615-000000-abcdef",
        engine=engine,
        event_bus=bus or _Seen(),
        run_date=date.fromisoformat(small["run_date"]),
    )
    runner.frames.update(_frames(engine, small["tables"]))
    return runner


@pytest.fixture(scope="module")
def whole(duck: Any, small: dict[str, Any]) -> tuple[HealthCheckRunner, list[Any], _Seen]:
    """One run of every EDC check of the package, as ``dq_checks`` does it."""
    bus = _Seen()
    specs = [s for s in select_specs(packages=[DEFAULT_SPEC]) if s.id[0].isdigit()]
    with use_engine(duck):
        runner = _runner(duck, small, bus)
        outcomes = runner.run(
            specs,
            available_tables=frozenset(runner.frames),
            characterization=characterization_of(select_specs(packages=[DEFAULT_SPEC])),
        )
    return runner, outcomes, bus


def test_a_package_run_saves_the_characterization(whole: Any, duck: Any) -> None:
    runner, outcomes, bus = whole
    assert [o.check_id for o in outcomes if o.status == "error"] == []
    facts = runner.characterization
    assert facts is not None and facts.complete
    assert facts.refresh_max == date(2026, 5, 31)
    with use_engine(duck):
        frame = runner.build_characterization_dataframe()
        assert [str(c) for c in frame.columns] == [name for name, _type in SCHEMA]
        again = read_characterization(frame, duck.get_functions(), fetch_rows)
    assert again.as_of == date(2026, 6, 15)
    assert {tuple(r.as_list()) for r in again.rows} == {tuple(r.as_list()) for r in facts.rows}
    kinds = [(e.kind, e.payload.get("table")) for e in bus.events]
    assert ("table.started", "ENCOUNTER") in kinds and ("table.completed", "ENCOUNTER") in kinds


def test_the_report_carries_the_numbers(whole: Any) -> None:
    runner, outcomes, _bus = whole
    report = build_report(
        instance_id="i", pipeline="demo", batch_id="b", cdm="pcornet_7_0", input_address="a",
        output_address="o", outcomes=outcomes, characterization=runner.characterization,
    )  # fmt: skip
    assert (report["datamart_id"], report["refresh_date"]) == ("DM01", "2026-05-31")
    back = Characterization.from_report_dict(report["characterization"])
    assert back.number("ENC_L3_N", "DISTINCT_N", table="ENCOUNTER", variable="PATID") == 9
    skipped = {c["id"]: c.get("skip_reason") for c in report["checks"]}
    assert "previous refresh" in skipped["4.01"]


def test_the_lookback_leaves_old_records_out(whole: Any) -> None:
    """E14 is of 2010, more than ten years before the query date."""
    facts = whole[0].characterization
    assert facts.number("DATAMART_ALL", "RECORD_N", table="ENCOUNTER") == 17
    assert facts.number("ENC_L3_N", "ALL_N", table="ENCOUNTER", variable="ENCOUNTERID") == 16


def test_a_table_that_fails_leaves_no_partial_numbers(duck: Any, small: dict[str, Any]) -> None:
    with use_engine(duck):
        frames = _frames(duck, small["tables"])
        spec = copy.deepcopy(load_spec(DEFAULT_SPEC))
        spec["tables"]["VITAL"]["completeness"] = {
            "dataset": "VIT_L3_X", "rows": {"BAD": "NO_SUCH_COLUMN IS NOT NULL"},
        }  # fmt: skip
        characterizer = Characterizer(
            spec,
            fetch=fetch_rows,
            frames=frames,
            functions=duck.get_functions(),
            cdm=get_cdm("pcornet_7_0"),
            as_of=date(2026, 6, 15),
        )
        result = characterizer.run()
        assert not result.complete
        assert set(characterizer.failures) == {"VITAL"}
        assert not any(
            r.table == "VITAL" and r.dataset != "XTBL_L3_REFRESH_DATE" for r in result.rows
        )
        assert result.has("LAB_L3_N")
        with pytest.raises(RuntimeError, match="VITAL could not be characterized"):
            characterizer.ensure(["VITAL"])


@pytest.mark.parametrize(
    ("born", "died", "age"),
    [
        ("2000-06-16", None, 25),
        ("2000-06-15", None, 26),
        ("2000-06-15", "2010-06-14", 9),
        ("2010-06-20", "2010-06-14", 0),  # by less than a year: cut towards zero
        ("2012-06-20", "2010-06-14", -2),
    ],
)
def test_age_is_in_whole_years(duck: Any, born: str, died: str | None, age: int) -> None:
    tables = {
        "DEMOGRAPHIC": {"columns": ["PATID", "BIRTH_DATE"], "rows": [["P1", born]]},
        "DEATH": {"columns": ["PATID", "DEATH_DATE"], "rows": [["P1", died]] if died else []},
    }
    with use_engine(duck):
        facts = Characterizer(
            DEFAULT_SPEC,
            fetch=fetch_rows,
            frames=_frames(duck, tables),
            functions=duck.get_functions(),
            cdm=get_cdm("pcornet_7_0"),
            as_of=date(2026, 6, 15),
        ).ensure(["DEMOGRAPHIC"])
    assert facts.number("DEM_L3_AGEYRSDIST1", "MIN", variable="AGE") == age


def test_only_a_whole_package_saves_the_characterization() -> None:
    assert characterization_of(select_specs(packages=[DEFAULT_SPEC])) == DEFAULT_SPEC
    assert characterization_of(select_specs(checks=["1.05", "3.03"])) is None
    assert characterization_of(select_specs(packages=["20r1"])) is None


def test_a_single_check_also_reads_the_tables_it_compares_with() -> None:
    tables = all_candidate_tables(select_specs(checks=["1.12"]))
    assert {"HARVEST", "DEMOGRAPHIC", "DEATH", "ENCOUNTER", "PROVIDER"} <= set(tables)
    pools = all_candidate_tables(select_specs(checks=["2.09"]))
    assert {"VITAL", "PRESCRIBING", "LAB_RESULT_CM"} <= set(pools)
