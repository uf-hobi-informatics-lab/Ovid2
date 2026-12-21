"""Snowpark: the deduplicator's key-conflict policy, through the checkpoint path.

The Snowpark leg of the case pinned for Spark (``tests/unit/test_deduplicator.py``)
and DuckDB (``test_duckdb_dedup_conflicts.py``): same rows, same expected
kept rows and conflict frame.

It runs offline on Snowpark's local-testing emulator, so it needs no Snowflake
account. The emulator lacks three Snowflake builtins that Ovid2's Snowpark
column layer emits (``TRY_TO_DOUBLE`` for Spark-style numeric comparison,
``TYPEOF`` / ``AS_DOUBLE`` for Spark-style string casts). They are patched
here for the emulator only, with the Snowflake meaning; nothing in ``src/``
changes. ``SnowparkEngine.checkpoint`` (a transient ``save_as_table``) runs
as is. The real-Snowflake leg is the conformance fixture
``tests/fixtures/algorithms/deduplicator/composite_key`` run with
``OVID2_TEST_SNOWPARK_ENGINE``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("snowflake.snowpark")
import pandas as pd
from snowflake.snowpark import Session
from snowflake.snowpark.mock import ColumnEmulator, ColumnType, patch
from snowflake.snowpark.types import DoubleType, StringType

from ovid2.core.engines import dsl
from ovid2.core.engines.snowpark import SnowparkEngine, SnowparkEngineSession
from ovid2.transformations.deduplicators.base import Deduplicator

pytestmark = pytest.mark.unit

_ROWS = [
    ("1", "A", "x"),
    ("1", "A", "x"),  # exact duplicate
    ("1", "B", "z"),  # key conflict ...
    ("1", "B", "y"),  # ... least payload
    (None, "A", "n1"),  # null key part: every copy kept
    (None, "A", "n1"),
    ("", "A", "e1"),  # empty key part: kept
    ("3", "C", "w"),
]


def _emulated(values: Any, sf_type: Any) -> ColumnEmulator:
    out = ColumnEmulator(values)
    out.sf_type = ColumnType(sf_type, True)
    return out


def _try_to_double(col: ColumnEmulator, _fmt: Any = None) -> ColumnEmulator:
    """Snowflake ``TRY_TO_DOUBLE``: the number, or NULL on garbage.

    Newer Snowpark emulators (1.58+) call it with an optional format argument.
    """
    return _emulated(pd.to_numeric(col, errors="coerce"), DoubleType())


def _typeof(col: ColumnEmulator, *_args: Any) -> ColumnEmulator:
    """Snowflake ``TYPEOF`` over a variant: only the DOUBLE / text split is used."""
    return _emulated(
        col.map(lambda v: None if v is None else ("DOUBLE" if isinstance(v, float) else "VARCHAR")),
        StringType(),
    )


def _as_double(col: ColumnEmulator, *_args: Any) -> ColumnEmulator:
    """Snowflake ``AS_DOUBLE`` over a variant."""
    return _emulated(pd.to_numeric(col, errors="coerce"), DoubleType())


@pytest.fixture()
def engine() -> Iterator[SnowparkEngine]:
    patch("try_to_double")(_try_to_double)
    patch("typeof")(_typeof)
    patch("as_double")(_as_double)
    native = Session.builder.config("local_testing", True).create()
    eng = SnowparkEngine(args={}, secrets={})
    # Bind the emulator session; get_session() would otherwise connect.
    eng._native = native
    eng._session = SnowparkEngineSession(native, eng)
    dsl.set_active_engine(eng)
    yield eng
    dsl.set_active_engine(None)
    native.close()


def _df(engine: SnowparkEngine) -> Any:
    return engine.get_session().createDataFrame(_ROWS, "ID string, K string, V string")


def _sort(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    return sorted(rows, key=lambda r: tuple("" if c is None else str(c) for c in r))


def _rows(frame: Any) -> list[tuple[Any, ...]]:
    return _sort([tuple(r) for r in frame.collect()])


def test_hold_out(engine: SnowparkEngine) -> None:
    result = Deduplicator("t", key_fields=["ID", "K"], engine=engine, on_conflict="hold_out").split(
        _df(engine)
    )
    assert _rows(result.kept) == _sort(
        [
            ("", "A", "e1"),
            ("1", "A", "x"),
            ("3", "C", "w"),
            (None, "A", "n1"),
            (None, "A", "n1"),
        ]
    )
    assert _rows(result.conflicts) == [("1", "B", "y"), ("1", "B", "z")]


def test_keep_least(engine: SnowparkEngine) -> None:
    result = Deduplicator(
        "t", key_fields=["ID", "K"], engine=engine, on_conflict="keep_least"
    ).split(_df(engine))
    kept = _rows(result.kept)
    assert ("1", "B", "y") in kept and ("1", "B", "z") not in kept
    assert len(kept) == 6
    assert result.kept.columns == ["ID", "K", "V"]
    assert _rows(result.conflicts) == [("1", "B", "y"), ("1", "B", "z")]


def test_ignored_surrogate_is_not_a_conflict(engine: SnowparkEngine) -> None:
    result = Deduplicator(
        "t", key_fields=["ID", "K"], engine=engine, on_conflict="hold_out", ignore_fields=["V"]
    ).split(_df(engine))
    assert ("1", "B", "y") in _rows(result.kept)
    assert ("1", "B", "z") not in _rows(result.kept)
    assert _rows(result.conflicts) == []
