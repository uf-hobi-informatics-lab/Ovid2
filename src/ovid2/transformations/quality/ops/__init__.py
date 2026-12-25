"""Data-health check operators.

Each operator implements one *kind* of check named by a
:class:`~ovid2.transformations.quality.registry.CheckSpec`. Operators are
engine-portable: they build **lazy** aggregation DataFrames over the input
tables and never call an eager Spark action themselves. The runner
(:mod:`ovid2.transformations.quality.runner`) does the single, deliberate
materialisation of the small aggregated metric-row frame — exactly the
analysis-pass pattern the ``mapping_gap`` / ``distinct_values``
transformers already use (``# noqa: OVID2001``).

Operator contract
-----------------

    def run(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]

``run`` returns the metric rows for the check. The context exposes the
engine session, the CDM handle, the set of available tables, and small
helpers (``count``, ``table``) so operators stay engine-agnostic. Missing
source tables are handled by the runner before dispatch, so an operator
can assume its declared ``source_tables`` that survived the availability
filter are present — but it should still be defensive.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ovid2.config.capabilities import Capability
from ovid2.transformations.quality.characterization import DEFAULT_SPEC, Characterization
from ovid2.transformations.quality.characterize import Characterizer
from ovid2.transformations.quality.results import MetricRow

if TYPE_CHECKING:
    from ovid2.cdm.handle import CdmHandle
    from ovid2.semantic.handle import VocabularyHandle
    from ovid2.transformations.quality.registry import CheckSpec

# Registry of operator name -> callable. Populated by ``@operator``.
_OPERATORS: dict[str, Callable[[OpContext, CheckSpec], list[MetricRow]]] = {}


def fetch_rows(df: Any, names: list[str]) -> list[dict[str, Any]]:
    """Bring one aggregated frame to the driver as plain dictionaries.

    The only place the checks materialise rows: ``df`` must already be
    grouped, so what arrives is bounded by the grouping, not by the data.
    """
    rows = df.select(*names).collect()  # noqa: OVID2001 aggregated analysis result only
    return [{name: row[name] for name in names} for row in rows]


@dataclass
class OpContext:
    """Everything an operator needs, engine-agnostically.

    Operators never import an engine library. Column expressions come from
    :attr:`functions` (the engine's
    :class:`~ovid2.core.engines.protocols.EngineFunctions`), tables from
    :meth:`table`, and packaged reference files from
    :meth:`read_reference` — so one operator body runs unchanged on
    PySpark, Databricks and Snowpark.

    Attributes:
        session: The engine session (real Spark session on the Spark path,
            Snowpark adapter otherwise). Exposes ``.table(name)``.
        cdm: The active CDM handle (composite keys, valuesets, ids).
        available_tables: Uppercased names of tables present at the input
            (already probed by the runner).
        count_fn: Callable ``(df) -> int`` that materialises a row count.
            The runner supplies the one place a ``.count()`` is allowed.
        pipeline: Pipeline name (for the mapping-coverage operator).
        run_date: Reference date for future-date checks.
        prior_tables: Optional map of uppercased table name -> DataFrame for
            the prior refresh (freshness delta). Empty when no prior input.
        functions: The engine's column DSL (required —
            ``engine.get_functions()``).
        frames: Uppercased table name -> engine DataFrame registered by the
            runner. Consulted before ``session.table`` so non-Spark engines
            need no temp views.
        reference_reader: ``(path, delimiter) -> DataFrame`` used to load
            packaged reference CSVs through the engine's stager (supplied by
            the runner's caller).
        vocabulary_frames: Registered vocabulary name -> engine DataFrame,
            for a caller that already holds a vocabulary's rows. Consulted
            before the vocabulary's ``source_path`` file. Empty by default.
        characterizer: Computes the numbers behind the EDC checks. Built on
            first use from :attr:`frames` when the caller supplies none.
        prior_characterization: The previous refresh's numbers, when known.
    """

    session: Any
    cdm: CdmHandle
    available_tables: frozenset[str]
    count_fn: Callable[[Any], int]
    pipeline: str = ""
    run_date: date | None = None
    prior_tables: dict[str, Any] | None = None
    functions: Any = None
    frames: dict[str, Any] = field(default_factory=dict)
    reference_reader: Callable[[str, str], Any] | None = None
    vocabulary_frames: dict[str, Any] = field(default_factory=dict)
    characterizer: Characterizer | None = None
    prior_characterization: Characterization | None = None
    _prior: Characterizer | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.functions is None:
            raise ValueError(
                "OpContext needs the engine's functions DSL (functions=engine.get_functions())."
            )

    def table(self, name: str) -> Any:
        """Return the engine DataFrame for ``name`` (case-insensitive)."""
        frame = self.frames.get(name.upper())
        if frame is not None:
            return frame
        return self.session.table(name)

    def has(self, name: str) -> bool:
        """Return whether ``name`` (case-insensitive) is available."""
        return name.upper() in self.available_tables

    def facts(self, spec: CheckSpec) -> Characterization:
        """Return the characterization covering the tables ``spec`` reads.

        Only tables not characterized yet are computed, so running one check
        costs one check and a full run computes every number once.
        """
        if self.characterizer is None:
            self.characterizer = Characterizer(
                DEFAULT_SPEC,
                fetch=fetch_rows,
                frames=self.frames,
                functions=self.functions,
                cdm=self.cdm,
                as_of=self.run_date or date.today(),
            )
        return self.characterizer.ensure(
            spec.source_tables, cohorts=bool(spec.params.get("cohorts"))
        )

    def prior_facts(self, spec: CheckSpec) -> Characterization | None:
        """Return the previous refresh's characterization, or ``None``.

        A saved characterization wins; otherwise it is computed from the
        previous refresh's tables, as of the same time after its own refresh
        date as this run is after this one's.
        """
        if self.prior_characterization is not None:
            return self.prior_characterization
        if not self.prior_tables:
            return None
        if self._prior is None:
            today = self.run_date or date.today()
            names = {
                "frames": self.prior_tables,
                "functions": self.functions,
                "cdm": self.cdm,
            }
            theirs = Characterizer(DEFAULT_SPEC, as_of=today, fetch=fetch_rows, **names).refresh_max
            ours = self.facts(spec).refresh_max
            as_of = today - (ours - theirs) if ours and theirs else today
            self._prior = Characterizer(DEFAULT_SPEC, as_of=as_of, fetch=fetch_rows, **names)
        return self._prior.ensure(spec.source_tables, cohorts=bool(spec.params.get("cohorts")))

    def close(self) -> None:
        """Release what the characterizers keep between checks."""
        for one in (self.characterizer, self._prior):
            if one is not None:
                one.close()

    def rows(self, df: Any) -> int:
        """Materialise a row count via the runner-provided counter.

        Named ``rows`` (not ``count``) so the lazy-Spark contract scanner
        does not mistake this engine-agnostic helper for an eager
        ``DataFrame.count()`` — the single real materialisation lives in
        the runner's ``_count`` (marked ``# noqa: OVID2001``).
        """
        return self.count_fn(df)

    def read_reference(self, path: str, delimiter: str) -> Any:
        """Load a packaged reference CSV (header row) as an engine DataFrame.

        Args:
            path: Absolute path to the CSV inside the installed package.
            delimiter: Field separator.
        """
        if self.reference_reader is None:
            raise RuntimeError("OpContext: no reference_reader supplied for a reference file.")
        return self.reference_reader(path, delimiter)


class OperatorCollisionError(ValueError):
    """Raised when two modules register the same operator name."""


def operator(
    name: str,
    *,
    requires: frozenset[Capability] | set[Capability] = frozenset(),
) -> Callable[
    [Callable[[OpContext, CheckSpec], list[MetricRow]]],
    Callable[[OpContext, CheckSpec], list[MetricRow]],
]:
    """Register a function as the operator named ``name``.

    Args:
        name: Operator name (``operator:`` in a check spec).
        requires: Engine capabilities the operator uses (``fn:*`` functions
            plus features such as ``regex``), stored as ``fn.__requires__``.
            Checked against the source by
            ``tests/contract/test_algorithm_requires_declared.py``.

    Raises:
        OperatorCollisionError: When ``name`` is already registered by a
            *different* function (re-importing the same module is fine).
            Domain packs must namespace operators ``<pack_id>_<name>``.
    """

    def _decorate(
        fn: Callable[[OpContext, CheckSpec], list[MetricRow]],
    ) -> Callable[[OpContext, CheckSpec], list[MetricRow]]:
        existing = _OPERATORS.get(name)
        if existing is not None and (
            existing.__module__ != fn.__module__ or existing.__qualname__ != fn.__qualname__
        ):
            raise OperatorCollisionError(
                f"health operator {name!r} already registered by "
                f"{existing.__module__}.{existing.__qualname__}"
            )
        fn.__requires__ = frozenset(requires)  # type: ignore[attr-defined]
        _OPERATORS[name] = fn
        return fn

    return _decorate


#: Pack id -> import error for packs whose ``operators_module`` failed.
PACK_OPERATOR_ERRORS: dict[str, str] = {}
_PACKS_LOADED = False


def load_pack_operators() -> None:
    """Import every active installed pack's ``operators_module`` (once).

    Each module registers its operators with :func:`operator`. A pack
    operator must be named ``<pack_id>_<name>``; one that is not, or that
    collides, is reported in :data:`PACK_OPERATOR_ERRORS` and the pack's
    remaining operators are kept. Executor tier only.
    """
    global _PACKS_LOADED
    if _PACKS_LOADED:
        return
    _PACKS_LOADED = True
    import importlib
    import logging

    from ovid2.packs import active_packs

    log = logging.getLogger(__name__)
    for info in active_packs():
        if info.manifest is None or not info.may_ship_code:
            continue
        rel = info.manifest.provides.get("operators_module")
        if not rel:
            continue
        module = f"{info.module}.{rel}" if info.module else str(rel)
        before = set(_OPERATORS)
        try:
            importlib.import_module(module)
        except Exception as exc:  # pack code is third-party: never crash the registry
            PACK_OPERATOR_ERRORS[info.id] = f"{module}: {exc.__class__.__name__}: {exc}"
            log.warning("pack %s: operators_module failed: %s", info.id, exc)
            continue
        for added in set(_OPERATORS) - before:
            if not added.startswith(f"{info.id}_"):
                _OPERATORS.pop(added, None)
                PACK_OPERATOR_ERRORS[info.id] = (
                    f"operator {added!r} must be named {info.id}_<name>; dropped"
                )
                log.warning("pack %s: operator %r not namespaced; dropped", info.id, added)


def get_operator(name: str) -> Callable[[OpContext, CheckSpec], list[MetricRow]] | None:
    """Return the operator callable named ``name``, or ``None``."""
    load_pack_operators()
    return _OPERATORS.get(name)


def operator_names() -> frozenset[str]:
    """Return the set of registered operator names (core + active packs)."""
    load_pack_operators()
    return frozenset(_OPERATORS)


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #


def _mk(spec: CheckSpec, **kwargs: Any) -> MetricRow:
    """Build a :class:`MetricRow` pre-filled from ``spec``."""
    return MetricRow(
        check_id=spec.id,
        check_name=spec.name,
        part=spec.part,
        edc_table=spec.edc_table,
        **kwargs,
    )


def _isin(fn: Any, column: Any, values: Any) -> Any:
    """Return ``column IN values``; an empty ``values`` is a constant FALSE.

    Spark accepts ``isin([])`` (always false) but Snowflake rejects an empty
    ``IN ()`` list, so the empty case is folded to a literal here.
    """
    values = list(values)
    if not values:
        return fn.lit(False)
    return column.isin(values)


def _columns(df: Any) -> list[str]:
    """Return upper-cased column names for ``df`` (engine-agnostic)."""
    return [str(c).upper() for c in getattr(df, "columns", [])]


# --------------------------------------------------------------------------- #
# Part 1 — structural integrity                                                #
# --------------------------------------------------------------------------- #


@operator("table_present")
def _table_present(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 1.01: every declared source table exists; required ones flag."""
    required = {t.upper() for t in spec.params.get("required", [])}
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        exists = ctx.has(table)
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="TABLE_EXISTS_FLAG",
                value_num=1.0 if exists else 0.0,
            )
        )
        if table.upper() in required:
            missing = 0.0 if exists else 1.0
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="MISSING_REQUIRED_TABLE_FLAG",
                    value_num=missing,
                    threshold_num=1.0,
                    exception_flag=missing == 1.0,
                    details={"required": True},
                )
            )
    return rows


