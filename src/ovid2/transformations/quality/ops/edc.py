"""Operators of the PCORnet EDC checks (``edc_*``).

These operators read no table. They look numbers up in the characterization
(:meth:`~ovid2.transformations.quality.ops.OpContext.facts`), the same
numbers the EDC report prints, so a check and its report table can never
disagree. What to look up is data: every dataset, table and field name is in
the check's YAML.

Terms
-----

A *term* names characterization rows and stands for the sum of their
numbers. Its keys are short because specs hold hundreds of them:

``d`` dataset, ``t`` table, ``s`` statistic (default ``RECORD_N``), ``v``
variable, ``c`` category, ``cv`` cross variable, ``x`` cross category,
``not_c`` categories to leave out, ``owner`` keep the rows of tables named
"<owner> and …". ``t``, ``v``, ``c`` and ``x`` take one value or a list. A
list of terms adds up; ``minus`` holds a term to subtract.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ovid2.transformations.quality.characterization import (
    OUTSIDE,
    Characterization,
    CharacterizationRow,
)
from ovid2.transformations.quality.characterize import REQUIRES, add_months
from ovid2.transformations.quality.ops import OpContext, _mk, operator
from ovid2.transformations.quality.results import CheckNotApplicable, MetricRow

if TYPE_CHECKING:
    from ovid2.transformations.quality.registry import CheckSpec

_FIELDS = {
    "t": "table",
    "s": "statistic",
    "v": "variable",
    "c": "category",
    "cv": "cross_variable",
    "x": "cross_category",
}
_THRESHOLD = re.compile(r"_(gt|ge|lt|le)$")
_PAIR = " and "
#: ``TABLE_NAME`` of the numbers that belong to several tables at once.
CROSS_TABLE = "XTBL"


# --------------------------------------------------------------------------- #
# Terms and thresholds                                                         #
# --------------------------------------------------------------------------- #


def _as_list(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


def _matching(facts: Characterization, term: dict[str, Any]) -> Iterator[CharacterizationRow]:
    """Yield the rows one term names."""
    wanted = {attr: set(_as_list(term[key])) for key, attr in _FIELDS.items() if key in term}
    wanted.setdefault("statistic", {"RECORD_N"})
    left_out = set(_as_list(term.get("not_c", [])))
    owner = f"{term['owner']}{_PAIR}" if term.get("owner") else ""
    for row in facts.select(str(term["d"])) if "d" in term else facts.rows:
        if row.category in left_out or not row.table.startswith(owner):
            continue
        if all(getattr(row, attr) in values for attr, values in wanted.items()):
            yield row


def _value(facts: Characterization, term: Any) -> float | None:
    """Return the value of a term (``None`` when no row has a number)."""
    terms = term if isinstance(term, list) else [term]
    found = [r.number for t in terms for r in _matching(facts, t) if r.number is not None]
    if not found:
        return None
    total = sum(found)
    for t in terms:
        if t.get("minus"):
            total -= _value(facts, t["minus"]) or 0.0
    return total


@dataclass(frozen=True)
class _Limit:
    """The threshold of a check: ``<anything>_<gt|ge|lt|le>: number``."""

    op: str
    value: float

    @classmethod
    def of(cls, spec: CheckSpec) -> _Limit:
        for name, value in spec.thresholds.items():
            match = _THRESHOLD.search(str(name))
            if match:
                return cls(match[1], float(value))
        raise ValueError(f"check {spec.id}: no threshold named *_gt, *_ge, *_lt or *_le")

    def breached(self, value: float) -> bool:
        return {
            "gt": value > self.value,
            "ge": value >= self.value,
            "lt": value < self.value,
            "le": value <= self.value,
        }[self.op]

    @property
    def wants_more(self) -> bool:
        """Whether a low value is the problem (so nothing at all is one too)."""
        return self.op in ("lt", "le")


def _round(value: float, decimals: int) -> float:
    """Round half away from zero, as the official report prints it."""
    factor = 10.0**decimals
    return math.floor(abs(value) * factor + 0.5) / factor * (1 if value >= 0 else -1)


def _ratio_row(
    spec: CheckSpec,
    *,
    table: str | None,
    of: float,
    over: float | None,
    limit: _Limit | None,
    details: dict[str, Any],
) -> MetricRow:
    """Build the metric row of one numerator and denominator.

    ``over=None`` compares the count itself. A denominator of zero cannot be
    judged, so it is never an exception; a numerator of zero is one wherever
    a low value is.
    """
    params = spec.params
    percent, decimals = (
        bool(params.get("percent", over is not None)),
        int(params.get("decimals", 2)),
    )
    value: float | None = of
    if over is not None:
        value = _round(of / over * (100.0 if percent else 1.0), decimals) if over else None
        if value is not None and params.get("complement"):
            value = _round(100.0 - value, decimals)
    breached = (
        limit is not None
        and value is not None
        and (limit.breached(value) or (limit.wants_more and of == 0))
    )
    return _mk(
        spec,
        source_table=table,
        metric=spec.metrics[0],
        value_num=value,
        threshold_num=limit.value if limit is not None else None,
        exception_flag=breached,
        details={"numerator": of, **({"denominator": over} if over is not None else {}), **details},
    )


def _described(item: dict[str, Any]) -> dict[str, Any]:
    """Return the item's own labels (field, category, part) for ``details``."""
    return {k: item[k] for k in ("field", "category", "part", "source") if item.get(k)}


