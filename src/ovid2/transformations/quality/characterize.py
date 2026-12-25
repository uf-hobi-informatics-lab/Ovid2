"""Compute the characterization of a CDM: every number behind the EDC checks.

The spec (``resources/health/characterization/<id>.yaml``) says what each
table contributes; this module turns one table block into a handful of
aggregations and the results into
:class:`~ovid2.transformations.quality.characterization.CharacterizationRow`
objects. It names no CDM table or column itself.

How a table is read
-------------------

Record-level tables are scanned a few times and never cached; everything
that needs a distinct patient or encounter count is derived from one small
persisted frame per table:

1. **Totals** — one aggregation grouped by month (and by the ``by`` column)
   holding every additive count: missing values, values outside the
   specification, future dates, completeness conditions. Python rolls the
   groups up into each dataset, and the month groups give the percentiles.
2. **Keys** — records grouped by patient and encounter, persisted. Distinct
   and orphan patients and encounters, illogical dates, replicated-field
   mismatches, records by encounter type and the patient cohorts all come
   from it.
3. **Codes** — records grouped by code. Length rules, code class, panels and
   term-type tiers are then judged in Python over the distinct codes.
4. Small extras: distinct primary keys, providers, measurements, tokens.

Only aggregates reach the driver, through the ``fetch`` function the caller
hands in (:func:`ovid2.transformations.quality.ops.fetch_rows`).
"""

from __future__ import annotations

import calendar
import csv
import logging
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from ovid2.config.capabilities import Capability
from ovid2.transformations.quality.characterization import (
    DEFAULT_SPEC,
    MISSING,
    OUTSIDE,
    POPULATED,
    SCHEMA,
    Characterization,
    CharacterizationRow,
    load_spec,
    resource_path,
)
from ovid2.transformations.quality.code_rules import CODE_RULES, is_bad_code

if TYPE_CHECKING:
    from ovid2.cdm.handle import CdmHandle

__all__ = ["REQUIRES", "Characterizer", "add_months", "read_characterization"]

logger = logging.getLogger(__name__)

#: Engine capabilities the characterization uses.
REQUIRES: frozenset[Capability] = frozenset(
    {
        Capability.FN_COALESCE,
        Capability.FN_COL,
        Capability.FN_COUNTDISTINCT,
        Capability.FN_DATE_ADD,
        Capability.FN_DATE_FORMAT,
        Capability.FN_DAYOFMONTH,
        Capability.FN_EXPR,
        Capability.FN_LEAST,
        Capability.FN_LENGTH,
        Capability.FN_LIT,
        Capability.FN_MAX,
        Capability.FN_MIN,
        Capability.FN_MONTH,
        Capability.FN_ROUND,
        Capability.FN_SUM,
        Capability.FN_TO_DATE,
        Capability.FN_TO_DOUBLE,
        Capability.FN_TRIM,
        Capability.FN_WHEN,
        Capability.FN_YEAR,
        Capability.REGEX,
    }
)

#: ``(aggregated frame, columns) -> rows as plain dictionaries``.
Fetch = Callable[[Any, list[str]], list[dict[str, Any]]]

_QUOTED = re.compile(r"'[^']*'")
_NAME = re.compile(r"[A-Z][A-Z0-9_]+")
_BAND = re.compile(r"^(?P<op><=|>=|<|>)?(?P<low>\d+)(?:-(?P<high>\d+))?(?:\s.*)?$")
_TEXT_TYPES = ("string", "varchar", "char", "text", "str")
_NUMBER_TYPES = ("int", "long", "double", "float", "decimal", "number", "numeric", "real", "short")


def read_characterization(frame: Any, functions: Any, fetch: Fetch) -> Characterization:
    """Rebuild a characterization from a saved ``dcq_characterization`` table.

    Args:
        frame: The table as an engine frame (text columns are fine).
        functions: The engine's column functions.
        fetch: Brings a small frame to the driver (see :data:`Fetch`).
    """
    columns = {str(c).upper(): str(c) for c in frame.columns}
    names = [name for name, _type in SCHEMA[1:]]
    missing = [name for name in names if name not in columns]
    if missing:
        raise ValueError(f"not a characterization table; missing {', '.join(missing)}")
    rows = fetch(
        frame.select(*[functions.col(columns[n]).cast("string").alias(n) for n in names]), names
    )
    result = Characterization(spec_id=DEFAULT_SPEC, complete=True)
    result.extend(CharacterizationRow.from_mapping(row) for row in rows)
    result.as_of = _as_date(
        result.text("XTBL_L3_METADATA", "VALUE", variable="RESPONSE_DATE") or None
    )
    return result


def add_months(day: date, months: int) -> date:
    """Return ``day`` moved by ``months`` (clamped to the month's length)."""
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value is not None else None
    except ValueError:
        return None


def _names_in(sql: str) -> set[str]:
    """Return the upper-case identifiers of a SQL condition (string literals dropped)."""
    return set(_NAME.findall(_QUOTED.sub("''", sql)))


def _band_of(label: str) -> Callable[[float], bool]:
    match = _BAND.match(label)
    if match is None:
        raise ValueError(f"unreadable band label {label!r}")
    low, high, op = float(match["low"]), match["high"], match["op"]
    if op == "<":
        return lambda v: v < low
    if op == ">":
        return lambda v: v > low
    if op == ">=":
        return lambda v: v >= low
    if op == "<=":
        return lambda v: v <= low
    top = float(high) if high is not None else low
    return lambda v: low <= v <= top


def _percentile(histogram: list[tuple[Any, float]], fraction: float) -> Any:
    """Return the value at ``fraction`` of a sorted ``(value, count)`` histogram."""
    total = sum(n for _v, n in histogram)
    if total <= 0:
        return None
    running = 0.0
    for value, n in histogram:
        running += n
        if running >= fraction * total:
            return value
    return histogram[-1][0]


@lru_cache(maxsize=4)
def _reference(path: str, delimiter: str) -> dict[str, tuple[str, ...]] | None:
    """Return ``{first column: other columns}`` of a packaged file (``None`` if absent)."""
    file = resource_path(path)
    if not file.is_file():
        return None
    with file.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        next(reader, None)
        return {row[0].strip(): tuple(c.strip() for c in row[1:]) for row in reader if row}


