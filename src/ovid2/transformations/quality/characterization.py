"""The characterization table: the aggregate numbers behind the EDC checks.

A :class:`Characterization` is a list of :class:`CharacterizationRow` in the
long shape the PCORnet Data Curation query package writes (one statistic per
row, addressed by dataset, table, variable and category), plus a few lookups.
The checks read it, the runner writes it as the ``dcq_characterization``
table, and the health report carries it for the EDC report source.

This module is pure Python: no engine, no I/O beyond the packaged spec.
:mod:`ovid2.transformations.quality.characterize` computes the rows.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_RESOURCES = Path(__file__).resolve().parents[2] / "resources"
_SPEC_DIR = _RESOURCES / "health" / "characterization"

#: Category labels of the PCORnet query package.
MISSING = "NULL or missing"
OUTSIDE = "Values outside of CDM specifications"
#: Ovid2's own label for "a value was given" (the query package lists every value).
POPULATED = "Populated"

#: Datasets that count the values, blanks and distinct values of each id.
ID_DATASET_SUFFIX = "_L3_N"

#: The characterization the EDC checks read unless a package names another.
DEFAULT_SPEC = "dcq_v7_03"

#: Name of the durable table.
TABLE_NAME = "dcq_characterization"

#: ``(column, portable type)`` of the durable table.
SCHEMA: list[tuple[str, str]] = [
    ("RUN_ID", "string"),
    ("DC_NAME", "string"),
    ("TABLE_NAME", "string"),
    ("VARIABLE", "string"),
    ("CROSS_VARIABLE", "string"),
    ("CATEGORY", "string"),
    ("CROSS_CATEGORY", "string"),
    ("CROSS_VARIABLE2", "string"),
    ("CROSS_CATEGORY2", "string"),
    ("STATISTIC", "string"),
    ("RESULTC", "string"),
    ("RESULTN", "double"),
]


@dataclass(frozen=True, slots=True)
class CharacterizationRow:
    """One statistic of one dataset."""

    dataset: str
    table: str
    statistic: str
    variable: str = ""
    cross_variable: str = ""
    category: str = ""
    cross_category: str = ""
    cross_variable2: str = ""
    cross_category2: str = ""
    text: str | None = None
    number: float | None = None

    def as_table_row(self, run_id: str) -> tuple[Any, ...]:
        """Return the row in :data:`SCHEMA` order (blank text is NULL)."""
        return (
            run_id,
            self.dataset,
            self.table or None,
            self.variable or None,
            self.cross_variable or None,
            self.category or None,
            self.cross_category or None,
            self.cross_variable2 or None,
            self.cross_category2 or None,
            self.statistic,
            self.text if self.text is not None else _number_text(self.number),
            self.number,
        )

    def as_list(self) -> list[Any]:
        """Return the compact form kept in the JSON report."""
        return [
            self.dataset,
            self.table,
            self.variable,
            self.cross_variable,
            self.category,
            self.cross_category,
            self.cross_variable2,
            self.cross_category2,
            self.statistic,
            self.text,
            self.number,
        ]

    @classmethod
    def from_mapping(cls, raw: dict[str, Any]) -> CharacterizationRow:
        """Build a row from a :data:`SCHEMA`-keyed mapping (upper-case keys)."""

        def _text(name: str) -> str:
            value = raw.get(name)
            return "" if value is None else str(value).strip()

        number = raw.get("RESULTN")
        try:
            parsed = None if number is None or str(number).strip() == "" else float(number)
        except (TypeError, ValueError):
            parsed = None
        if parsed is not None and parsed != parsed:  # NaN
            parsed = None
        text = _text("RESULTC") or None
        return cls(
            dataset=_text("DC_NAME"),
            table=_text("TABLE_NAME"),
            variable=_text("VARIABLE"),
            cross_variable=_text("CROSS_VARIABLE"),
            category=_text("CATEGORY"),
            cross_category=_text("CROSS_CATEGORY"),
            cross_variable2=_text("CROSS_VARIABLE2"),
            cross_category2=_text("CROSS_CATEGORY2"),
            statistic=_text("STATISTIC"),
            # The table repeats every number as text (as the SAS output does).
            text=None if parsed is not None and text == _number_text(parsed) else text,
            number=parsed,
        )


def _number_text(number: float | None) -> str | None:
    if number is None:
        return None
    return str(int(number)) if number == int(number) else repr(number)


@dataclass
class Characterization:
    """Characterization rows with lookups.

    Attributes:
        rows: Every computed row.
        as_of: The query date (lookback and "Month -0" follow it).
        spec_id: The characterization spec the rows were computed from.
        tables: Upper-case tables that were characterized.
        complete: Whether every table of the spec was characterized (an EDC
            report needs all of them; a single check does not).
    """

    rows: list[CharacterizationRow] = field(default_factory=list)
    as_of: date | None = None
    spec_id: str = ""
    tables: set[str] = field(default_factory=set)
    complete: bool = False
    _index: dict[str, list[CharacterizationRow]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        rows, self.rows = self.rows, []
        self.extend(rows)

    def extend(self, rows: Iterable[CharacterizationRow]) -> None:
        """Add ``rows``."""
        for row in rows:
            self.rows.append(row)
            self._index.setdefault(row.dataset, []).append(row)

    def truncate(self, length: int) -> None:
        """Keep only the first ``length`` rows."""
        kept = self.rows[:length]
        self.rows.clear()
        self._index.clear()
        self.extend(kept)

    def select(self, dataset: str, **match: str) -> Iterator[CharacterizationRow]:
        """Yield the rows of ``dataset`` whose attributes equal ``match``."""
        for row in self._index.get(dataset, ()):
            if all(getattr(row, name) == value for name, value in match.items()):
                yield row

    def has(self, dataset: str) -> bool:
        """Return whether ``dataset`` has any row."""
        return bool(self._index.get(dataset))

    def number(self, dataset: str, statistic: str, **match: str) -> float | None:
        """Return the sum of the matching numbers, or ``None`` when no row matches."""
        found = [
            r.number
            for r in self.select(dataset, statistic=statistic, **match)
            if r.number is not None
        ]
        return sum(found) if found else None

    def text(self, dataset: str, statistic: str, **match: str) -> str:
        """Return the text of the one matching row (blank when there is none)."""
        for row in self.select(dataset, statistic=statistic, **match):
            return row.text or ""
        return ""

    def identifier(self, table: str, variable: str, statistic: str) -> float | None:
        """Return one number of an id column (``<prefix>_L3_N`` datasets)."""
        for dataset in self._index:
            if dataset.endswith(ID_DATASET_SUFFIX):
                found = self.number(dataset, statistic, table=table, variable=variable)
                if found is not None:
                    return found
        return None

    @property
    def datamart_id(self) -> str | None:
        """The DataMart id in the harvest table (``None`` when blank)."""
        spec = load_spec(self.spec_id if self.spec_id in spec_names() else DEFAULT_SPEC)
        column = str(spec["harvest"]["datamart"])
        return self.text("XTBL_L3_METADATA", "VALUE", variable=column) or None

    @property
    def refresh_max(self) -> date | None:
        """The latest refresh date of the source, when it records one."""
        text = self.text("XTBL_L3_METADATA", "VALUE", variable="REFRESH_MAX")
        try:
            return date.fromisoformat(text[:10]) if text else None
        except ValueError:
            return None

    def records(self, table: str, variable: str) -> float | None:
        """Return the characterized records of ``table`` (values plus blanks of an id)."""
        given = self.identifier(table, variable, "ALL_N")
        missing = self.identifier(table, variable, "NULL_N")
        return None if given is None and missing is None else (given or 0.0) + (missing or 0.0)

    def missing(
        self,
        table: str,
        variable: str,
        *,
        flavours: Iterable[str] = (),
        within: Iterable[str] = (),
    ) -> tuple[float, float, str] | None:
        """Return ``(missing records, all records, dataset)`` of one field.

        Args:
            table: CDM table.
            variable: Field.
            flavours: Coded values that count as missing besides a blank.
            within: Only the records whose split column (encounter type) has
                one of these values.
        """
        blank = {MISSING, *flavours}
        scope = set(within)
        if not scope:
            for dataset in ("XTBL_L3_DATES", "XTBL_L3_TIMES"):
                found = self._empty(dataset, table, variable, "NMISS", "N")
                if found:
                    return found
        name, value = ("cross_variable", "cross_category") if scope else ("variable", "category")
        totals: dict[str, list[float]] = {}
        for row in self.rows:
            if row.table != table or row.statistic != "RECORD_N" or getattr(row, name) != variable:
                continue
            if row.category not in scope if scope else (row.cross_variable or not row.category):
                continue
            if "=" in row.category:  # the records of a subset, not a value
                continue
            tally = totals.setdefault(row.dataset, [0.0, 0.0])
            tally[1] += row.number or 0.0
            if getattr(row, value) in blank:
                tally[0] += row.number or 0.0
        for dataset, (empty, every) in totals.items():
            return empty, every, dataset
        if scope:
            return None
        for dataset in self._index:
            if dataset.endswith(ID_DATASET_SUFFIX):
                found = self._empty(dataset, table, variable, "NULL_N", "ALL_N")
                if found:
                    return found
        return None

    def _empty(
        self, dataset: str, table: str, variable: str, empty: str, given: str
    ) -> tuple[float, float, str] | None:
        """Return the result of :meth:`missing` from two statistics of one row."""
        without = self.number(dataset, empty, table=table, variable=variable)
        if without is None:
            return None
        filled = self.number(dataset, given, table=table, variable=variable) or 0.0
        return without, without + filled, dataset

    def as_report_dict(self) -> dict[str, Any]:
        """Return the JSON block embedded in the health report."""
        return {
            "spec": self.spec_id,
            "as_of": self.as_of.isoformat() if self.as_of else None,
            "complete": self.complete,
            "columns": [name for name, _type in SCHEMA[1:]],
            "rows": [row.as_list() for row in self.rows],
        }

    @classmethod
    def from_report_dict(cls, raw: dict[str, Any]) -> Characterization:
        """Rebuild a characterization from :meth:`as_report_dict`."""
        names = [str(c) for c in raw.get("columns") or []]
        rows = [
            CharacterizationRow.from_mapping(dict(zip(names, values, strict=False)))
            for values in raw.get("rows") or []
        ]
        as_of = raw.get("as_of")
        return cls(
            rows=rows,
            as_of=date.fromisoformat(str(as_of)) if as_of else None,
            spec_id=str(raw.get("spec") or ""),
            complete=bool(raw.get("complete")),
        )


def spec_names() -> list[str]:
    """Return the ids of the packaged characterization specs."""
    return sorted(p.stem for p in _SPEC_DIR.glob("*.yaml"))


@lru_cache(maxsize=4)
def load_spec(name: str) -> dict[str, Any]:
    """Return the packaged characterization spec ``name``.

    Raises:
        ValueError: When there is no such spec.
    """
    path = _SPEC_DIR / f"{name}.yaml"
    if name not in spec_names():
        raise ValueError(f"unknown characterization {name!r}; known: {', '.join(spec_names())}")
    loaded: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded


def resource_path(relative: str) -> Path:
    """Return the path of a packaged reference file named in a spec."""
    return _RESOURCES / relative


def support_tables(spec: dict[str, Any]) -> list[str]:
    """Return the tables every other table is compared with."""
    who = spec["patient"]
    return [
        str(name)
        for name in (
            spec["harvest"]["table"],
            who["table"],
            who["death_table"],
            spec["encounter"]["table"],
            spec["provider"]["table"],
        )
    ]


def cohort_tables(spec: dict[str, Any]) -> list[str]:
    """Return the tables the patient pools are drawn from."""
    return sorted({str(flag["table"]) for flag in spec["cohorts"]["flags"].values()})


__all__ = [
    "DEFAULT_SPEC",
    "MISSING",
    "OUTSIDE",
    "POPULATED",
    "SCHEMA",
    "TABLE_NAME",
    "Characterization",
    "CharacterizationRow",
    "cohort_tables",
    "load_spec",
    "resource_path",
    "spec_names",
    "support_tables",
]
