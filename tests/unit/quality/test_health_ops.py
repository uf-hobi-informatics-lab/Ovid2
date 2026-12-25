"""Spark-backed unit tests for the data-health check operators + runner."""

from __future__ import annotations

import pytest

from ovid2.cdm.registry import get_cdm
from ovid2.transformations.quality.ops import OpContext, get_operator
from ovid2.transformations.quality.registry import get_spec, select_specs
from ovid2.transformations.quality.runner import HealthCheckRunner


@pytest.fixture()
def cdm():
    return get_cdm("pcornet_7_0")


def _ctx(spark, cdm, available, *, run_date=None, prior_tables=None):
    from ovid2.core.engines.registry import load_engine_class
    from ovid2.core.sources import local_file_reader

    engine = load_engine_class("pyspark")()
    engine._session = spark
    return OpContext(
        session=spark,
        cdm=cdm,
        available_tables=frozenset(available),
        count_fn=lambda df: int(df.count()),
        pipeline="test",
        run_date=run_date,
        prior_tables=prior_tables,
        functions=engine.get_functions(),
        reference_reader=local_file_reader(engine),
    )


def _register(spark, name, rows, cols):
    df = spark.createDataFrame(rows, cols)
    df.createOrReplaceTempView(name)


def test_table_present_flags_missing_required(spark, cdm) -> None:
    _register(spark, "DEMOGRAPHIC", [("P1", "M")], ["PATID", "SEX"])
    spec = get_spec("1.01")
    rows = get_operator("table_present")(_ctx(spark, cdm, {"DEMOGRAPHIC"}), spec)
    # HARVEST is required and absent -> exception.
    harvest = [r for r in rows if r.source_table == "HARVEST" and r.exception_flag]
    assert harvest and harvest[0].metric == "MISSING_REQUIRED_TABLE_FLAG"
    # DEMOGRAPHIC exists -> its exists flag is 1.
    demo = [r for r in rows if r.source_table == "DEMOGRAPHIC" and r.metric == "TABLE_EXISTS_FLAG"]
    assert demo and demo[0].value_num == 1.0


def test_pk_uniqueness_detects_duplicate(spark, cdm) -> None:
    _register(
        spark,
        "DEMOGRAPHIC",
        [("P1", "M"), ("P1", "F"), ("P2", "M")],
        ["PATID", "SEX"],
    )
    spec = get_spec("health.pk_uniqueness")
    rows = get_operator("pk_uniqueness")(_ctx(spark, cdm, {"DEMOGRAPHIC"}), spec)
    dup = [r for r in rows if r.metric == "DUPLICATE_PK_COUNT"]
    assert dup and dup[0].value_num == 1.0 and dup[0].exception_flag


def test_valueset_membership_flags_out_of_set(spark, cdm) -> None:
    _register(
        spark,
        "DEMOGRAPHIC",
        [("P1", "M"), ("P2", "F"), ("P3", "ZZ"), ("P4", "M")],
        ["PATID", "SEX"],
    )
    spec = get_spec("health.valueset_conformance")
    rows = get_operator("valueset_membership")(_ctx(spark, cdm, {"DEMOGRAPHIC"}), spec)
    pct = [r for r in rows if r.metric == "OUT_OF_VALUESET_PCT"]
    assert pct
    # 1 of 4 SEX values ('ZZ') is out of the valueset = 25%.
    assert pytest.approx(pct[0].value_num, abs=0.01) == 25.0
    assert pct[0].exception_flag


def test_future_date_flags(spark, cdm) -> None:
    _register(
        spark,
        "ENCOUNTER",
        [("E1", "P1", "2020-01-01"), ("E2", "P2", "2999-12-31")],
        ["ENCOUNTERID", "PATID", "ADMIT_DATE"],
    )
    spec = get_spec("health.future_date")
    rows = get_operator("future_date")(_ctx(spark, cdm, {"ENCOUNTER"}), spec)
    fut = [r for r in rows if r.metric == "FUTURE_DATE_ROWS"]
    assert fut and fut[0].value_num == 1.0 and fut[0].exception_flag


