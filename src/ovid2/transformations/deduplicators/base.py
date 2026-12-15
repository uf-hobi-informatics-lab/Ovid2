"""Composite-key deduplicator with a declared key-conflict policy.

A table's composite key (from the CDM handle) says which rows are the
*same record*. Two rows that share a complete key can be:

* **exact duplicates** — every column equal. They are interchangeable, so
  one copy is kept and nothing is reported. Columns the CDM lists in
  ``dedup_ignore_columns`` (a table's own surrogate id, when its dedup key
  is a natural key without it) do not count: rows that differ only there
  are duplicates too, and the row with the least id is kept.
* **key conflicts** — the key is equal but some other column differs. A
  key-only ``dropDuplicates`` keeps one of them *without saying which*, so
  Spark, DuckDB and Snowpark can keep the same keys but different records.
  This module never does that. The ``on_conflict`` policy decides:

  - ``hold_out`` (default): every row of a conflicting key leaves the main
    output and is returned as the *conflict frame* (written beside the
    table as ``<table>_key_conflicts`` and counted by the
    ``pk_conflicts`` health check).
  - ``keep_least``: one row per key is kept by a documented tie-break —
    the row whose non-key columns, cast to string and compared left to
    right in table order (nulls first), are smallest. Every engine keeps
    the same row. The conflict frame still carries every conflicting row
    so the conflict is counted.

Rows whose key has a null or empty-string component are *incomplete*: they
cannot be matched to anything, so they pass through untouched (null-key
passthrough, ``OVID2_DEDUP_NULL_KEY_PASSTHROUGH``).

Exact duplicates are removed with a distinct — salted in two stages on Spark
(``OVID2_DEDUP_SALT_BUCKETS``) to spread a hot bucket. The salt
only touches whole-row duplicates, so the result does not depend on it.

Composite keys are resolved through the CDM handle passed on the pipeline
context — this module contains no CDM-specific imports.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from functools import reduce
from typing import TYPE_CHECKING, Any, ClassVar

from ovid2.config.capabilities import Capability
from ovid2.config.settings import (
    DEDUP_NULL_KEY_PASSTHROUGH,
    DEDUP_ON_CONFLICT,
    DEDUP_ON_CONFLICT_CHOICES,
    DEDUP_SALT_BUCKETS,
)
from ovid2.core.engines import dsl

if TYPE_CHECKING:
    from ovid2.cdm.handle import CdmHandle
    from ovid2.core.engines.base import BaseEngine

_SALT_COL: str = "__dedup_salt"
_COUNT_COL: str = "__dedup_n"
_RANK_COL: str = "__dedup_rank"

#: Keep no row of a conflicting key; return them all as the conflict frame.
HOLD_OUT: str = "hold_out"
#: Keep the least row (documented tie-break) of a conflicting key.
KEEP_LEAST: str = "keep_least"


@dataclass(frozen=True)
class DedupResult:
    """The two outputs of :meth:`Deduplicator.split`.

    Attributes:
        kept: The deduplicated table (lazy).
        conflicts: Every row whose complete key is shared by a row that
            differs outside the key (lazy), with the table's own columns.
            ``None`` when the table has no key.
    """

    kept: Any
    conflicts: Any | None


def _fresh(name: str, taken: list[str]) -> str:
    """Return ``name`` suffixed with ``_`` until it collides with no column."""
    while name in taken:
        name = f"{name}_"
    return name


class Deduplicator:
    """Composite-key deduplicator with a key-conflict policy.

    Attributes:
        table_name: The CDM table being deduplicated.
        key_fields: Composite-key columns resolved from the CDM handle.
        ignore_fields: Columns ignored when comparing two rows of one key —
            the table's own surrogate id when the key is a natural key
            without it (``cdm.dedup_ignore_for``). Rows that differ only
            there are duplicates: the one with the least id is kept.
        on_conflict: ``hold_out`` or ``keep_least`` (see module docstring).
        engine: Optional compute engine. When given, the deduplicated base
            is checkpointed (``engine.checkpoint``) before it branches into
            kept rows and conflicts, so engines that do not share a plan
            across consumers (DuckDB) run the upstream plan once.
    """

    #: Engine capabilities this algorithm uses (checked by contract).
    REQUIRES: ClassVar[frozenset[Capability]] = frozenset(
        {
            Capability.WINDOW,
            Capability.CHECKPOINT,
            Capability.FN_COL,
            Capability.FN_LIT,
            Capability.FN_RAND,
            Capability.FN_SUM,
            Capability.FN_ROW_NUMBER,
        }
    )

    def __init__(
        self,
        table_name: str,
        *,
        cdm: CdmHandle | None = None,
        key_fields: list[str] | None = None,
        engine: BaseEngine | None = None,
        on_conflict: str | None = None,
        ignore_fields: list[str] | None = None,
    ) -> None:
        """Initialise the deduplicator.

        Args:
            table_name: The CDM table being deduplicated.
            cdm: The CDM handle to consult for composite keys. When
                omitted and ``key_fields`` is also omitted, defaults to
                the pcornet_7_0 registration for backwards compatibility.
            key_fields: Explicit override for the composite key. When
                supplied, ``cdm`` is not consulted.
            engine: Optional compute engine (see class docstring).
            on_conflict: ``hold_out`` / ``keep_least``; ``None`` uses
                ``OVID2_DEDUP_ON_CONFLICT`` (default ``hold_out``).
            ignore_fields: Explicit override for the ignored columns. When
                omitted they come from the CDM handle (none when
                ``key_fields`` is given).

        Raises:
            ValueError: If the table has no composite key in the CDM, or
                ``on_conflict`` is not a known policy.
        """
        self.table_name: str = table_name
        self.engine: BaseEngine | None = engine
        policy = on_conflict or DEDUP_ON_CONFLICT
        if policy not in DEDUP_ON_CONFLICT_CHOICES:
            raise ValueError(
                f"Unknown dedup on_conflict '{policy}'; "
                f"expected one of {', '.join(DEDUP_ON_CONFLICT_CHOICES)}."
            )
        self.on_conflict: str = policy
        self.ignore_fields: list[str] = list(ignore_fields or [])
        if key_fields is not None:
            self.key_fields: list[str] = list(key_fields)
            return

        if cdm is None:
            # Default to the pcornet handle so callers that don't yet plumb
            # the CDM through the context keep working. Once every call
            # site passes ``cdm=``, this fallback can be removed.
            from ovid2.cdm.registry import get_cdm

            cdm = get_cdm("pcornet_7_0")

        try:
            self.key_fields = list(cdm.dedup_key_for(table_name))
        except ValueError as exc:
            raise ValueError(
                f"No composite key for table '{table_name}' in CDM '{cdm.name}'."
            ) from exc
        if ignore_fields is None:
            self.ignore_fields = list(cdm.dedup_ignore_for(table_name))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def deduplicate(self, df: Any) -> Any:
        """Return ``df`` deduplicated per the policy (the kept rows only).

        Args:
            df: Input DataFrame.

        Returns:
            Deduplicated DataFrame (lazy).
        """
        return self.split(df).kept

    def split(self, df: Any) -> DedupResult:
        """Deduplicate ``df`` and return the kept rows and the key conflicts.

        Args:
            df: Input DataFrame.

        Returns:
            :class:`DedupResult` — both frames lazy, same columns as ``df``.
        """
        if not self.key_fields:
            return DedupResult(kept=self._distinct(df), conflicts=None)

        columns = list(df.columns)
        if DEDUP_NULL_KEY_PASSTHROUGH:
            predicate = self._build_full_key_predicate()
            complete = df.filter(predicate)
            incomplete: Any | None = df.filter(~predicate)
        else:
            complete = df
            incomplete = None

        # Whole-row duplicates are interchangeable: drop them first, so only
        # rows that genuinely disagree outside the key are left to count.
        distinct = self._collapse_ignored(self._distinct(complete), columns)
        count_col = _fresh(_COUNT_COL, columns)
        keys = [dsl.col(k) for k in self.key_fields]
        counted = distinct.withColumn(
            count_col, dsl.sum(dsl.lit(1)).over(dsl.Window.partitionBy(*keys))
        )
        if self.engine is not None:
            # kept + conflicts both read this; materialise it once.
            counted = self.engine.checkpoint(counted, f"dedup_{self.table_name}")

        conflicts = counted.filter(dsl.col(count_col) > dsl.lit(1)).select(*columns)
        if self.on_conflict == KEEP_LEAST:
            rank_col = _fresh(_RANK_COL, [*columns, count_col])
            others = [c for c in columns if c not in self.key_fields]
            order = [dsl.col(c).cast("string").asc() for c in others] or [dsl.lit(1)]
            window = dsl.Window.partitionBy(*keys).orderBy(*order)
            kept = (
                counted.withColumn(rank_col, dsl.row_number().over(window))
                .filter(dsl.col(rank_col) == dsl.lit(1))
                .select(*columns)
            )
        else:
            kept = counted.filter(dsl.col(count_col) == dsl.lit(1)).select(*columns)

        if incomplete is not None:
            kept = kept.unionByName(incomplete)
        return DedupResult(kept=kept, conflicts=conflicts)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _collapse_ignored(self, df: Any, columns: list[str]) -> Any:
        """Keep one row per value of every non-ignored column (the least id).

        Rows that differ only in an ignored column (a surrogate id) are
        duplicates, not a key conflict. The survivor is the row whose
        ignored columns, cast to string, are smallest (nulls first).
        """
        ignore = [c for c in self.ignore_fields if c in columns]
        if not ignore:
            return df
        rest = [c for c in columns if c not in ignore]
        rank_col = _fresh(_RANK_COL, columns)
        window = dsl.Window.partitionBy(*[dsl.col(c) for c in rest]).orderBy(
            *[dsl.col(c).cast("string").asc() for c in ignore]
        )
        return (
            df.withColumn(rank_col, dsl.row_number().over(window))
            .filter(dsl.col(rank_col) == dsl.lit(1))
            .select(*columns)
        )

    def _build_full_key_predicate(self) -> Any:
        """Build a predicate that is true iff every key column is populated."""
        predicates = [dsl.col(k).isNotNull() & (dsl.col(k) != dsl.lit("")) for k in self.key_fields]
        return reduce(operator.and_, predicates)

    def _distinct(self, df: Any) -> Any:
        """Drop whole-row duplicates, salted in two stages for skew relief.

        Every column is part of the dedup key, so whichever copy survives is
        identical to the others: the salt changes the plan, never the rows.
        Salting is a Spark skew mitigation; DuckDB and Snowpark plan their
        own aggregation and get a plain distinct.
        """
        spark = self.engine is None or getattr(self.engine, "session_is_spark", True)
        if DEDUP_SALT_BUCKETS < 2 or not spark:
            return df.dropDuplicates()
        salt_col = _fresh(_SALT_COL, list(df.columns))
        salted = df.withColumn(
            salt_col,
            (dsl.rand(seed=42) * dsl.lit(int(DEDUP_SALT_BUCKETS))).cast("int"),
        )
        return salted.dropDuplicates().drop(salt_col).dropDuplicates()