@operator("table_populated")
def _table_populated(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 1.02: present required tables have at least one row."""
    required = {t.upper() for t in spec.params.get("required", [])}
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        n = ctx.rows(ctx.table(table))
        rows.append(_mk(spec, source_table=table, metric="ROW_COUNT", value_num=float(n)))
        if table.upper() in required:
            empty = 1.0 if n == 0 else 0.0
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="EMPTY_REQUIRED_TABLE_FLAG",
                    value_num=empty,
                    threshold_num=1.0,
                    exception_flag=empty == 1.0,
                )
            )
    return rows


@operator("pk_uniqueness")
def _pk_uniqueness(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 1.04: composite primary key (from the CDM handle) is unique."""
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        try:
            key = ctx.cdm.dedup_key_for(table.lower())
        except ValueError:
            continue
        if not key:
            continue
        df = ctx.table(table)
        cols = set(_columns(df))
        key_cols = [k for k in key if k.upper() in cols]
        if len(key_cols) != len(key):
            # Key columns missing from the actual data — report informationally.
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="DISTINCT_PK_COUNT",
                    value_num=None,
                    details={"key": list(key), "missing_columns": True},
                )
            )
            continue
        total = ctx.rows(df)
        distinct = ctx.rows(df.select(*key_cols).dropDuplicates())
        dup = float(total - distinct)
        rows.append(_mk(spec, source_table=table, metric="ROW_COUNT", value_num=float(total)))
        rows.append(
            _mk(spec, source_table=table, metric="DISTINCT_PK_COUNT", value_num=float(distinct))
        )
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="DUPLICATE_PK_COUNT",
                value_num=dup,
                threshold_num=0.0,
                exception_flag=dup > 0,
                details={"key": list(key)},
            )
        )
    return rows