# --------------------------------------------------------------------------- #
# Operators                                                                    #
# --------------------------------------------------------------------------- #


@operator("edc_ratio", requires=REQUIRES)
def _edc_ratio(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Compare counts, or shares of counts, with a threshold.

    Params:
        items: ``{table, of: term, over: term?, field?, category?, part?,
            threshold?, watch?}``. ``over`` makes it a share. ``watch: false``
            reports the number without judging it.
        each: Instead of ``items``: ``{rows: term, over?: {s: STATISTIC} |
            {ids: ID_COLUMN} | term}`` — one metric per matching row, over
            another statistic of the same row, the distinct ids of its
            table, or one number for all rows.
        percent, decimals: How the share is scaled and rounded (100, 2).
        complement: Judge ``100 - share``.
        reference: Name of the packaged reference the numbers need.
    """
    facts = ctx.facts(spec)
    limit = _Limit.of(spec)
    rows: list[MetricRow] = []
    for item in spec.params.get("items", []):
        of, over = _value(facts, item["of"]), None
        if "over" in item:
            over = _value(facts, item["over"])
            if over is None:
                continue
        elif of is None:
            continue
        own = _Limit(limit.op, float(item["threshold"])) if "threshold" in item else limit
        rows.append(
            _ratio_row(
                spec,
                table=item.get("table"),
                of=of or 0.0,
                over=over,
                limit=own if item.get("watch", True) else None,
                details=_described(item),
            )
        )
    each: dict[str, Any] = spec.params.get("each") or {}
    for row in _matching(facts, each["rows"]) if each else ():
        over = _value_beside(facts, row, each["over"]) if "over" in each else None
        if row.number is None or ("over" in each and over is None):
            continue
        rows.append(
            _ratio_row(
                spec,
                table=_table_of(row),
                of=row.number,
                over=over,
                limit=limit,
                details={
                    "field": row.variable,
                    **({"category": row.category} if row.category else {}),
                    **({"pair": row.table} if _PAIR in row.table else {}),
                    "source": row.dataset,
                },
            )
        )
    if not rows and spec.params.get("reference"):
        raise CheckNotApplicable(
            f"{spec.params['reference']} reference not installed, or no such codes"
        )
    return rows


def _table_of(row: CharacterizationRow) -> str | None:
    """Return the table a row counts (``None`` for the cross-table datasets)."""
    if row.table == CROSS_TABLE:
        return None
    return row.table.partition(_PAIR)[2] or row.table


def _value_beside(
    facts: Characterization, row: CharacterizationRow, over: dict[str, Any]
) -> float | None:
    """Return the denominator that belongs to one numerator row."""
    if "d" in over:
        return _value(facts, over)
    if "ids" in over:
        table = row.table.partition(_PAIR)[2] or row.table
        return facts.identifier(table, str(over["ids"]), "DISTINCT_N")
    return _value(
        facts,
        {"d": row.dataset, "t": row.table, "v": row.variable, "c": row.category, "s": over["s"]},
    )


@operator("edc_missing", requires=REQUIRES)
def _edc_missing(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Count the records whose field is blank (or NI / UN / OT).

    Params:
        flavours: Coded values that count as missing (none by default).
        items: ``{table, fields: [name | {field, only_blank?, within?: [enc
            types], watch?, source?}], records?: ID}``. ``records`` names the
            id whose record count is the denominator.
        watch: Fields to judge, as ``TABLE.FIELD`` (all when absent).
    """
    facts = ctx.facts(spec)
    limit = _Limit.of(spec)
    params = spec.params
    flavours, watched = params.get("flavours", []), params.get("watch")
    rows: list[MetricRow] = []
    for item in params["items"]:
        table = str(item["table"])
        records = facts.records(table, str(item["records"])) if item.get("records") else None
        for entry in item["fields"]:
            field = {"field": entry} if isinstance(entry, str) else entry
            name = str(field["field"])
            found = facts.missing(
                table,
                name,
                flavours=() if field.get("only_blank") else flavours,
                within=field.get("within", ()),
            )
            if found is None:
                if not field.get("source") or table not in facts.tables:
                    continue
                found = (0.0, 0.0, str(field["source"]))  # none of the records apply
            empty, every, dataset = found
            over = records if records is not None and not field.get("within") else every
            judged = watched is None or f"{table}.{name}" in watched
            rows.append(
                _ratio_row(
                    spec,
                    table=table,
                    of=empty,
                    over=over if params.get("percent", True) else None,
                    limit=limit if judged else None,
                    details={
                        "field": name,
                        "source": field.get("source", dataset),
                        **({"part": item["part"]} if item.get("part") else {}),
                        **({} if params.get("percent", True) else {"denominator": over}),
                    },
                )
            )
    return rows


@operator("edc_refresh_dates", requires=REQUIRES)
def _edc_refresh_dates(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Every populated table has a refresh date in the harvest table."""
    facts = ctx.facts(spec)
    exempt = set(spec.params.get("exclude", []))
    rows: list[MetricRow] = []
    for table in spec.source_tables:
        records = facts.number("DATAMART_ALL", "RECORD_N", table=table)
        if not records or table in exempt:
            continue
        day = facts.text("XTBL_L3_REFRESH_DATE", "REFRESH_DATE", table=table)
        rows.append(
            _mk(
                spec,
                source_table=table,
                metric=spec.metrics[0],
                value_num=0.0 if day else 1.0,
                value_str=day or None,
                exception_flag=not day,
                details={"records": records},
            )
        )
    return rows


@operator("edc_structure", requires=REQUIRES)
def _edc_structure(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Compare the columns of each table with the CDM.

    Params:
        problem: ``ABSENT`` (a CDM field the table lacks) or ``MISTYPED``.
        not_assessed: A reason; the check is then reported as not applicable.
    """
    params = spec.params
    if params.get("not_assessed"):
        raise CheckNotApplicable(str(params["not_assessed"]))
    facts = ctx.facts(spec)
    problem = str(params["problem"])
    typed = [r for r in facts.select("DATAMART_STRUCTURE", statistic="TYPED") if r.number]
    if problem == "MISTYPED" and not typed:
        raise CheckNotApplicable(
            "the storage keeps every column as text, so types cannot be judged"
        )
    rows: list[MetricRow] = []
    for total in facts.select("DATAMART_STRUCTURE", statistic="FIELD_N"):
        found = list(facts.select("DATAMART_STRUCTURE", statistic=problem, table=total.table))
        rows.append(
            _mk(
                spec,
                source_table=total.table,
                metric=spec.metrics[0],
                value_num=float(len(found)),
                threshold_num=0.0,
                exception_flag=bool(found),
                details={
                    "fields": total.number,
                    **({"names": sorted(r.variable for r in found)} if found else {}),
                },
            )
        )
    return rows


@operator("edc_recent_month", requires=REQUIRES)
def _edc_recent_month(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Compare one recent month with the average of an earlier year.

    Params:
        month: How many months before the query month is judged.
        baseline: ``[first, last]`` months before the query month.
        items: ``{table, of: term, by: c | x}``; ``by`` says which key of the
            rows holds the month.
    """
    facts = ctx.facts(spec)
    limit = _Limit.of(spec)
    first, last = (int(m) for m in spec.params["baseline"])
    back = int(spec.params["month"])
    rows: list[MetricRow] = []
    for item in spec.params["items"]:
        months = monthly(facts, item["of"], str(item["by"]))
        if not months:
            continue
        average = sum(months.get(_label(facts, m), 0.0) for m in range(first, last + 1)) / (
            last - first + 1
        )
        recent = months.get(_label(facts, back), 0.0)
        share = recent / average * 100.0 if average else None
        rows.append(
            _mk(
                spec,
                source_table=item["table"],
                metric=spec.metrics[0],
                value_num=None if share is None else _round(share, 1),
                threshold_num=limit.value,
                exception_flag=recent == 0 or (share is not None and limit.breached(share)),
                details={
                    "month": _label(facts, back),
                    "months_back": back,
                    "numerator": recent,
                    "denominator": average,
                },
            )
        )
    return rows


def _label(facts: Characterization, back: int) -> str:
    """Return the ``YYYY_MM`` label ``back`` months before the query month."""
    if facts.as_of is None:
        raise ValueError("the characterization has no query date")
    day = add_months(facts.as_of.replace(day=1), -back)
    return f"{day.year:04d}_{day.month:02d}"


def monthly(facts: Characterization, term: Any, by: str) -> dict[str, float]:
    """Return the numbers of a term per month label."""
    out: dict[str, float] = {}
    for one in term if isinstance(term, list) else [term]:
        for row in _matching(facts, one):
            month = getattr(row, _FIELDS[by])
            if re.fullmatch(r"\d{4}_\d{2}", month):
                out[month] = out.get(month, 0.0) + (row.number or 0.0)
    return out


@operator("edc_volume", requires=REQUIRES)
def _edc_volume(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Find months whose volume falls far below the twelve months before.

    Params:
        window: Months behind each judged month (12).
        floor: Smallest average worth judging (500).
        skip_months: ``YYYY_MM`` labels left out.
        skip_recent: Months before the query month that are not judged (11).
        items: ``{table, of: term, by: c | x, category?, start: term}``;
            ``start`` names the text row holding the first usable month.
    """
    facts = ctx.facts(spec)
    limit = _Limit.of(spec)
    params = spec.params
    window, floor = int(params.get("window", 12)), float(params.get("floor", 500))
    skipped = set(params.get("skip_months", []))
    stop = _label(facts, int(params.get("skip_recent", 11)))
    rows: list[MetricRow] = []
    for item in params["items"]:
        months = monthly(facts, item["of"], str(item["by"]))
        start = next((r.text for r in _matching(facts, item["start"]) if r.text), None)
        if not months or start is None:
            continue
        outliers = 0
        for label, records, average, deviation in _moving(months, window):
            if label <= start or label >= stop or label in skipped:
                continue
            if average < floor or deviation <= 0:
                continue
            score = (records - average) / deviation
            if records != 0 and not limit.breached(score):
                continue
            outliers += 1
            rows.append(
                _mk(
                    spec,
                    source_table=item["table"],
                    metric=spec.metrics[0],
                    value_num=_round(score, 1),
                    value_str=label,
                    threshold_num=limit.value,
                    exception_flag=True,
                    details={
                        **_described(item),
                        "month": label,
                        "numerator": records,
                        "average": average,
                        "deviation": deviation,
                        "from": start,
                        "to": stop,
                    },
                )
            )
        if not outliers:
            rows.append(
                _mk(
                    spec,
                    source_table=item["table"],
                    metric="MONTHS_JUDGED",
                    value_num=float(sum(1 for m in months if start < m < stop)),
                    details={**_described(item), "from": start, "to": stop},
                )
            )
    return rows


def _moving(months: dict[str, float], window: int) -> Iterable[tuple[str, float, float, float]]:
    """Yield ``(month, records, average, deviation)`` over the months before it."""
    if not months:
        return
    labels = [min(months)]
    while labels[-1] < max(months):
        year, month = (int(p) for p in labels[-1].split("_"))
        labels.append(f"{year + month // 12:04d}_{month % 12 + 1:02d}")
    series = [months.get(label, 0.0) for label in labels]
    for i, label in enumerate(labels):
        before = series[max(0, i - window) : i]
        if len(before) < 2:
            continue
        average = sum(before) / len(before)
        deviation = math.sqrt(sum((n - average) ** 2 for n in before) / (len(before) - 1))
        yield label, series[i], average, deviation


@operator("edc_change", requires=REQUIRES)
def _edc_change(ctx: OpContext, spec: CheckSpec) -> list[MetricRow]:
    """Compare counts with the previous refresh.

    Params:
        items: ``{table, category?, part?, measures: {NAME: term}, watch?}``.
            Each measure gives one ``<NAME>_CHANGE_PCT`` metric.
    """
    before = ctx.prior_facts(spec)
    if before is None:
        raise CheckNotApplicable("no previous refresh to compare with")
    facts = ctx.facts(spec)
    limit = _Limit.of(spec)
    rows: list[MetricRow] = []
    for item in spec.params["items"]:
        for name, term in item["measures"].items():
            now, then = _value(facts, term), _value(before, term)
            if now is None and then is None:
                continue
            now, then = now or 0.0, then or 0.0
            change = (now - then) / then * 100.0 if then else None
            rows.append(
                _mk(
                    spec,
                    source_table=item["table"],
                    metric=f"{name}_CHANGE_PCT",
                    value_num=None if change is None else _round(change, 1),
                    threshold_num=limit.value,
                    exception_flag=bool(
                        item.get("watch", True) and change is not None and limit.breached(change)
                    ),
                    details={**_described(item), "current": now, "previous": then},
                )
            )
    return rows


__all__ = ["OUTSIDE", "monthly"]
