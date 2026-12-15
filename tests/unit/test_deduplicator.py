"""Unit tests for :class:`ovid2.transformations.deduplicators.base.Deduplicator`.

Uses the shared ``spark`` fixture in :mod:`tests.conftest`. Auto-skipped
when no JVM is available.
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("pyspark")

from pyspark.sql import SparkSession

from ovid2.transformations.deduplicators.base import Deduplicator


@pytest.mark.unit
def test_dedup_basic(spark: SparkSession) -> None:
    """Rows with identical composite keys collapse to one."""
    df = spark.createDataFrame(
        [
            ("P1",),
            ("P1",),
            ("P2",),
            ("P3",),
            ("P3",),
        ],
        ["PATID"],
    )
    result = Deduplicator("demographic").deduplicate(df).collect()
    patids = sorted(row["PATID"] for row in result)
    assert patids == ["P1", "P2", "P3"]


@pytest.mark.unit
def test_dedup_composite_key(spark: SparkSession) -> None:
    """Only rows matching on all composite-key columns collapse."""
    df = spark.createDataFrame(
        [
            ("E1", "250.00", "09"),
            ("E1", "250.00", "09"),  # duplicate
            ("E1", "250.00", "10"),  # different DX_TYPE — not a duplicate
            ("E2", "250.00", "09"),
        ],
        ["ENCOUNTERID", "DX", "DX_TYPE"],
    )
    result = Deduplicator("diagnosis").deduplicate(df).collect()
    keys = sorted((row["ENCOUNTERID"], row["DX"], row["DX_TYPE"]) for row in result)
    assert keys == [
        ("E1", "250.00", "09"),
        ("E1", "250.00", "10"),
        ("E2", "250.00", "09"),
    ]


@pytest.mark.unit
def test_dedup_null_key_passthrough(spark: SparkSession) -> None:
    """Rows with any null key column pass through unchanged (never dedup'd)."""
    df = spark.createDataFrame(
        [
            ("P1",),
            ("P1",),
            (None,),
            (None,),  # two null-key rows must both survive
            ("",),  # empty-string key is also passthrough
            ("",),
        ],
        ["PATID"],
    )
    result = Deduplicator("demographic").deduplicate(df).collect()
    patids = sorted(str(row["PATID"]) for row in result)
    # One "P1" (deduped), two "None"s (passthrough), two ""s (passthrough)
    assert patids == ["", "", "None", "None", "P1"]


@pytest.mark.unit
def test_dedup_unknown_table_raises() -> None:
    """Instantiating for an unknown table fails with a helpful message."""
    with pytest.raises(ValueError, match="No composite key"):
        Deduplicator("not_a_real_table")


def _sort(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    return sorted(rows, key=lambda r: tuple("" if c is None else str(c) for c in r))


def _rows(df: object) -> list[tuple[object, ...]]:
    return sorted(
        (tuple(r) for r in df.collect()),  # type: ignore[attr-defined]
        key=lambda r: tuple("" if c is None else str(c) for c in r),
    )


_CONFLICT_ROWS = [
    ("a", "1", "x"),
    ("a", "1", "x"),  # exact duplicate
    ("a", "2", "z"),  # key conflict ...
    ("a", "2", "y"),  # ... smallest payload is "y"
    ("b", "1", "w"),
    ("", "1", "e"),
    (None, "1", "n"),
]


@pytest.mark.unit
def test_hold_out_removes_every_conflicting_row(spark: SparkSession) -> None:
    """hold_out keeps no row of a conflicting key and returns them as conflicts."""
    df = spark.createDataFrame(_CONFLICT_ROWS, ["K1", "K2", "V"])
    result = Deduplicator("t", key_fields=["K1", "K2"], on_conflict="hold_out").split(df)
    assert _rows(result.kept) == _sort(
        [
            ("", "1", "e"),
            ("a", "1", "x"),
            ("b", "1", "w"),
            (None, "1", "n"),
        ]
    )
    assert _rows(result.conflicts) == [("a", "2", "y"), ("a", "2", "z")]


@pytest.mark.unit
def test_keep_least_is_the_documented_tie_break(spark: SparkSession) -> None:
    """keep_least keeps the row with the smallest non-key values; still reports the conflict."""
    df = spark.createDataFrame(_CONFLICT_ROWS, ["K1", "K2", "V"])
    result = Deduplicator("t", key_fields=["K1", "K2"], on_conflict="keep_least").split(df)
    kept = _rows(result.kept)
    assert ("a", "2", "y") in kept and ("a", "2", "z") not in kept
    assert len(kept) == 5
    assert _rows(result.conflicts) == [("a", "2", "y"), ("a", "2", "z")]


@pytest.mark.unit
def test_salt_column_name_collision(spark: SparkSession) -> None:
    """A user column named like the salt/count helpers survives untouched."""
    df = spark.createDataFrame(
        [("P1", "s1", "n1"), ("P1", "s1", "n1")], ["PATID", "__dedup_salt", "__dedup_n"]
    )
    out = Deduplicator("t", key_fields=["PATID"]).deduplicate(df)
    assert out.columns == ["PATID", "__dedup_salt", "__dedup_n"]
    assert _rows(out) == [("P1", "s1", "n1")]


@pytest.mark.unit
def test_no_key_is_whole_row_distinct(spark: SparkSession) -> None:
    """A table without a key gets a plain distinct and no conflict frame."""
    df = spark.createDataFrame([("x",), ("x",), ("y",)], ["V"])
    result = Deduplicator("t", key_fields=[]).split(df)
    assert _rows(result.kept) == _sort([("x",), ("y",)])
    assert result.conflicts is None


@pytest.mark.unit
def test_unknown_policy_raises() -> None:
    with pytest.raises(ValueError, match="on_conflict"):
        Deduplicator("t", key_fields=["K"], on_conflict="first")


@pytest.mark.unit
def test_builder_choices_match_settings() -> None:
    """The builder's DEDUP_ON_CONFLICT select offers exactly the known policies."""
    from ovid2.config.settings import DEDUP_ON_CONFLICT_CHOICES
    from ovid2.tools.pipeline_identity import IDENTITY_FIELDS

    field = next(f for f in IDENTITY_FIELDS if f.key == "DEDUP_ON_CONFLICT")
    assert field.choices == DEDUP_ON_CONFLICT_CHOICES


@pytest.mark.unit
def test_surrogate_id_only_difference_is_a_duplicate(spark: SparkSession) -> None:
    """DIAGNOSIS rows that differ only in DIAGNOSISID (cdm dedup_ignore) keep the least id."""
    df = spark.createDataFrame(
        [
            ("E1", "M79.89", "10", "D2", "P"),
            ("E1", "M79.89", "10", "D1", "P"),  # same record, other surrogate id
            ("E2", "L02.215", "10", "D3", "P"),
            ("E2", "L02.215", "10", "D4", "S"),  # PDX differs: a real conflict
        ],
        ["ENCOUNTERID", "DX", "DX_TYPE", "DIAGNOSISID", "PDX"],
    )
    result = Deduplicator("diagnosis", on_conflict="hold_out").split(df)
    assert _rows(result.kept) == [("E1", "M79.89", "10", "D1", "P")]
    assert _rows(result.conflicts) == _sort(
        [("E2", "L02.215", "10", "D3", "P"), ("E2", "L02.215", "10", "D4", "S")]
    )


@pytest.mark.unit
def test_cdm_declares_surrogate_ids() -> None:
    from ovid2.cdm.registry import get_cdm

    cdm = get_cdm("pcornet_7_0")
    assert cdm.dedup_ignore_for("diagnosis") == ("DIAGNOSISID",)
    assert cdm.dedup_ignore_for("procedures") == ("PROCEDURESID",)
    assert cdm.dedup_ignore_for("vital") == ("VITALID",)
    assert cdm.dedup_ignore_for("demographic") == ()
    for table, cols in cdm.dedup_ignore_columns.items():
        assert not set(cols) & set(cdm.dedup_key_for(table))