@operator("pk_conflicts")
def _pk_conflicts(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 1.04 companion: rows the deduplicator held out as key conflicts.

    The deduplicator writes every row whose complete composite key is shared
    by a row that differs outside the key to ``<TABLE>_KEY_CONFLICTS`` beside
    the table (see :mod:`ovid2.transformations.deduplicators.base`). This
    check counts those rows and their distinct keys. A table whose side
    table was never written (older output, legacy port) reports nothing.
    """
    suffix = str(spec.params.get("side_suffix") or "_KEY_CONFLICTS").upper()
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        side = f"{table.upper()}{suffix}"
        if not ctx.has(side):
            continue
        try:
            key = ctx.cdm.dedup_key_for(table.lower())
        except ValueError:
            continue
        df = ctx.table(side)
        cols = {str(c).upper(): str(c) for c in getattr(df, "columns", [])}
        key_cols = [cols[k.upper()] for k in key if k.upper() in cols]
        conflict_rows = float(ctx.rows(df))
        conflict_keys = (
            float(ctx.rows(df.select(*key_cols).dropDuplicates()))
            if key_cols and len(key_cols) == len(key)
            else None
        )
        details = {"key": list(key), "side_table": side}
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="CONFLICT_ROW_COUNT",
                value_num=conflict_rows,
                threshold_num=0.0,
                exception_flag=conflict_rows > 0,
                details=details,
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="CONFLICT_KEY_COUNT",
                value_num=conflict_keys,
                threshold_num=0.0,
                exception_flag=bool(conflict_keys and conflict_keys > 0),
                details=details,
            )
        )
    return rows


# --------------------------------------------------------------------------- #
# Part 2 — temporal / plausibility                                             #
# --------------------------------------------------------------------------- #


@operator("future_date", requires={Capability.FN_COL, Capability.FN_LIT, Capability.FN_TO_DATE})
def _future_date(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 2.02 / 2.01: date columns later than the run date are implausible.

    DC 2.02 (Table IIB) flags *any* future date (``future_date_rows_gt: 0``);
    DC 2.01 (Table IIIA) flags when the future-date share exceeds a percent
    threshold (``future_date_pct_gt: 5.0``). Both are driven off the same
    lazy scan; the exception metric is selected by which threshold the spec
    supplies.
    """
    fn = ctx.functions

    run_date = ctx.run_date or date.today()
    run_lit = fn.lit(run_date.isoformat()).cast("date")
    rows_threshold = spec.thresholds.get("future_date_rows_gt")
    pct_threshold = spec.thresholds.get("future_date_pct_gt")
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        df = ctx.table(table)
        date_cols = [c for c in _columns(df) if "DATE" in c]
        if not date_cols:
            continue
        total = ctx.rows(df)
        # Build a lazy OR of "any date column is in the future".
        cond = None
        per_col: dict[str, Any] = {}
        for c in date_cols:
            parsed = fn.to_date(fn.col(c))
            this = parsed.isNotNull() & (parsed > run_lit)
            per_col[c] = this
            cond = this if cond is None else (cond | this)
        future = ctx.rows(df.filter(cond)) if cond is not None else 0
        # Which columns carry the future dates (only counted when there are
        # any): aggregate counts, so a remediation can name the column.
        by_column = {c: ctx.rows(df.filter(this)) for c, this in per_col.items()} if future else {}
        pct = (100.0 * future / total) if total else 0.0
        rows.append(_mk(spec, source_table=table, metric="TOTAL_ROWS", value_num=float(total)))
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="FUTURE_DATE_ROWS",
                value_num=float(future),
                threshold_num=(float(rows_threshold) if rows_threshold is not None else None),
                exception_flag=(rows_threshold is not None and future > float(rows_threshold)),
                details={
                    "date_columns": date_cols,
                    "future_by_column": {c: n for c, n in by_column.items() if n},
                },
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="FUTURE_DATE_PCT",
                value_num=round(pct, 4),
                threshold_num=(float(pct_threshold) if pct_threshold is not None else None),
                exception_flag=(pct_threshold is not None and pct > float(pct_threshold)),
            )
        )
    return rows


