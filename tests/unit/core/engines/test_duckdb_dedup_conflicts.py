"""DuckDB: the deduplicator's key-conflict policy, through the checkpoint path."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("duckdb")

from ovid2.core.engines import dsl
from ovid2.core.engines.duckdb import DuckDBEngine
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


@pytest.fixture()
def engine() -> Iterator[DuckDBEngine]:
    eng = DuckDBEngine(args={"threads": 2, "memory_limit": "1GB"})
    dsl.set_active_engine(eng)
    yield eng
    eng.stop_session()
    dsl.set_active_engine(None)


def _df(engine: DuckDBEngine) -> Any:
    return engine.create_dataframe(_ROWS, "ID string, K string, V string")


def _sort(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    return sorted(rows, key=lambda r: tuple("" if c is None else str(c) for c in r))


def _rows(frame: Any) -> list[tuple[Any, ...]]:
    return sorted(
        (tuple(r) for r in frame.collect()),
        key=lambda r: tuple("" if c is None else str(c) for c in r),
    )


def test_hold_out(engine: DuckDBEngine) -> None:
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


def test_keep_least(engine: DuckDBEngine) -> None:
    result = Deduplicator(
        "t", key_fields=["ID", "K"], engine=engine, on_conflict="keep_least"
    ).split(_df(engine))
    kept = _rows(result.kept)
    assert ("1", "B", "y") in kept and ("1", "B", "z") not in kept
    assert len(kept) == 6
    assert result.kept.columns == ["ID", "K", "V"]