def test_future_date_names_the_columns(spark, cdm) -> None:
    _register(
        spark,
        "ENCOUNTER",
        [
            ("E1", "2020-01-01", "2020-01-02"),
            ("E2", "2999-12-31", "2020-01-02"),
            ("E3", "2999-12-31", "2999-12-31"),
        ],
        ["ENCOUNTERID", "ADMIT_DATE", "DISCHARGE_DATE"],
    )
    spec = get_spec("health.future_date")
    rows = get_operator("future_date")(_ctx(spark, cdm, {"ENCOUNTER"}), spec)
    fut = next(r for r in rows if r.metric == "FUTURE_DATE_ROWS")
    details = (
        fut.details if isinstance(fut.details, dict) else __import__("json").loads(fut.details)
    )
    assert fut.value_num == 2.0
    assert details["future_by_column"] == {"ADMIT_DATE": 2, "DISCHARGE_DATE": 1}


def test_orphan_fk_detects_dangling(spark, cdm) -> None:
    _register(spark, "DEMOGRAPHIC", [("P1",), ("P2",)], ["PATID"])
    _register(
        spark,
        "ENCOUNTER",
        [("E1", "P1"), ("E2", "P9")],
        ["ENCOUNTERID", "PATID"],
    )
    spec = get_spec("health.orphan_fk")
    rows = get_operator("orphan_fk")(_ctx(spark, cdm, {"DEMOGRAPHIC", "ENCOUNTER"}), spec)
    orphan = [r for r in rows if r.metric == "ORPHAN_ROWS" and r.source_table == "ENCOUNTER"]
    assert orphan and orphan[0].value_num == 1.0 and orphan[0].exception_flag


def test_null_rate(spark, cdm) -> None:
    _register(
        spark,
        "DEMOGRAPHIC",
        [("P1", None), ("P2", None), ("P3", "M"), ("P4", None)],
        ["PATID", "SEX"],
    )
    spec = get_spec("health.null_rate")
    rows = get_operator("null_rate")(_ctx(spark, cdm, {"DEMOGRAPHIC"}), spec)
    sex = [r for r in rows if r.details and r.details.get("column") == "SEX"]
    assert sex and pytest.approx(sex[0].value_num, abs=0.01) == 75.0


def test_runner_end_to_end_status_and_dataframe(spark, spark_engine, cdm) -> None:
    _register(
        spark,
        "DEMOGRAPHIC",
        [("P1", "M"), ("P1", "F"), ("P3", "ZZ")],
        ["PATID", "SEX"],
    )
    runner = HealthCheckRunner(
        session=spark,
        cdm=cdm,
        pipeline="test",
        batch_id="b1",
        instance_id="20260101-000000-abcdef",
        engine=spark_engine,
    )
    specs = [
        s
        for s in select_specs(parts=None, checks=None)
        if s.id in ("1.01", "health.pk_uniqueness", "health.valueset_conformance")
    ]
    outcomes = runner.run(specs, available_tables=frozenset({"DEMOGRAPHIC"}))
    by_id = {o.check_id: o for o in outcomes}
    assert by_id["health.pk_uniqueness"].status == "exception"  # duplicate PATID
    assert by_id["health.valueset_conformance"].status == "exception"  # ZZ out of SEX valueset
    df = runner.build_results_dataframe(outcomes)
    assert df.count() > 0
    assert df.columns[0] == "RUN_ID"


def _vocabulary_rows(rows, **wanted):
    """Metric rows whose ``details`` match every ``wanted`` key."""
    return {
        r.metric: r
        for r in rows
        if r.details and all(r.details.get(k) == v for k, v in wanted.items())
    }