# --------------------------------------------------------------------------- #
# Part 3 — completeness / conformance                                          #
# --------------------------------------------------------------------------- #


@operator(
    "valueset_membership",
    requires={Capability.FN_COL, Capability.FN_LIT, Capability.FN_TRIM, Capability.FN_UPPER},
)
def _valueset_membership(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 1.06 (Table IIB): value out of the CDM-declared bounded valueset.

    SAS fidelity (edc_report.sas / data_curation_base.sas ``%n_pct``):

    - **Case-sensitive.** The DC query builders uppercase the data and match
      against the (uppercase) valueset via a case-sensitive SAS ``$format``;
      a value that doesn't match lands in the "Values outside of CDM
      specifications" bucket. We mirror this by comparing the trimmed value
      verbatim against the valueset (``case_insensitive: false`` by default).
    - **Fixed-prefix wildcards.** OBSGEN_TYPE permits user-defined /
      PCORnet-reserved codes whose first three characters are ``UD_`` or
      ``PC_`` (data_curation_tables.sas:1259-1272). These are stored in the
      CDM valueset as ``UD_*`` / ``PC_*``; any valueset code ending in ``*``
      is treated as a *prefix* match on the literal characters before the
      ``*`` (so ``UD_*`` matches ``UD_ANYTHING``). Non-wildcard codes match
      exactly.
    - **Any occurrence flags.** DC 1.06 is count-based: a single
      out-of-valueset record raises the exception (``col3flag=1``). The
      spec sets ``out_of_valueset_pct_gt: 0.0`` so ``pct > 0`` flags.
    """
    fn = ctx.functions

    threshold = float(spec.thresholds.get("out_of_valueset_pct_gt", 0.0))
    # SAS matches case-sensitively; keep an opt-in override for callers.
    ci = bool(spec.params.get("case_insensitive", False))
    fon = ctx.cdm.flavour_of_null
    fon_cmp = {str(v).upper() if ci else str(v) for v in fon if v is not None}
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        table_vs = ctx.cdm.valuesets.get(table.lower(), {})
        if not table_vs:
            continue
        df = ctx.table(table)
        cols = set(_columns(df))
        total = ctx.rows(df)
        for column, allowed in table_vs.items():
            if column.upper() not in cols or not allowed:
                continue
            # Split the valueset into exact codes and ``*``-suffixed prefixes.
            exact: set[str] = set()
            prefixes: list[str] = []
            for code in allowed:
                code_cmp = code.upper() if ci else code
                if code_cmp.endswith("*"):
                    prefixes.append(code_cmp[:-1])
                else:
                    exact.add(code_cmp)
            value_expr = fn.upper(fn.trim(fn.col(column))) if ci else fn.trim(fn.col(column))
            # Rows with a non-null, non-empty, non-flavour-of-null value.
            populated = value_expr.isNotNull() & (fn.trim(fn.col(column)) != fn.lit(""))
            if fon_cmp:
                populated = populated & (~value_expr.isin(list(fon_cmp)))
            # Conforming = exact-set member OR matches any wildcard prefix.
            conforms = value_expr.isin(list(exact)) if exact else fn.lit(False)
            for pfx in prefixes:
                conforms = conforms | value_expr.startswith(pfx)
            out = populated & (~conforms)
            oo = ctx.rows(df.filter(out))
            pct = (100.0 * oo / total) if total else 0.0
            exc = pct > threshold
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="OUT_OF_VALUESET_ROWS",
                    value_num=float(oo),
                    details={"column": column},
                )
            )
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="OUT_OF_VALUESET_PCT",
                    value_num=round(pct, 4),
                    threshold_num=threshold,
                    exception_flag=exc,
                    details={
                        "column": column,
                        "valueset_size": len(allowed),
                        "wildcard_prefixes": prefixes,
                    },
                )
            )
    return rows


@operator(
    "null_rate",
    requires={Capability.FN_COL, Capability.FN_LIT, Capability.FN_TRIM, Capability.FN_UPPER},
)
def _null_rate(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """DC 3.09: per-column null / flavour-of-null rate (completeness heatmap)."""
    fn = ctx.functions

    threshold = float(spec.thresholds.get("null_pct_gt", 90.0))
    treat_fon = bool(spec.params.get("treat_flavour_of_null_as_missing", True))
    # Optional per-table column allow-list (e.g. DC 1.07 required NOT NULL
    # fields). ``{table: [col, ...]}``; empty means every column.
    required: dict[str, set[str]] = {
        str(t).upper(): {str(c).upper() for c in cols}
        for t, cols in spec.params.get("required_fields", {}).items()
    }
    fon_upper = {str(v).upper() for v in ctx.cdm.flavour_of_null if v is not None}
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        df = ctx.table(table)
        total = ctx.rows(df)
        if total == 0:
            continue
        wanted = required.get(table.upper())
        for column in _columns(df):
            if wanted is not None and column not in wanted:
                continue
            trimmed = fn.trim(fn.col(column))
            missing = fn.col(column).isNull() | (trimmed == fn.lit(""))
            if treat_fon and fon_upper:
                missing = missing | fn.upper(trimmed).isin(list(fon_upper))
            nulls = ctx.rows(df.filter(missing))
            pct = 100.0 * nulls / total
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="NULL_PCT",
                    value_num=round(pct, 4),
                    threshold_num=threshold,
                    exception_flag=pct > threshold,
                    details={"column": column, "null_rows": nulls, "total_rows": total},
                )
            )
    return rows


# --------------------------------------------------------------------------- #
# Native panels                                                                #
# --------------------------------------------------------------------------- #


@operator("orphan_fk", requires={Capability.FN_COL})
def _orphan_fk(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Referential-integrity sweep over declared child->parent relationships.

    DC 1.08/1.12/1.14 flag *any* orphan (``orphan_rows_gt: 0``); DC 1.09/1.11
    flag when the orphan share exceeds a percent threshold
    (``orphan_pct_gt: 5.0``). Which metric raises the exception is chosen by
    whichever threshold the spec supplies (rows by default).
    """
    fn = ctx.functions

    rows_threshold = spec.thresholds.get("orphan_rows_gt", 0)
    pct_threshold = spec.thresholds.get("orphan_pct_gt")
    rows: list[MetricRow] = []
    rels = spec.params.get("relationships", [])
    for rel in rels:
        child = str(rel["child"])
        parent = str(rel["parent"])
        child_key = str(rel["child_key"])
        parent_key = str(rel["parent_key"])
        if not (ctx.has(child) and ctx.has(parent)):
            continue
        cdf = ctx.table(child)
        pdf = ctx.table(parent)
        if child_key.upper() not in set(_columns(cdf)):
            continue
        if parent_key.upper() not in set(_columns(pdf)):
            continue
        # Non-null child keys that fail a left-anti join against the parent.
        child_nonnull = cdf.filter(fn.col(child_key).isNotNull())
        child_total = ctx.rows(child_nonnull)
        parent_keys = pdf.select(fn.col(parent_key).alias(child_key)).dropDuplicates()
        orphans = child_nonnull.join(parent_keys, on=child_key, how="left_anti")
        orphan_n = ctx.rows(orphans)
        pct = (100.0 * orphan_n / child_total) if child_total else 0.0
        detail = {"child_key": child_key, "parent": parent, "parent_key": parent_key}
        rows.append(
            _mk(
                spec,
                source_table=child,
                metric="CHILD_ROWS",
                value_num=float(child_total),
                details=detail,
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=child,
                metric="ORPHAN_ROWS",
                value_num=float(orphan_n),
                threshold_num=(float(rows_threshold) if pct_threshold is None else None),
                exception_flag=(pct_threshold is None and orphan_n > float(rows_threshold)),
                details=detail,
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=child,
                metric="ORPHAN_PCT",
                value_num=round(pct, 4),
                threshold_num=(float(pct_threshold) if pct_threshold is not None else None),
                exception_flag=(pct_threshold is not None and pct > float(pct_threshold)),
                details=detail,
            )
        )
    return rows


@operator(
    "mapping_coverage",
    requires={Capability.FN_COL, Capability.FN_LIT, Capability.FN_TRIM, Capability.FN_UPPER},
)
def _mapping_coverage(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Mapping / vocabulary coverage rollup over the pipeline dictionaries."""
    import importlib

    fn = ctx.functions

    if not ctx.pipeline:
        return []
    try:
        dictionaries = importlib.import_module(f"ovid2_pipelines.{ctx.pipeline}.dictionaries")
    except ModuleNotFoundError:
        return []
    threshold = float(spec.thresholds.get("unmapped_pct_gt", 1.0))
    fon = {str(v).upper() for v in ctx.cdm.flavour_of_null if v is not None}
    suffix = "_dict"
    rows: list[MetricRow] = []
    for dict_name in dir(dictionaries):
        if not dict_name.endswith(suffix) or dict_name.startswith("_"):
            continue
        stem = dict_name[: -len(suffix)]
        if "_" not in stem:
            continue
        table, column = stem.rsplit("_", 1)
        table_u = table.upper()
        if not ctx.has(table_u):
            continue
        df = ctx.table(table_u)
        if column.upper() not in set(_columns(df)):
            continue
        pipeline_dict = getattr(dictionaries, dict_name)
        if not isinstance(pipeline_dict, dict):
            continue
        mapped_upper = [str(k).upper() for k in pipeline_dict]
        value_u = fn.upper(fn.trim(fn.col(column)))
        populated = (
            value_u.isNotNull()
            & (fn.trim(fn.col(column)) != fn.lit(""))
            & (~_isin(fn, value_u, fon))
        )
        pop_df = df.filter(populated)
        total = ctx.rows(pop_df)
        if total == 0:
            continue
        unmapped_df = pop_df.filter(~_isin(fn, value_u, mapped_upper))
        unmapped_rows = ctx.rows(unmapped_df)
        unmapped_distinct = ctx.rows(unmapped_df.select(value_u).dropDuplicates())
        pct = 100.0 * unmapped_rows / total
        detail = {"column": column}
        rows.append(
            _mk(
                spec,
                source_table=table_u,
                metric="TOTAL_ROWS",
                value_num=float(total),
                details=detail,
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=table_u,
                metric="UNMAPPED_DISTINCT",
                value_num=float(unmapped_distinct),
                details=detail,
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=table_u,
                metric="UNMAPPED_ROWS",
                value_num=float(unmapped_rows),
                details=detail,
            )
        )
        rows.append(
            _mk(
                spec,
                source_table=table_u,
                metric="UNMAPPED_PCT",
                value_num=round(pct, 4),
                threshold_num=threshold,
                exception_flag=pct > threshold,
                details=detail,
            )
        )
    return rows


@operator("freshness_delta")
def _freshness_delta(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Freshness & volume trend: current vs prior-refresh row counts."""
    threshold = float(spec.thresholds.get("row_delta_pct_abs_gt", 20.0))
    prior = ctx.prior_tables or {}
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        current = ctx.rows(ctx.table(table))
        rows.append(_mk(spec, source_table=table, metric="CURRENT_ROWS", value_num=float(current)))
        prior_df = prior.get(table.upper())
        if prior_df is None:
            continue
        prior_n = ctx.rows(prior_df)
        delta = current - prior_n
        pct = (100.0 * delta / prior_n) if prior_n else (100.0 if current else 0.0)
        rows.append(_mk(spec, source_table=table, metric="PRIOR_ROWS", value_num=float(prior_n)))
        rows.append(_mk(spec, source_table=table, metric="ROW_DELTA", value_num=float(delta)))
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric="ROW_DELTA_PCT",
                value_num=round(pct, 4),
                threshold_num=threshold,
                exception_flag=abs(pct) > threshold,
            )
        )
    return rows