class Characterizer:
    """Compute characterization rows, one CDM table at a time."""

    def __init__(
        self,
        spec: str | dict[str, Any],
        *,
        frames: dict[str, Any],
        functions: Any,
        cdm: CdmHandle,
        as_of: date,
        fetch: Fetch,
        gate: Callable[[], None] | None = None,
        on_table: Callable[[str], None] | None = None,
        references: dict[str, dict[str, tuple[str, ...]] | None] | None = None,
    ) -> None:
        """Create a characterizer.

        Args:
            spec: Packaged spec id, or an already parsed spec.
            frames: Upper-case table name -> engine frame.
            functions: The engine's column functions.
            cdm: CDM handle (bounded value sets and field types).
            as_of: Query date.
            fetch: Brings one aggregated frame to the driver (see :data:`Fetch`).
            gate: Called before each table (operator pause).
            on_table: Called with the table name when its work starts.
            references: Replaces the packaged code references (tests).
        """
        self.spec = load_spec(spec) if isinstance(spec, str) else spec
        self.frames = {name.upper(): frame for name, frame in frames.items()}
        self.fn = functions
        self.cdm = cdm
        self.as_of = as_of
        self._fetch = fetch
        self.result = Characterization(as_of=as_of, spec_id=str(self.spec["id"]))
        self._gate = gate or (lambda: None)
        self.on_table = on_table or (lambda _table: None)
        self._references = references
        self._flavours = [str(v) for v in self.spec["flavours"]]
        self._harvest_done = False
        self._refresh_max: date | None = None
        self._patients: Any = None
        self._encounters: Any = None
        self._cohort_frames: list[Any] = []
        self._cohort_flags: set[str] = set()
        self._cohorts_done = False
        self._held: list[Any] = []
        #: Table -> error of the tables :meth:`run` could not characterize.
        self.failures: dict[str, str] = {}

    # ------------------------------------------------------------------ #
    # Entry points                                                         #
    # ------------------------------------------------------------------ #

    @property
    def tables(self) -> list[str]:
        """Every table of the spec, in processing order."""
        return list(self.spec["tables"])

    def ensure(self, tables: Iterable[str], *, cohorts: bool = False) -> Characterization:
        """Characterize ``tables`` that are not done yet; return the result.

        Args:
            tables: Table names (those absent from the spec are ignored).
            cohorts: Also compute the patient pools, which read several tables.
        """
        self._harvest()
        wanted = {t.upper() for t in tables}
        if cohorts:
            wanted |= {str(f["table"]) for f in self.spec["cohorts"]["flags"].values()}
        for table, block in self.spec["tables"].items():
            if table not in wanted or table in self.result.tables:
                continue
            if table in self.failures:
                raise RuntimeError(f"{table} could not be characterized: {self.failures[table]}")
            if table in self.frames:
                self._gate()
                self.on_table(table)
                with self._all_or_nothing():
                    self._table(table, block)
            self.result.tables.add(table)
        if cohorts and not self._cohorts_done:
            if self.failures:
                raise RuntimeError(f"not characterized: {', '.join(sorted(self.failures))}")
            with self._all_or_nothing():
                self._cohorts()
            self._cohorts_done = True
        return self.result

    @contextmanager
    def _all_or_nothing(self) -> Iterator[None]:
        """Drop the rows of a step that fails, so no half-counted table is read."""
        before, held = len(self.result.rows), len(self._cohort_frames)
        try:
            yield
        except Exception:
            self.result.truncate(before)
            del self._cohort_frames[held:]
            raise

    def run(self) -> Characterization:
        """Characterize every table; mark the result complete when all succeed.

        A table that fails is recorded in :attr:`failures` and the others go
        on: the checks that read it report the error, the rest still answer.
        """
        for table in self.tables:
            try:
                self.ensure([table])
            except Exception as exc:
                logger.exception("characterization of %s failed: %s", table, exc)
                self.failures[table] = f"{exc.__class__.__name__}: {exc}"
        if not self.failures:
            try:
                self.ensure([], cohorts=True)
            except Exception as exc:
                logger.exception("characterization of the patient pools failed: %s", exc)
                self.failures["patient pools"] = f"{exc.__class__.__name__}: {exc}"
        self.result.complete = not self.failures
        return self.result

    def close(self) -> None:
        """Release the frames kept between tables."""
        for frame in self._held:
            frame.unpersist()
        self._held.clear()
        self._patients = self._encounters = None
        self._cohort_frames.clear()

    # ------------------------------------------------------------------ #
    # Small helpers                                                        #
    # ------------------------------------------------------------------ #

    def _keep(self, frame: Any) -> Any:
        held = frame.persist()
        self._held.append(held)
        return held

    def _emit(self, dataset: str, table: str, statistic: str, **values: Any) -> None:
        number = values.pop("number", None)
        values["text"] = values.get("text") or None  # blank text reads back as NULL
        self.result.extend(
            [
                CharacterizationRow(
                    dataset=dataset,
                    table=table,
                    statistic=statistic,
                    number=None if number is None else float(number),
                    **values,
                )
            ]
        )

    def _flag(self, condition: Any) -> Any:
        """Return 1 where ``condition`` holds, else 0 (NULL counts as false)."""
        return self.fn.when(condition, self.fn.lit(1)).otherwise(self.fn.lit(0))

    def _sum(self, condition: Any) -> Any:
        return self.fn.sum(self._flag(condition))

    def _day(self, day: date) -> Any:
        return self.fn.to_date(self.fn.lit(day.isoformat()))

    def _month_text(self, column: Any) -> Any:
        return self.fn.date_format(column, "yyyy-MM")

    def _valueset(self, table: str, column: str) -> tuple[list[str], list[str]] | None:
        """Return ``(codes, prefixes)`` of a bounded column, or ``None``."""
        codes = self.cdm.valuesets.get(table.lower(), {}).get(column)
        if not codes:
            return None
        exact = [str(c) for c in codes if not str(c).endswith("*")]
        return exact, [str(c)[:-1] for c in codes if str(c).endswith("*")]

    def _category(self, table: str, column: str, value: Any) -> str:
        """Return the report category of one raw value of a coded column."""
        if value is None:
            return MISSING
        text = str(value)
        allowed = self._valueset(table, column)
        if text in self._flavours or allowed is None:
            return text
        exact, prefixes = allowed
        return text if text in exact or text.startswith(tuple(prefixes) or ("\0",)) else OUTSIDE

    def _reference(self, name: str) -> dict[str, tuple[str, ...]] | None:
        if self._references is not None:
            return self._references.get(name)
        block = self.spec["codes"][name]
        return _reference(str(block["path"]), str(block["delimiter"]))

    # ------------------------------------------------------------------ #
    # Clean frames                                                         #
    # ------------------------------------------------------------------ #

    def _clean(self, table: str, names: Iterable[str], block: dict[str, Any]) -> Any:
        """Return ``table`` with only ``names``: trimmed text, dates and numbers.

        Blank text becomes NULL and a column the table does not have is all
        NULL, so every later expression can name any column of the spec.
        """
        fn = self.fn
        raw = self.frames[table]
        present = {str(c).upper(): str(c) for c in raw.columns}
        dates, numbers = set(block.get("dates", [])), set(block.get("numbers", []))
        numbers |= {str(m["column"]) for m in block.get("measures", [])}
        items: list[Any] = []
        for name in sorted(set(names)):
            source = present.get(name)
            if source is None:
                kind = "date" if name in dates else "double" if name in numbers else "string"
                items.append(fn.lit(None).cast(kind).alias(name))
            elif name in dates:
                items.append(fn.to_date(fn.col(source)).alias(name))
            elif name in numbers:
                items.append(fn.to_double(fn.col(source)).alias(name))
            else:
                text = fn.trim(fn.col(source).cast("string"))
                items.append(fn.when(text != fn.lit(""), text).alias(name))
        return raw.select(*items)

    def _in_lookback(self, block: dict[str, Any]) -> Any:
        """Return "this record is characterized": in the lookback, or undated."""
        fn = self.fn
        columns = [fn.col(c) for c in block.get("lookback", [])]
        if not columns:
            return fn.lit(True)
        start = self._day(add_months(self.as_of, -int(self.spec["lookback_months"])))
        recent, undated = columns[0] >= start, columns[0].isNull()
        for column in columns[1:]:
            recent, undated = recent | (column >= start), undated & column.isNull()
        return fn.coalesce(recent, fn.lit(False)) | undated

    def _needed(self, table: str, block: dict[str, Any]) -> set[str]:
        """Return every column the block of ``table`` reads."""
        names: set[str] = set(block["key"]["columns"])
        for field in (
            "ids",
            "providers",
            "patients",
            "dates",
            "times",
            "numbers",
            "visit",
            "lookback",
        ):
            names |= set(block.get(field, []))
        names |= set(block.get("replicated", []))
        for field in ("fields", "values", "by_fields", "other_dates", "valid"):
            names |= set(block.get(field, {}))
        for field in ("by", "date"):
            if block.get(field):
                names.add(str(block[field]))
        conditions = [*block.get("valid", {}).values()]
        conditions += block.get("completeness", {}).get("rows", {}).values()
        conditions += [str(d["where"]) for d in block.get("date_logic", []) if "where" in d]
        principal = block.get("principal")
        if principal:
            names |= {str(principal["column"]), str(principal["origin"])}
            conditions.append(str(principal["where"]))
        for flag in self._flags_of(table).values():
            conditions.append(str(flag.get("where", "")))
            names |= {str(flag["date"])} if flag.get("date") else set()
        for code in block.get("codes", []):
            names |= {str(code["code"])} | ({str(code["type"])} if code.get("type") else set())
        names |= {str(m["column"]) for m in block.get("measures", [])}
        names |= {str(s["column"]) for s in block.get("subsets", [])}
        known = {f.name.upper() for f in self.cdm.load_table_fields(table.lower())}
        for sql in conditions:
            names |= _names_in(sql) & known
        return names

    def _flags_of(self, table: str) -> dict[str, dict[str, Any]]:
        flags: dict[str, dict[str, Any]] = self.spec["cohorts"]["flags"]
        return {name: f for name, f in flags.items() if f["table"] == table}

    # ------------------------------------------------------------------ #
    # Shared frames: patients, encounters, refresh dates                   #
    # ------------------------------------------------------------------ #

    def _patient_frame(self) -> Any:
        """Patients with their birth date and earliest death date (persisted)."""
        if self._patients is not None:
            return self._patients
        fn, who = self.fn, self.spec["patient"]
        if who["table"] not in self.frames:
            return None
        births = self._clean(who["table"], [who["id"], who["birth"]], {"dates": [who["birth"]]})
        frame = (
            births.filter(fn.col(who["id"]).isNotNull())
            .groupBy(fn.col(who["id"]).alias("P_ID"))
            .agg(fn.min(fn.col(who["birth"])).alias("P_BIRTH"))
        )
        if who["death_table"] in self.frames:
            deaths = self._clean(
                who["death_table"], [who["id"], who["death"]], {"dates": [who["death"]]}
            )
            earliest = (
                deaths.filter(fn.col(who["id"]).isNotNull())
                .groupBy(fn.col(who["id"]).alias("P_ID"))
                .agg(fn.min(fn.col(who["death"])).alias("P_DEATH"))
            )
            frame = frame.join(earliest, on="P_ID", how="left")
        else:
            frame = frame.withColumn("P_DEATH", fn.lit(None).cast("date"))
        self._patients = self._keep(frame.withColumn("P_KNOWN", fn.lit(1)))
        return self._patients

    def _encounter_frame(self) -> Any:
        """One row per patient and encounter of the encounter table (persisted)."""
        if self._encounters is not None:
            return self._encounters
        fn, enc = self.fn, self.spec["encounter"]
        table = enc["table"]
        if table not in self.frames:
            return None
        patient = self.spec["patient"]["id"]
        block = self.spec["tables"][table]
        base = self._clean(
            table,
            [patient, enc["id"], enc["type"], enc["start"], enc["stop"], *block["lookback"]],
            block,
        ).withColumn("K", self._flag(self._in_lookback(block)))
        self._encounters = self._keep(
            base.filter(fn.col(enc["id"]).isNotNull())
            .groupBy(fn.col(patient).alias("E_PATIENT"), fn.col(enc["id"]).alias("E_ID"))
            .agg(
                fn.min(fn.col(enc["type"])).alias("E_TYPE"),
                fn.min(fn.col(enc["start"])).alias("E_START"),
                fn.max(fn.col(enc["stop"])).alias("E_STOP"),
                fn.max(fn.col("K")).alias("E_K"),
            )
        )
        return self._encounters

    def _harvest(self) -> None:
        """Read the refresh dates and settings of the source (first use only)."""
        if self._harvest_done:
            return
        self._harvest_done = True
        block = self.spec["harvest"]
        table, metadata = str(block["table"]), "XTBL_L3_METADATA"
        values: dict[str, str] = {}
        if table in self.frames:
            raw = self.frames[table]
            fn = self.fn
            names = [str(c) for c in raw.columns]
            aliases = [f"H{i}" for i in range(len(names))]
            rows = self._fetch(
                raw.select(
                    *[
                        fn.trim(fn.col(n).cast("string")).alias(a)
                        for n, a in zip(names, aliases, strict=True)
                    ]
                ).limit(1000),
                aliases,
            )
            for name, alias in zip(names, aliases, strict=True):
                values[name.upper()] = str(rows[0][alias] or "") if rows else ""
            self._emit("DATAMART_ALL", table, "RECORD_N", variable="NOBS", number=len(rows))
            self._structure(table)
            index = {n.upper(): a for n, a in zip(names, aliases, strict=True)}
            keys = [index[k] for k in block["key"] if k in index]
            full = [tuple(r[k] or "" for k in keys) for r in rows]
            name = "+".join(block["key"])
            self._emit(f"{table}_L3_N", table, "ALL_N", variable=name, number=len(full))
            self._emit(f"{table}_L3_N", table, "DISTINCT_N", variable=name, number=len(set(full)))
        prefix, suffix = str(block["prefix"]), str(block["suffix"])
        refreshed: dict[str, date] = {}
        for other in self.spec["tables"]:
            column = block["aliases"].get(other, f"{prefix}{other}{suffix}")
            day = _as_date(values.get(column) or None)
            if day is not None:
                refreshed[other] = day
                self._emit(
                    "XTBL_L3_REFRESH_DATE", other, "REFRESH_DATE",
                    variable="REFRESH_DATE", text=day.strftime("%d%b%Y").upper(),
                )  # fmt: skip
        latest = [refreshed[t] for t in block["max_of"] if t in refreshed]
        self._refresh_max = max(latest) if latest else None
        start = add_months(self.as_of, -int(self.spec["lookback_months"]))
        values.update(
            REFRESH_MAX=self._refresh_max.isoformat() if self._refresh_max else "",
            LOOKBACK_MONTHS=str(self.spec["lookback_months"]),
            LOOKBACK_DATE=start.isoformat(),
            RESPONSE_DATE=self.as_of.isoformat(),
        )
        for name, text in values.items():
            self._emit(
                metadata,
                "XTBL",
                "VALUE",
                variable=name,
                text=text[:10] if name.endswith(suffix) else text,
            )

    @property
    def refresh_max(self) -> date | None:
        """The latest refresh date of the source, when it records one."""
        self._harvest()
        return self._refresh_max

    @property
    def _future_after(self) -> date:
        """Dates after this day are future dates (the latest refresh date)."""
        return self._refresh_max or self.as_of

    # ------------------------------------------------------------------ #
    # One table                                                            #
    # ------------------------------------------------------------------ #

    def _table(self, table: str, block: dict[str, Any]) -> None:
        self._structure(table)
        base = self._clean(table, self._needed(table, block), block).withColumn(
            "K", self._flag(self._in_lookback(block))
        )
        records = self._totals(table, block, base)
        self._keys(table, block, base)
        self._distinct_key(table, block, base)
        self._foreign(table, block, base)
        self._codes(table, block, base)
        self._measures(table, block, base, records)
        self._principal(table, block, base)
        self._tokens(table, block, base)
        if block.get("age"):
            self._ages(table, block["age"])

    def _structure(self, table: str) -> None:
        """Compare the table's columns and types with the CDM."""
        kinds = {str(n).upper(): str(t).lower() for n, t in self.frames[table].dtypes}
        fields = [
            f
            for f in self.cdm.load_table_fields(table.lower())
            if not f.name.upper().startswith("RAW_")
        ]
        # A store that keeps everything as text cannot tell a wrong type.
        typed = any(not k.startswith(_TEXT_TYPES) for k in kinds.values())
        dataset = "DATAMART_STRUCTURE"
        for field in fields:
            name = field.name.upper()
            wants_number = any(w in field.rdbms_type for w in ("Number", "Date"))
            expected = "numeric" if wants_number else "character"
            kind = kinds.get(name)
            if kind is None:
                self._emit(dataset, table, "ABSENT", variable=name, category=expected, number=1)
            elif typed and self._mistyped(kind, field.rdbms_type):
                self._emit(
                    dataset,
                    table,
                    "MISTYPED",
                    variable=name,
                    category=expected,
                    text=kind,
                    number=1,
                )
        self._emit(dataset, table, "FIELD_N", number=len(fields))
        self._emit(dataset, table, "TYPED", number=1 if typed else 0)

    @staticmethod
    def _mistyped(kind: str, declared: str) -> bool:
        is_number = kind.startswith(_NUMBER_TYPES)
        is_date = kind.startswith(("date", "timestamp"))
        if "Date" in declared:
            return not is_date
        if "Number" in declared:
            return not is_number
        # Times are text or a time type; both read the same.
        return is_number or (is_date and "Time" not in declared)

    # -- totals ---------------------------------------------------------- #

    def _totals(self, table: str, block: dict[str, Any], base: Any) -> float:
        """Emit every additive count of the table; return its characterized records."""
        fn = self.fn
        kept = fn.col("K") == fn.lit(1)
        main = block.get("date")
        by = block.get("by")
        aggregates: dict[str, Any] = {"N_ALL": fn.sum(fn.lit(1)), "N_K": fn.sum(fn.col("K"))}

        def _measure(expression: Any) -> str:
            name = f"M{len(aggregates)}"
            aggregates[name] = expression
            return name

        def _missing(column: str, *, coded: bool) -> dict[str, str]:
            value = fn.col(column)
            found = {MISSING: _measure(self._sum(kept & value.isNull()))}
            if coded:
                for flavour in self._flavours:
                    found[flavour] = _measure(self._sum(kept & (value == fn.lit(flavour))))
                allowed = self._valueset(table, column)
                if allowed is not None:
                    exact, prefixes = allowed
                    known = value.isin([*exact, *self._flavours])
                    for prefix in prefixes:
                        known = known | value.startswith(prefix)
                    found[OUTSIDE] = _measure(self._sum(kept & value.isNotNull() & ~known))
            return found

        dates, numbers = set(block.get("dates", [])), set(block.get("numbers", []))
        key = block["key"]
        ids = {c: _missing(c, coded=False)[MISSING] for c in block.get("ids", [])}
        if key["name"] not in ids:
            ids[key["name"]] = _measure(self._sum(kept & fn.col(key["columns"][0]).isNull()))
        after = self._day(self._future_after)
        date_aliases = {
            c: (
                _missing(c, coded=False)[MISSING],
                _measure(self._sum(kept & (fn.col(c) > after))),
                _measure(fn.min(fn.when(kept, fn.col(c)))),
                _measure(fn.max(fn.when(kept, fn.col(c)))),
            )
            for c in block.get("dates", [])
        }
        times = {c: _missing(c, coded=False)[MISSING] for c in block.get("times", [])}
        coded_names = [*block.get("fields", {}), *block.get("by_fields", {})]
        fields = {
            c: _missing(c, coded=c not in dates | numbers) for c in dict.fromkeys(coded_names)
        }
        values: dict[str, dict[str, str]] = {}
        for column in block.get("values", {}):
            values[column] = _missing(column, coded=True)
            exact, _prefixes = self._valueset(table, column) or ([], [])
            for code in exact:
                if code not in self._flavours:
                    values[column][code] = _measure(
                        self._sum(kept & (fn.col(column) == fn.lit(code)))
                    )
        valid = {
            c: _measure(self._sum(kept & fn.expr(sql))) for c, sql in block.get("valid", {}).items()
        }
        completeness = block.get("completeness", {})
        complete = {
            n: _measure(self._sum(kept & fn.expr(s)))
            for n, s in completeness.get("rows", {}).items()
        }
        eligible = None
        if block.get("visit"):
            whole = kept & fn.col(key["columns"][0]).isNotNull()
            for column in block["visit"]:
                whole = whole & fn.col(column).isNotNull()
            eligible = _measure(self._sum(whole))
        subsets = [
            (s, _measure(self._sum(kept & (fn.col(s["column"]) == fn.lit(str(s["value"]))))))
            for s in block.get("subsets", [])
        ]

        keys = ([fn.col(by).alias("D_BY")] if by else []) + (
            [self._month_text(fn.col(main)).alias("D_MONTH")] if main else []
        )
        columns = [expression.alias(name) for name, expression in aggregates.items()]
        frame = base.groupBy(*keys).agg(*columns) if keys else base.agg(*columns)
        groups = self._fetch(
            frame, [*(["D_BY"] if by else []), *(["D_MONTH"] if main else []), *aggregates]
        )

        def _total(alias: str, rows: list[dict[str, Any]] | None = None) -> float:
            return float(sum(g[alias] or 0 for g in (groups if rows is None else rows)))

        records = _total("N_K")
        prefix = f"{block['prefix']}_L3"
        self._emit("DATAMART_ALL", table, "RECORD_N", variable="NOBS", number=_total("N_ALL"))
        for name, alias in ids.items():
            missing = _total(alias)
            self._emit(f"{prefix}_N", table, "ALL_N", variable=name, number=records - missing)
            self._emit(f"{prefix}_N", table, "NULL_N", variable=name, number=missing)
        for column, alias in valid.items():
            missing = _total(fields[column][MISSING])
            self._emit(f"{prefix}_N", table, "ALL_N", variable=column, number=records - missing)
            self._emit(f"{prefix}_N", table, "NULL_N", variable=column, number=missing)
            self._emit(f"{prefix}_N", table, "VALID_N", variable=column, number=_total(alias))
        for column, (nulls, future, low, high) in date_aliases.items():
            missing = _total(nulls)
            seen = {"MIN": [g[low] for g in groups], "MAX": [g[high] for g in groups]}
            for statistic, pick in (("MIN", min), ("MAX", max)):
                days = [d for d in map(_as_date, seen[statistic]) if d is not None]
                self._emit_date(table, column, statistic, pick(days) if days else None)
            if column == main:
                months = self._by_key(groups, "D_MONTH", "N_K")
                histogram = sorted((m, n) for m, n in months.items() if m is not None and n)
                for statistic, fraction in (("P5", 0.05), ("MEDIAN", 0.5), ("P95", 0.95)):
                    month = _percentile(histogram, fraction)
                    self._emit(
                        "XTBL_L3_DATES", table, statistic, variable=column,
                        text=month.replace("-", "_") if month else None,
                    )  # fmt: skip
            self._emit("XTBL_L3_DATES", table, "N", variable=column, number=records - missing)
            self._emit("XTBL_L3_DATES", table, "NMISS", variable=column, number=missing)
            self._emit(
                "XTBL_L3_DATES", table, "FUTURE_DT_N", variable=column, number=_total(future)
            )
        for column, alias in times.items():
            missing = _total(alias)
            self._emit("XTBL_L3_TIMES", table, "N", variable=column, number=records - missing)
            self._emit("XTBL_L3_TIMES", table, "NMISS", variable=column, number=missing)
        for column, dataset in {**block.get("fields", {}), **block.get("values", {})}.items():
            named = values.get(column) or fields[column]
            counted = 0.0
            for category, alias in named.items():
                number = _total(alias)
                counted += number
                self._emit(
                    dataset, table, "RECORD_N", variable=column, category=category, number=number
                )
            self._emit(
                dataset,
                table,
                "RECORD_N",
                variable=column,
                category=POPULATED,
                number=records - counted,
            )
        for name, alias in complete.items():
            self._emit(completeness["dataset"], table, "ALL_N", variable=name, number=_total(alias))
        for subset, alias in subsets:
            self._emit(
                subset["dataset"], table, "RECORD_N", variable=subset["column"],
                category=f"{subset['column']}={subset['value']}", number=_total(alias),
            )  # fmt: skip
        if main and block.get("date_dataset"):
            for month, number in sorted(self._by_key(groups, "D_MONTH", "N_K").items(), key=str):
                self._emit(
                    block["date_dataset"], table, "RECORD_N", variable=main,
                    category=month.replace("-", "_") if month else MISSING, number=number,
                )  # fmt: skip
        if by:
            self._totals_by(table, block, groups, fields, eligible)
        return records

    @staticmethod
    def _by_key(groups: list[dict[str, Any]], key: str, alias: str) -> dict[Any, float]:
        out: dict[Any, float] = defaultdict(float)
        for group in groups:
            out[group[key]] += float(group[alias] or 0)
        return dict(out)

    def _emit_date(self, table: str, column: str, statistic: str, day: date | None) -> None:
        text = f"{day.year:04d}_{day.month:02d}" if day else None
        self._emit("XTBL_L3_DATES", table, statistic, variable=column, text=text)

    def _totals_by(
        self,
        table: str,
        block: dict[str, Any],
        groups: list[dict[str, Any]],
        fields: dict[str, dict[str, str]],
        eligible: str | None,
    ) -> None:
        """Emit the totals split by the ``by`` column (encounter type, source)."""
        by = str(block["by"])
        split: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for group in groups:
            split[self._category(table, by, group["D_BY"])].append(group)
        for category, rows in sorted(split.items()):
            records = float(sum(g["N_K"] or 0 for g in rows))
            self._emit(
                block["by_dataset"],
                table,
                "RECORD_N",
                variable=by,
                category=category,
                number=records,
            )
            if eligible is not None:
                self._emit(
                    block["by_dataset"], table, "ELIG_RECORD_N", variable=by, category=category,
                    number=sum(g[eligible] or 0 for g in rows),
                )  # fmt: skip
            for month, number in sorted(self._by_key(rows, "D_MONTH", "N_K").items(), key=str):
                self._emit(
                    block["by_date_dataset"], table, "RECORD_N", variable=by, category=category,
                    cross_variable=block["date"], number=number,
                    cross_category=month.replace("-", "_") if month else MISSING,
                )  # fmt: skip
            for column, dataset in block.get("by_fields", {}).items():
                counted = 0.0
                for cross, alias in fields[column].items():
                    number = float(sum(g[alias] or 0 for g in rows))
                    counted += number
                    self._emit(
                        dataset, table, "RECORD_N", variable=by, category=category,
                        cross_variable=column, cross_category=cross, number=number,
                    )  # fmt: skip
                self._emit(
                    dataset, table, "RECORD_N", variable=by, category=category,
                    cross_variable=column, cross_category=POPULATED, number=records - counted,
                )  # fmt: skip

    # -- patients and encounters ------------------------------------------ #

    def _keys(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Emit what needs distinct patients or encounters."""
        fn = self.fn
        patient, enc = self.spec["patient"]["id"], self.spec["encounter"]
        ids = set(block.get("ids", []))
        for column, dataset in block.get("other_dates", {}).items():
            self._months_by(table, block, base, column, dataset)
        if patient not in ids or block.get("patients"):
            return
        has_encounter = enc["id"] in ids
        present = {str(c).upper() for c in self.frames[table].columns}
        replicated = [c for c in block.get("replicated", []) if c in present]
        by = block.get("by")
        by = by if block.get("visit") or by in replicated else None
        group = [
            patient,
            *([enc["id"]] if has_encounter else []),
            *(replicated or ([by] if by else [])),
        ]
        kept = fn.col("K") == fn.lit(1)
        aggregates = [fn.sum(fn.lit(1)).alias("N"), fn.sum(fn.col("K")).alias("NK")]
        logic = block.get("date_logic", [])
        lows, flags, lasts = [], [], []
        for i, rule in enumerate(logic):
            if "date" in rule:
                lows.append((f"L{i}", rule))
                aggregates.append(fn.min(fn.when(kept, fn.col(rule["date"]))).alias(f"L{i}"))
            elif "where" in rule:
                flags.append((f"F{i}", rule))
                aggregates.append(fn.max(self._flag(kept & fn.expr(rule["where"]))).alias(f"F{i}"))
            else:
                lasts.append((f"S{i}", rule))
                aggregates.append(fn.max(fn.when(kept, fn.col(rule["after_stop"]))).alias(f"S{i}"))
        cohort = self._cohort_columns(table)
        aggregates += [
            fn.max(self._flag(kept & condition)).alias(name) for name, condition in cohort
        ]
        for i, subset in enumerate(block.get("subsets", [])):
            hit = fn.col(subset["column"]) == fn.lit(str(subset["value"]))
            aggregates.append(fn.max(self._flag(kept & hit)).alias(f"U{i}"))
        grouped = base.groupBy(*[fn.col(c) for c in group]).agg(*aggregates).persist()
        try:
            self._patients_of(table, block, grouped, lows, flags, [n for n, _c in cohort])
            if by:
                self._patients_by(table, block, grouped, str(by))
            if has_encounter:
                self._encounters_of(table, block, grouped)
                self._against_encounters(table, block, grouped, replicated, lasts)
        finally:
            grouped.unpersist()
        if block.get("visit"):
            self._visits(table, block, base)

    def _patients_of(
        self,
        table: str,
        block: dict[str, Any],
        grouped: Any,
        lows: list[tuple[str, dict[str, Any]]],
        flags: list[tuple[str, dict[str, Any]]],
        cohort: list[str],
    ) -> None:
        """Distinct and orphan patients, illogical dates, and the cohort flags."""
        fn, patient = self.fn, self.spec["patient"]["id"]
        subsets = block.get("subsets", [])
        per_patient = (
            grouped.filter(fn.col(patient).isNotNull())
            .groupBy(fn.col(patient).alias("P_ID"))
            .agg(
                fn.sum(fn.col("NK")).alias("NK"),
                *[fn.min(fn.col(n)).alias(n) for n, _r in lows],
                *[fn.max(fn.col(n)).alias(n) for n, _r in flags],
                *[fn.max(fn.col(n)).alias(n) for n in cohort],
                *[fn.max(fn.col(f"U{i}")).alias(f"U{i}") for i in range(len(subsets))],
            )
        )
        if cohort:
            per_patient = self._keep(per_patient)
            self._cohort_frames.append((cohort, per_patient.select("P_ID", *cohort)))
        reference = self._patient_frame()
        aggregates = {"D_K": self._sum(fn.col("NK") > fn.lit(0))}
        for name, _rule in flags:
            aggregates[name] = fn.sum(fn.col(name))
        for i in range(len(subsets)):
            aggregates[f"U{i}"] = fn.sum(fn.col(f"U{i}"))
        joined = per_patient
        if reference is not None:
            joined = per_patient.join(reference, on="P_ID", how="left")
            aggregates["ORPHAN"] = self._sum(fn.col("P_KNOWN").isNull())
            for name, rule in lows:
                if "birth" in rule["against"]:
                    aggregates[f"{name}B"] = self._sum(fn.col(name) < fn.col("P_BIRTH"))
                if "death" in rule["against"]:
                    aggregates[f"{name}D"] = self._sum(fn.col(name) > fn.col("P_DEATH"))
        names = list(aggregates)
        # Aliases must not repeat an input column name on every engine.
        frame = joined.agg(*[aggregates[n].alias(f"R_{n}") for n in names])
        rows = self._fetch(frame, [f"R_{n}" for n in names])
        found = {n: float(rows[0][f"R_{n}"] or 0) if rows else 0.0 for n in names}
        self._emit(
            f"{block['prefix']}_L3_N", table, "DISTINCT_N", variable=patient, number=found["D_K"]
        )
        who = self.spec["patient"]
        if "ORPHAN" in found and table != who["table"]:
            self._mismatch(who["table"], table, f"{patient} Orphan", found["ORPHAN"])
        for i, subset in enumerate(subsets):
            self._emit(
                subset["dataset"], table, "DISTINCT_PATID_N", variable=subset["column"],
                category=f"{subset['column']}={subset['value']}", number=found[f"U{i}"],
            )  # fmt: skip
        for name, rule in lows:
            if f"{name}B" in found:
                self._illogical(f"{rule['date']} < {who['birth']}", found[f"{name}B"])
            if f"{name}D" in found:
                self._illogical(f"{rule['date']} > {who['death']}", found[f"{name}D"])
        for name, rule in flags:
            self._illogical(str(rule["label"]), found[name])

    def _illogical(self, label: str, patients: float) -> None:
        self._emit(
            "XTBL_L3_DATE_LOGIC", "XTBL", "DISTINCT_PATID_N",
            variable="DATE_COMPARISON", category=label, number=patients,
        )  # fmt: skip

    def _mismatch(self, owner: str, table: str, variable: str, number: float) -> None:
        self._emit(
            "XTBL_L3_MISMATCH",
            f"{owner} and {table}",
            "DISTINCT_N",
            variable=variable,
            number=number,
        )

    def _patients_by(self, table: str, block: dict[str, Any], grouped: Any, by: str) -> None:
        """Distinct patients per value of the ``by`` column."""
        fn, patient = self.fn, self.spec["patient"]["id"]
        frame = (
            grouped.filter((fn.col("NK") > fn.lit(0)) & fn.col(patient).isNotNull())
            .select(fn.col(patient), fn.col(by).alias("D_BY"))
            .distinct()
            .groupBy("D_BY")
            .agg(fn.sum(fn.lit(1)).alias("N"))
        )
        self._emit_by(
            table,
            block["by_dataset"],
            by,
            "DISTINCT_PATID_N",
            self._fetch(frame, ["D_BY", "N"]),
            "N",
        )

    def _emit_by(
        self, table: str, dataset: str, by: str, statistic: str, rows: list[dict[str, Any]], alias: str,
        *, owner: str | None = None,
    ) -> None:  # fmt: skip
        totals: dict[str, float] = defaultdict(float)
        for row in rows:
            totals[self._category(owner or table, by, row["D_BY"])] += float(row[alias] or 0)
        label = "XTBL" if owner else table
        for category, number in sorted(totals.items()):
            self._emit(dataset, label, statistic, variable=by, category=category, number=number)

    def _visits(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Distinct visits: one per patient, type, day and provider."""
        fn, by, visit = self.fn, str(block["by"]), list(block["visit"])
        whole = fn.col("K") == fn.lit(1)
        for column in visit:
            whole = whole & fn.col(column).isNotNull()
        frame = (
            base.filter(whole)
            .select(*visit)
            .distinct()
            .groupBy(fn.col(by).alias("D_BY"))
            .agg(fn.sum(fn.lit(1)).alias("N"))
        )
        self._emit_by(
            table,
            block["by_dataset"],
            by,
            "DISTINCT_VISIT_N",
            self._fetch(frame, ["D_BY", "N"]),
            "N",
        )

    def _months_by(
        self, table: str, block: dict[str, Any], base: Any, column: str, dataset: str
    ) -> None:
        """Records per month of a second date, split by the ``by`` column."""
        fn, by = self.fn, str(block["by"])
        frame = (
            base.filter(fn.col("K") == fn.lit(1))
            .groupBy(fn.col(by).alias("D_BY"), self._month_text(fn.col(column)).alias("D_MONTH"))
            .agg(fn.sum(fn.lit(1)).alias("N"))
        )
        totals: dict[tuple[str, str], float] = defaultdict(float)
        for row in self._fetch(frame, ["D_BY", "D_MONTH", "N"]):
            month = str(row["D_MONTH"]).replace("-", "_") if row["D_MONTH"] else MISSING
            totals[self._category(table, by, row["D_BY"]), month] += float(row["N"] or 0)
        for (category, month), number in sorted(totals.items()):
            self._emit(
                dataset, table, "RECORD_N", variable=by, category=category,
                cross_variable=column, cross_category=month, number=number,
            )  # fmt: skip

    def _encounters_of(self, table: str, block: dict[str, Any], grouped: Any) -> None:
        """Distinct and orphan encounters, and encounters shared by patients."""
        fn, patient, enc = self.fn, self.spec["patient"]["id"], self.spec["encounter"]
        inside = fn.col("NK") > fn.lit(0)
        frame = (
            grouped.filter(fn.col(enc["id"]).isNotNull())
            .groupBy(fn.col(enc["id"]).alias("E_ID"))
            .agg(
                fn.sum(fn.col("NK")).alias("NK"),
                fn.min(fn.when(inside, fn.col(patient))).alias("LOW"),
                fn.max(fn.when(inside, fn.col(patient))).alias("HIGH"),
            )
        )
        reference = self._encounter_frame() if table != enc["table"] else None
        orphan = fn.lit(0)
        if reference is not None:
            known = reference.select("E_ID").distinct().withColumn("E_KNOWN", fn.lit(1))
            frame = frame.join(known, on="E_ID", how="left")
            orphan = self._flag(fn.col("E_KNOWN").isNull())
        rows = self._fetch(
            frame.agg(
                self._sum(fn.col("NK") > fn.lit(0)).alias("R_K"),
                self._sum(fn.col("LOW") != fn.col("HIGH")).alias("R_SHARED"),
                fn.sum(orphan).alias("R_ORPHAN"),
            ),
            ["R_K", "R_SHARED", "R_ORPHAN"],
        )
        found = rows[0] if rows else {}
        self._emit(
            f"{block['prefix']}_L3_N",
            table,
            "DISTINCT_N",
            variable=enc["id"],
            number=found.get("R_K") or 0,
        )
        self._emit(
            "XTBL_L3_NON_UNIQUE",
            table,
            "DISTINCT_N",
            variable=enc["id"],
            number=found.get("R_SHARED") or 0,
        )
        if reference is not None:
            self._mismatch(
                enc["table"], table, f"{enc['id']} Orphan", float(found.get("R_ORPHAN") or 0)
            )

    def _against_encounters(
        self,
        table: str,
        block: dict[str, Any],
        grouped: Any,
        replicated: list[str],
        lasts: list[tuple[str, dict[str, Any]]],
    ) -> None:
        """Compare records with their encounter: type, replicated fields, discharge."""
        dataset = block.get("encounter_types")
        if not (dataset or replicated or lasts):
            return
        reference = self._encounter_frame()
        if reference is None:
            return
        fn, patient, enc = self.fn, self.spec["patient"]["id"], self.spec["encounter"]
        records = grouped.withColumnRenamed(patient, "E_PATIENT").withColumnRenamed(
            enc["id"], "E_ID"
        )
        joined = records.join(reference, on=["E_PATIENT", "E_ID"], how="inner")
        if dataset:
            frame = (
                joined.filter((fn.col("NK") > fn.lit(0)) & (fn.col("E_K") == fn.lit(1)))
                .groupBy("E_PATIENT", "E_TYPE")
                .agg(fn.sum(fn.col("NK")).alias("NK"))
                .groupBy(fn.col("E_TYPE").alias("D_BY"))
                .agg(fn.sum(fn.col("NK")).alias("R_N"), fn.sum(fn.lit(1)).alias("R_P"))
            )
            rows = self._fetch(frame, ["D_BY", "R_N", "R_P"])
            for statistic, alias in (("RECORD_N", "R_N"), ("DISTINCT_PATID_N", "R_P")):
                self._emit_by(
                    table, dataset, enc["type"], statistic, rows, alias, owner=enc["table"]
                )
        if not (replicated or lasts):
            return
        same = {enc["type"]: "E_TYPE", enc["start"]: "E_START"}
        per_patient = joined.groupBy("E_PATIENT").agg(
            *[
                fn.sum(
                    fn.when(fn.col(c).eqNullSafe(fn.col(same[c])), fn.lit(0)).otherwise(fn.col("N"))
                ).alias(f"X{i}")
                for i, c in enumerate(replicated)
            ],
            *[
                fn.max(
                    self._flag(
                        (fn.col("E_K") == fn.lit(1))
                        & (fn.col(n) > fn.date_add(fn.col("E_STOP"), int(rule["days"])))
                    )
                ).alias(n)
                for n, rule in lasts
            ],
        )
        names = [*(f"X{i}" for i in range(len(replicated))), *(n for n, _r in lasts)]
        rows = self._fetch(
            per_patient.agg(*[fn.sum(fn.col(n)).alias(f"R_{n}") for n in names]),
            [f"R_{n}" for n in names],
        )
        found = rows[0] if rows else {}
        for i, column in enumerate(replicated):
            self._mismatch(
                enc["table"], table, f"{column} Mismatch", float(found.get(f"R_X{i}") or 0)
            )
        for name, rule in lasts:
            self._illogical(str(rule["label"]), float(found.get(f"R_{name}") or 0))

    # -- cohorts ----------------------------------------------------------- #

    def _window_start(self, years: int) -> date:
        """First day of the month, ``years`` years and a quarter before the query date."""
        return add_months(self.as_of.replace(day=1), -(12 * years + 3))

    def _cohort_columns(self, table: str) -> list[tuple[str, Any]]:
        """Return ``(flag column, condition)`` for the cohorts read from ``table``."""
        fn = self.fn
        out: list[tuple[str, Any]] = []
        for name, flag in self._flags_of(table).items():
            condition = fn.expr(str(flag["where"])) if flag.get("where") else fn.lit(True)
            if not flag.get("date"):
                out.append((f"C_{name}", condition))
                continue
            day = fn.col(str(flag["date"]))
            until = self._day(add_months(self.as_of.replace(day=1), -3))
            for years in self.spec["cohorts"]["windows"]:
                since = self._day(self._window_start(int(years)))
                out.append((f"C_{name}_{years}", condition & (day >= since) & (day <= until)))
        return out

    def _cohorts(self) -> None:
        """Emit the patient pools: patients who meet several criteria."""
        fn, cohorts = self.fn, self.spec["cohorts"]
        available = [name for names, _f in self._cohort_frames for name in names]
        if not available:
            return
        merged = None
        for names, frame in self._cohort_frames:
            aligned = frame.select(
                "P_ID", *[fn.col(n) if n in names else fn.lit(0).alias(n) for n in available]
            )
            merged = aligned if merged is None else merged.unionByName(aligned)
        per_patient = merged.groupBy("P_ID").agg(*[fn.max(fn.col(n)).alias(n) for n in available])  # type: ignore[union-attr]
        wanted: list[tuple[dict[str, Any], int, Any]] = []
        for dataset in cohorts["datasets"]:
            windows = [dataset["window"]] if "window" in dataset else cohorts["windows"]
            for years in windows:
                condition = fn.lit(True)
                for group in dataset["all"]:
                    present = [
                        n for f in group for n in (f"C_{f}_{years}", f"C_{f}") if n in available
                    ]
                    any_of = fn.lit(False)
                    for name in present:
                        any_of = any_of | (fn.col(name) == fn.lit(1))
                    condition = condition & any_of
                wanted.append((dataset, int(years), condition))
        aliases = [f"R_{i}" for i in range(len(wanted))]
        rows = self._fetch(
            per_patient.agg(
                *[self._sum(c).alias(a) for (_d, _y, c), a in zip(wanted, aliases, strict=True)]
            ),
            aliases,
        )
        for (dataset, years, _c), alias in zip(wanted, aliases, strict=True):
            number = float(rows[0][alias] or 0) if rows else 0.0
            named = {"variable": dataset["variable"]} if "variable" in dataset else {
                "variable": "PERIOD", "category": f"{years} yr" if years == 1 else f"{years} yrs",
            }  # fmt: skip
            self._emit(
                dataset["dataset"],
                dataset.get("table", "XTBL"),
                "DISTINCT_PATID_N",
                number=number,
                **named,
            )

    # -- keys, foreign ids -------------------------------------------------- #

    def _distinct_key(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Emit the number of distinct primary keys."""
        fn, key = self.fn, block["key"]
        dataset = f"{block['prefix']}_L3_N"
        if any(
            True for _ in self.result.select(dataset, statistic="DISTINCT_N", variable=key["name"])
        ):
            return  # already counted as a patient or encounter id
        rest = [
            fn.coalesce(fn.col(c).cast("string"), fn.lit("")).alias(c) for c in key["columns"][1:]
        ]
        frame = (
            base.filter((fn.col("K") == fn.lit(1)) & fn.col(key["columns"][0]).isNotNull())
            .select(fn.col(key["columns"][0]), *rest)
            .distinct()
            .agg(fn.sum(fn.lit(1)).alias("R_N"))
        )
        rows = self._fetch(frame, ["R_N"])
        self._emit(
            dataset,
            table,
            "DISTINCT_N",
            variable=key["name"],
            number=rows[0]["R_N"] or 0 if rows else 0,
        )

    def _foreign(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Emit distinct and orphan ids for providers and secondary patient ids."""
        fn = self.fn
        who, provider = self.spec["patient"], self.spec["provider"]
        links = [(c, provider) for c in block.get("providers", [])]
        links += [(c, who) for c in block.get("patients", [])]
        for column, owner in links:
            frame = (
                base.filter(fn.col(column).isNotNull())
                .groupBy(fn.col(column).alias("F_ID"))
                .agg(fn.max(fn.col("K")).alias("K"))
            )
            known = None
            if owner["table"] in self.frames:
                ids = self._clean(owner["table"], [owner["id"]], {}).select(
                    fn.col(owner["id"]).alias("F_ID")
                )
                known = (
                    ids.filter(fn.col("F_ID").isNotNull())
                    .distinct()
                    .withColumn("F_KNOWN", fn.lit(1))
                )
                frame = frame.join(known, on="F_ID", how="left")
            orphan = self._flag(fn.col("F_KNOWN").isNull()) if known is not None else fn.lit(0)
            rows = self._fetch(
                frame.agg(fn.sum(fn.col("K")).alias("R_K"), fn.sum(orphan).alias("R_ORPHAN")),
                ["R_K", "R_ORPHAN"],
            )
            found = rows[0] if rows else {}
            self._emit(
                f"{block['prefix']}_L3_N",
                table,
                "DISTINCT_N",
                variable=column,
                number=found.get("R_K") or 0,
            )
            if known is not None:
                label = f"{column if owner is who else owner['id']} Orphan"
                self._mismatch(owner["table"], table, label, float(found.get("R_ORPHAN") or 0))
        for other in block.get("absent_from", []):
            if other["table"] not in self.frames:
                continue
            column = str(other["id"])
            known = (
                self._clean(other["table"], [column], {})
                .select(fn.col(column).alias("F_ID"))
                .distinct()
                .withColumn("F_KNOWN", fn.lit(1))
            )
            own = (
                base.filter(fn.col(column).isNotNull())
                .select(fn.col(column).alias("F_ID"))
                .distinct()
            )
            rows = self._fetch(
                own.join(known, on="F_ID", how="left").agg(
                    self._sum(fn.col("F_KNOWN").isNull()).alias("R_N")
                ),
                ["R_N"],
            )
            self._mismatch(
                other["table"],
                table,
                f"{column} Orphan",
                float(rows[0]["R_N"] or 0) if rows else 0.0,
            )

    # -- codes --------------------------------------------------------------- #

    def _codes(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Emit code totals per code type, shape errors, panels and tiers."""
        fn = self.fn
        summary: dict[str, dict[str, Any]] = {}
        for entry in block.get("codes", []):
            code, kind = str(entry["code"]), entry.get("type")
            keys = [fn.col(code).alias("CODE")] + ([fn.col(kind).alias("KIND")] if kind else [])
            frame = (
                base.filter(fn.col(code).isNotNull())
                .groupBy(*keys)
                .agg(fn.sum(fn.lit(1)).alias("N"), fn.sum(fn.col("K")).alias("NK"))
            )
            rows = self._fetch(frame, ["CODE", *(["KIND"] if kind else []), "N", "NK"])
            found: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
            for row in rows:
                label = str(row["KIND"]) if kind and row["KIND"] is not None else MISSING
                if not kind:
                    label = str(entry["type_label"])
                found[label][str(row["CODE"])] = (float(row["N"] or 0), float(row["NK"] or 0))
            if entry.get("dataset"):
                self._code_totals(table, entry, found)
            self._code_errors(entry, found, summary)
            if entry.get("panels"):
                self._panels(table, entry, found)
            if entry.get("tiers"):
                self._tiers(table, block, entry, found)
        for label, totals in sorted(summary.items()):
            seen, bad, misplaced = totals["codes"], totals["bad"], totals["misplaced"]
            numbers: dict[str, float | None] = {
                "RECORDS": sum(seen.values()),
                "CODES": len(seen),
                "BAD_RECORDS": sum(bad.values()),
                "BAD_CODES": len(bad),
                "MISPLACED_RECORDS": sum(misplaced.values()) if totals["classed"] else None,
                "MISPLACED_CODES": len(misplaced) if totals["classed"] else None,
            }
            for statistic, number in numbers.items():
                if number is not None:
                    self._emit(
                        "CODE_SUMMARY",
                        table,
                        statistic,
                        variable="CODE TYPE",
                        category=label,
                        number=number,
                    )

    def _code_totals(
        self, table: str, entry: dict[str, Any], found: dict[str, dict[str, tuple[float, float]]]
    ) -> None:
        for label in sorted({*found, *entry["rules"]}):
            inside = [nk for _n, nk in found.get(label, {}).values() if nk > 0]
            for statistic, number in (("RECORD_N", sum(inside)), ("DISTINCT_CODE_N", len(inside))):
                self._emit(
                    entry["dataset"], table, statistic, variable=str(entry["code"]),
                    cross_variable=str(entry.get("type") or ""), cross_category=label, number=number,
                )  # fmt: skip

    def _code_errors(
        self,
        entry: dict[str, Any],
        found: dict[str, dict[str, tuple[float, float]]],
        summary: dict[str, dict[str, Any]],
    ) -> None:
        """Add the shape and class errors of one code column (all records)."""
        classes = self._reference("loinc")
        expected, unexpected = entry.get("expected_class"), entry.get("unexpected_class")
        for label, rule in entry["rules"].items():
            if rule not in CODE_RULES:
                raise ValueError(f"unknown code rule {rule!r}")
            codes = found.get(str(label), {})
            if not codes:
                continue
            totals = summary.setdefault(
                str(label), {"codes": {}, "bad": {}, "misplaced": {}, "classed": True}
            )
            classed = rule == "loinc" and (expected or unexpected)
            if classed and classes is None:
                totals["classed"] = False
            for code, (records, _inside) in codes.items():
                totals["codes"][code] = totals["codes"].get(code, 0.0) + records
                if is_bad_code(rule, code):
                    totals["bad"][code] = totals["bad"].get(code, 0.0) + records
                if classed and classes is not None:
                    kind = classes.get(code, ("",))[0]
                    if unexpected:
                        wrong = kind in unexpected
                    else:
                        wrong = bool(kind) and kind not in (expected or ())
                    if wrong:
                        totals["misplaced"][code] = totals["misplaced"].get(code, 0.0) + records

    def _panels(
        self, table: str, entry: dict[str, Any], found: dict[str, dict[str, tuple[float, float]]]
    ) -> None:
        """Emit LOINC records and how many of them are panel codes."""
        classes = self._reference("loinc")
        dataset = entry["dataset"] if entry["panels"] is True else str(entry["panels"])
        label = next(name for name, rule in entry["rules"].items() if rule == "loinc")
        codes = found.get(str(label), {})
        numbers: dict[str, float | None] = {"LOINC": sum(nk for _n, nk in codes.values())}
        if classes is not None:
            panels = [nk for c, (_n, nk) in codes.items() if (classes.get(c) or ("", ""))[1] == "Y"]
            numbers["Panel"] = sum(panels)
        for category, number in numbers.items():
            self._emit(
                dataset, table, "RECORD_N", variable=str(entry["code"]),
                cross_variable="PANEL_TYPE", cross_category=category, number=number,
            )  # fmt: skip

    def _tiers(
        self,
        table: str,
        block: dict[str, Any],
        entry: dict[str, Any],
        found: dict[str, dict[str, tuple[float, float]]],
    ) -> None:
        """Emit records per term-type tier (codes the reference lacks are Unknown)."""
        tiers = entry["tiers"]
        reference = self._reference("rxnorm") or {}
        brands = set(self.spec["codes"]["rxnorm"]["brand_types"])
        totals = {f"Tier {i}": 0.0 for i in range(1, 5)} | {"Unknown": 0.0, "Tier 1 brand": 0.0}
        for code, (_n, inside) in found.get(str(tiers["type"]), {}).items():
            term_type, tier = (reference.get(code) or ("", "Unknown"))[:2]
            totals[tier] = totals.get(tier, 0.0) + inside
            if term_type in brands:
                totals["Tier 1 brand"] += inside
        if not entry.get("type"):
            # Records without a code belong to the table's one code type.
            nulls = self.result.number(
                str(block["fields"][entry["code"]]), "RECORD_N", table=table,
                variable=str(entry["code"]), category=MISSING,
            )  # fmt: skip
            totals["Unknown"] += nulls or 0.0
        for tier, number in totals.items():
            self._emit(
                tiers["dataset"],
                table,
                "RECORD_N",
                variable=tiers["variable"],
                category=tier,
                number=number,
            )

    # -- measurements ---------------------------------------------------------- #

    def _measures(self, table: str, block: dict[str, Any], base: Any, records: float) -> None:
        """Emit the distribution and the value groups of each measurement."""
        fn = self.fn
        for measure in block.get("measures", []):
            column = fn.col(measure["column"])
            frame = (
                base.filter((fn.col("K") == fn.lit(1)) & column.isNotNull())
                .groupBy(fn.round(column, 1).alias("FINE"), fn.round(column, 0).alias("WHOLE"))
                .agg(fn.sum(fn.lit(1)).alias("N"))
            )
            rows = self._fetch(frame, ["FINE", "WHOLE", "N"])
            name = str(measure.get("variable") or measure["column"])
            self._distribution(
                table, measure, name,
                [(float(r["FINE"]), float(r["WHOLE"]), float(r["N"])) for r in rows], records,
            )  # fmt: skip

    def _distribution(
        self,
        table: str,
        block: dict[str, Any],
        name: str,
        values: list[tuple[float, float, float]],
        records: float,
    ) -> None:
        """Emit statistics and band counts of ``(fine value, whole value, records)``."""
        given = sum(n for _f, _w, n in values)
        if block.get("stats"):
            fine = sorted((f, n) for f, _w, n in values)
            stats = {
                "MIN": fine[0][0] if fine else None,
                "MEAN": sum(f * n for f, n in fine) / given if given else None,
                "MEDIAN": _percentile(fine, 0.5) if fine else None,
                "MAX": fine[-1][0] if fine else None,
                "N": given,
                MISSING: records - given,
            }
            for statistic, number in stats.items():
                self._emit(block["stats"], table, statistic, variable=name, number=number)
        bands = [(str(label), _band_of(str(label))) for label in block["bands"]]
        totals = {label: 0.0 for label, _test in bands}
        for _f, whole, n in values:
            for label, test in bands:
                if test(whole):
                    totals[label] += n
                    break
        totals[MISSING] = records - given
        for label, number in totals.items():
            self._emit(
                block["groups"],
                table,
                "RECORD_N",
                variable=block["group_variable"],
                category=label,
                number=number,
            )

    def _ages(self, table: str, block: dict[str, Any]) -> None:
        """Emit the age distribution: age today, or at death."""
        fn = self.fn
        frame = self._patient_frame()
        until = fn.coalesce(
            fn.least(fn.col("P_DEATH"), self._day(self.as_of)), self._day(self.as_of)
        )
        birth = fn.col("P_BIRTH")

        def day_of_year(column: Any) -> Any:
            return fn.month(column) * 100 + fn.dayofmonth(column)

        # Whole years, cut towards zero: born after death by under a year is 0.
        span = fn.year(until) - fn.year(birth)
        short, over = (
            day_of_year(until) < day_of_year(birth),
            day_of_year(until) > day_of_year(birth),
        )
        age = (
            fn.when((span > fn.lit(0)) & short, span - fn.lit(1))
            .when((span < fn.lit(0)) & over, span + fn.lit(1))
            .otherwise(span)
        )
        rows = self._fetch(
            frame.select(fn.when(birth.isNotNull(), age).alias("AGE_Y"))
            .groupBy("AGE_Y")
            .agg(fn.sum(fn.lit(1)).alias("N")),
            ["AGE_Y", "N"],
        )
        values = [
            (float(r["AGE_Y"]), float(r["AGE_Y"]), float(r["N"]))
            for r in rows
            if r["AGE_Y"] is not None
        ]
        self._distribution(
            table, block, str(block["variable"]), values, float(sum(r["N"] for r in rows))
        )

    # -- principal diagnoses, tokens --------------------------------------------- #

    def _principal(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Emit encounters with and without a principal record, by type and origin."""
        rule = block.get("principal")
        if not rule:
            return
        fn, enc = self.fn, self.spec["encounter"]
        by, origin, column = str(block["by"]), str(rule["origin"]), str(rule["column"])
        hit = fn.col(column) == fn.lit(str(rule["value"]))
        given = fn.col(column).isNotNull() & ~fn.col(column).isin(self._flavours)
        frame = (
            base.filter((fn.col("K") == fn.lit(1)) & fn.expr(str(rule["where"])))
            .groupBy(fn.col(by).alias("D_BY"), fn.col(origin).alias("D_ORIGIN"), fn.col(enc["id"]))
            .agg(
                fn.sum(self._flag(hit)).alias("HITS"),
                fn.sum(self._flag(given)).alias("GIVEN"),
                fn.sum(fn.lit(1)).alias("N"),
            )
            .groupBy("D_BY", "D_ORIGIN")
            .agg(
                self._sum(fn.col("HITS") > fn.lit(0)).alias("R_WITH"),
                self._sum(fn.col("HITS") == fn.lit(0)).alias("R_WITHOUT"),
                fn.sum(fn.col("HITS")).alias("R_HITS"),
                fn.sum(fn.col("GIVEN")).alias("R_GIVEN"),
                fn.sum(fn.col("N")).alias("R_N"),
            )
        )
        names = ["R_WITH", "R_WITHOUT", "R_HITS", "R_GIVEN", "R_N"]
        for row in self._fetch(frame, ["D_BY", "D_ORIGIN", *names]):
            shared = {
                "variable": by, "category": self._category(table, by, row["D_BY"]),
                "cross_variable2": origin, "cross_category2": self._category(table, origin, row["D_ORIGIN"]),
            }  # fmt: skip
            hits, filled, records = (float(row[n] or 0) for n in ("R_HITS", "R_GIVEN", "R_N"))
            for category, number in (
                (str(rule["value"]), hits),
                (POPULATED, filled - hits),
                (MISSING, records - filled),
            ):
                self._emit(
                    rule["dataset"], table, "RECORD_N", cross_variable=column, cross_category=category,
                    number=number, **shared,
                )  # fmt: skip
            for category, alias in ((str(rule["value"]), "R_WITH"), ("U", "R_WITHOUT")):
                self._emit(
                    rule["group_dataset"], table, "DISTINCT_ENCID_N", cross_variable=rule["group_variable"],
                    cross_category=category, number=row[alias] or 0, **shared,
                )  # fmt: skip

    def _tokens(self, table: str, block: dict[str, Any], base: Any) -> None:
        """Emit valid and distinct values of every hash-token column."""
        rule = block.get("tokens")
        if not rule:
            return
        fn = self.fn
        columns = [
            str(c).upper()
            for c in self.frames[table].columns
            if str(c).upper().startswith(rule["prefix"]) and str(c).upper() not in rule["exclude"]
        ]
        if not columns:
            return
        frame = self._clean(table, columns, {})
        aggregates: list[Any] = [fn.sum(fn.lit(1)).alias("R_N")]
        for i, column in enumerate(columns):
            value = fn.col(column)
            valid = (
                value.isNotNull()
                & (fn.length(value) >= fn.lit(int(rule["min_length"])))
                & ~value.startswith(str(rule["error_prefix"]))
            )
            aggregates += [
                self._sum(value.isNull()).alias(f"NU{i}"),
                self._sum(valid).alias(f"VA{i}"),
                fn.countDistinct(fn.when(valid, value)).alias(f"DI{i}"),
            ]
        names = ["R_N", *(f"{p}{i}" for i in range(len(columns)) for p in ("NU", "VA", "DI"))]
        rows = self._fetch(frame.agg(*aggregates), names)
        found = {n: float(rows[0][n] or 0) if rows else 0.0 for n in names}
        dataset = f"{block['prefix']}_L3_N"
        for i, column in enumerate(columns):
            valid_n, distinct = found[f"VA{i}"], found[f"DI{i}"]
            numbers = {
                "ALL_N": found["R_N"] - found[f"NU{i}"],
                "NULL_N": found[f"NU{i}"],
                "VALID_N": valid_n,
                "VALID_DISTINCT_N": distinct,
            }
            for statistic, number in numbers.items():
                self._emit(dataset, table, statistic, variable=column, number=number)
            if valid_n:
                self._emit(
                    dataset,
                    table,
                    "VALID_DISTINCT_N_PCT",
                    variable=column,
                    number=distinct / valid_n * 100,
                )