def test_vocabulary_conformance_checks_each_dx_type_leg(spark, cdm) -> None:
    """DX is checked against ICD-10-CM or ICD-9-CM by DX_TYPE, never both."""
    _register(
        spark,
        "DIAGNOSIS",
        [
            ("D1", "E11.9", "10"),
            ("D2", "E119", "10"),  # punctuation ignored -> valid
            ("D3", "ZZZ.9", "10"),  # not ICD-10-CM
            ("D4", "250.00", "09"),
            ("D5", "E11.9", "09"),  # valid ICD-10-CM code under the ICD-9 leg -> invalid
            ("D6", "NI", "10"),  # flavour of null -> not counted
        ],
        ["DIAGNOSISID", "DX", "DX_TYPE"],
    )
    ctx = _ctx(spark, cdm, {"DIAGNOSIS"})
    ctx.vocabulary_frames = {
        "icd10cm": spark.createDataFrame(
            [("E11.9", None), ("E10.9", "D")], "concept_code string, invalid_reason string"
        ),
        "icd9cm": spark.createDataFrame(
            [("250.00", None)], "concept_code string, invalid_reason string"
        ),
    }
    spec = get_spec("health.vocabulary_conformance")
    rows = get_operator("vocabulary_conformance")(ctx, spec)

    icd10 = _vocabulary_rows(rows, vocabulary="icd10cm")
    assert icd10["CODED_ROWS"].value_num == 3.0
    assert icd10["INVALID_CODE_ROWS"].value_num == 1.0
    assert icd10["INVALID_CODE_PCT"].exception_flag
    assert icd10["INVALID_CODE_PCT"].details["when"] == {"column": "DX_TYPE", "in": ["10"]}

    icd9 = _vocabulary_rows(rows, vocabulary="icd9cm")
    assert icd9["CODED_ROWS"].value_num == 2.0
    assert icd9["INVALID_CODE_ROWS"].value_num == 1.0

    # No SNOMED rows were handed in and no slice file exists in the test
    # environment: the leg is reported as unavailable, not failed.
    snomed = _vocabulary_rows(rows, vocabulary="snomed")
    assert set(snomed) == {"VOCABULARY_UNAVAILABLE"}
    assert snomed["VOCABULARY_UNAVAILABLE"].value_str == "snomed"
    assert not snomed["VOCABULARY_UNAVAILABLE"].exception_flag


def test_vocabulary_conformance_reads_the_slice_file(spark, cdm, tmp_path, monkeypatch) -> None:
    """Without a handed-in frame the vocabulary's ``source_path`` file is read."""
    import dataclasses

    import ovid2.semantic as semantic

    slice_file = tmp_path / "loinc.csv"
    slice_file.write_text(
        "concept_id\tconcept_code\tinvalid_reason\n1\t2951-2\t\n2\t1234-5\tD\n",
        encoding="utf-8",
    )
    real = semantic.get_vocabulary("loinc")
    patched = dataclasses.replace(real, source_path=slice_file)
    monkeypatch.setattr(
        semantic, "get_vocabulary", lambda name: patched if name == "loinc" else real
    )
    _register(
        spark,
        "LAB_RESULT_CM",
        [("L1", "2951-2"), ("L2", "1234-5"), ("L3", "0000-0"), ("L4", None)],
        ["LAB_RESULT_CM_ID", "LAB_LOINC"],
    )
    spec = get_spec("health.vocabulary_conformance")
    rows = get_operator("vocabulary_conformance")(_ctx(spark, cdm, {"LAB_RESULT_CM"}), spec)
    loinc = _vocabulary_rows(rows, vocabulary="loinc", column="LAB_LOINC")
    assert loinc["CODED_ROWS"].value_num == 3.0
    assert loinc["INVALID_CODE_ROWS"].value_num == 1.0
    assert loinc["DEPRECATED_CODE_ROWS"].value_num == 1.0
    assert pytest.approx(loinc["INVALID_CODE_PCT"].value_num, abs=0.01) == 33.3333