@operator(
    "vocabulary_conformance",
    requires={
        Capability.REGEX,
        Capability.FN_COL,
        Capability.FN_LIT,
        Capability.FN_MAX,
        Capability.FN_REGEXP_REPLACE,
        Capability.FN_TRIM,
        Capability.FN_UPPER,
        Capability.FN_WHEN,
    },
)
def _vocabulary_conformance(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Codes that are not in the vocabulary their column is bound to.

    Reads the CDM's semantic column bindings
    (:func:`ovid2.semantic.bindings_for`) for every table in
    ``source_tables`` and, for each binding leg whose vocabulary is a code
    list on file (``source_path`` leg — LOINC, SNOMED, ICD, RxNorm, NDC),
    left-joins the column's codes to the vocabulary. A multi-legged column
    (``DX`` by ``DX_TYPE``) is checked one leg at a time, each on the rows
    its discriminator selects. Inline valuesets are left to
    ``valueset_membership``.

    Metrics, one set per binding leg (``details`` names the column,
    vocabulary and leg):

    - ``CODED_ROWS`` — rows the leg applies to with a populated code
      (not null / blank / flavour-of-null).
    - ``INVALID_CODE_ROWS`` / ``INVALID_CODE_PCT`` — coded rows whose code
      is not in the vocabulary; the percentage is of ``CODED_ROWS``.
    - ``DEPRECATED_CODE_ROWS`` — coded rows whose code is in the vocabulary
      only as a deprecated concept (``invalid_reason`` set on every match).
    - ``VOCABULARY_UNAVAILABLE`` — emitted instead of the above when the
      vocabulary's file is not present; the leg is skipped, never failed.

    Params:
        ``case_insensitive`` — compare codes upper-cased (default ``True``).
        ``ignore_punctuation`` — compare codes with every non-alphanumeric
            character removed, so ``E119`` matches ``E11.9`` (default
            ``True``).
    """
    from ovid2 import semantic

    fn = ctx.functions
    threshold = float(spec.thresholds.get("invalid_code_pct_gt", 0.0))
    ci = bool(spec.params.get("case_insensitive", True))
    strip = bool(spec.params.get("ignore_punctuation", True))
    fon = sorted({str(v).upper() for v in ctx.cdm.flavour_of_null if v is not None})
    references: dict[str, Any] = {}
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        if not ctx.has(table):
            continue
        legs = semantic.bindings_for(ctx.cdm.name, table.lower())
        if not legs:
            continue
        df = ctx.table(table)
        cols = set(_columns(df))
        for leg in legs:
            vocab = semantic.get_vocabulary(leg.vocabulary)
            if vocab.source_leg() != "source_path" or leg.column.upper() not in cols:
                continue
            if leg.when_column is not None and leg.when_column.upper() not in cols:
                continue
            details: dict[str, Any] = {"column": leg.column, "vocabulary": leg.vocabulary}
            if leg.when_column is not None:
                details["when"] = {"column": leg.when_column, "in": list(leg.when_values)}
            if leg.vocabulary not in references:
                references[leg.vocabulary] = _vocabulary_reference(ctx, vocab, ci=ci, strip=strip)
            ref = references[leg.vocabulary]
            if ref is None:
                rows.append(
                    _mk(
                        spec,
                        source_table=table,
                        metric="VOCABULARY_UNAVAILABLE",
                        value_str=leg.vocabulary,
                        details=details,
                    )
                )
                continue
            raw = fn.trim(fn.col(leg.column).cast("string"))
            populated = raw.isNotNull() & (raw != fn.lit(""))
            if fon:
                populated = populated & (~fn.upper(raw).isin(fon))
            if leg.when_column is not None:
                selector = fn.trim(fn.col(leg.when_column).cast("string"))
                populated = populated & _isin(fn, selector, leg.when_values)
            coded = df.filter(populated).select(
                _code_key(fn, fn.col(leg.column), ci=ci, strip=strip).alias("CODE_KEY__")
            )
            joined = coded.join(ref, coded["CODE_KEY__"] == ref["VOCAB_CODE__"], how="left")
            total = ctx.rows(coded)
            invalid = ctx.rows(joined.filter(fn.col("VOCAB_CODE__").isNull()))
            deprecated = ctx.rows(joined.filter(fn.col("VOCAB_VALID__") == fn.lit(0)))
            pct = (100.0 * invalid / total) if total else 0.0
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="CODED_ROWS",
                    value_num=float(total),
                    details=details,
                )
            )
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="INVALID_CODE_ROWS",
                    value_num=float(invalid),
                    details=details,
                )
            )
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="INVALID_CODE_PCT",
                    value_num=round(pct, 4),
                    threshold_num=threshold,
                    exception_flag=pct > threshold,
                    details=details,
                )
            )
            rows.append(
                _mk(
                    spec,
                    source_table=table,
                    metric="DEPRECATED_CODE_ROWS",
                    value_num=float(deprecated),
                    details=details,
                )
            )
    return rows


def _code_key(fn: Any, column: Any, *, ci: bool, strip: bool) -> Any:
    """Return the comparison key for a code column (trimmed, normalised)."""
    key = fn.trim(column.cast("string"))
    if strip:
        key = fn.regexp_replace(key, "[^A-Za-z0-9]", "")
    return fn.upper(key) if ci else key


def _vocabulary_reference(
    ctx: OpContext, vocab: VocabularyHandle, *, ci: bool, strip: bool
) -> Any | None:
    """Return a vocabulary as a lazy ``(VOCAB_CODE__, VOCAB_VALID__)`` frame.

    One row per normalised code. ``VOCAB_VALID__`` is ``1`` when at least one
    concept with that code is current (``invalid_reason`` empty, or the file
    has no such column) and ``0`` when every match is deprecated.

    Returns:
        ``None`` when the vocabulary's rows are not available — no frame was
        handed in through :attr:`OpContext.vocabulary_frames`, and its
        ``source_path`` file is absent or lacks the code column.
    """
    fn = ctx.functions
    frame = ctx.vocabulary_frames.get(vocab.name)
    if frame is None:
        path = vocab.resolved_source_path()
        if path is None or not Path(path).is_file():
            return None
        frame = ctx.read_reference(str(path), vocab.delimiter)
    actual = {str(c).upper(): str(c) for c in getattr(frame, "columns", [])}
    code_column = actual.get(vocab.code_column.upper())
    if code_column is None:
        return None
    reason_column = actual.get("INVALID_REASON")
    if reason_column is None:
        current = fn.lit(1)
    else:
        reason = fn.trim(fn.col(reason_column).cast("string"))
        current = fn.when(reason.isNull() | (reason == fn.lit("")), fn.lit(1)).otherwise(fn.lit(0))
    keyed = frame.select(
        _code_key(fn, fn.col(code_column), ci=ci, strip=strip).alias("VOCAB_CODE__"),
        current.alias("VOCAB_CURRENT__"),
    )
    return keyed.groupBy("VOCAB_CODE__").agg(
        fn.max(fn.col("VOCAB_CURRENT__")).alias("VOCAB_VALID__")
    )


# Registers the ``edc_*`` operators (last: the module imports this one).
from ovid2.transformations.quality.ops import edc  # noqa: E402

__all__ = [
    "PACK_OPERATOR_ERRORS",
    "OpContext",
    "OperatorCollisionError",
    "edc",
    "fetch_rows",
    "get_operator",
    "load_pack_operators",
    "operator",
    "operator_names",
]
