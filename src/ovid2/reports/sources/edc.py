"""Report-source adapter: the PCORnet EDC report.

Reads the characterization and the check results a ``dq_checks`` run saves in
its health report, and lays them out as the tables and charts of the EDC
report: one dataset per table or chart, in reading order and with its labels.

What each table shows is data (``resources/reports/reference/edc_v7_03.yaml``);
this module only knows the *shapes*: a list of counts with a share, one row per
encounter type, months against a benchmark, and so on. A dataset without rows
belongs to a table the run has nothing for, and its section is left out.

Every number is a count over whole tables; no column carries source values.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from importlib import resources
from typing import Any

import yaml

from ovid2.reports.sources import SourceError, column, dataset, make_source

__all__ = ["build", "network_results", "reference"]

_RES = "ovid2.resources.reports"
_Row = dict[str, Any]
_NOT_RUN = {"not_applicable": "Not run", "skipped": "Not run", "error": "Error"}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
#: Months drawn in a five-year chart: the last one and the 60 before it.
_FIVE_YEARS = 61


def _load(name: str) -> dict[str, Any] | None:
    path = resources.files(_RES).joinpath("reference", name)
    if not path.is_file():
        return None
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc if isinstance(doc, dict) else None


@lru_cache(maxsize=1)
def reference() -> dict[str, Any]:
    """Return what the report shows, table by table."""
    doc = _load("edc_v7_03.yaml")
    if doc is None:
        raise SourceError("the EDC report reference is missing")
    return doc


@lru_cache(maxsize=1)
def network_results() -> dict[str, Any]:
    """Return the network-wide exception rates, or nothing where not shipped."""
    return _load("edc_network_v7_03.yaml") or {}


# --------------------------------------------------------------- arithmetic


def _ratio(numerator: float | None, denominator: float | None, scale: float = 1.0) -> float | None:
    if numerator is None or not denominator:
        return None
    return numerator / denominator * scale


def _pct(numerator: float | None, denominator: float | None) -> float | None:
    return _ratio(numerator, denominator, 100.0)


def _shift(month: str, by: int) -> str:
    """Return the ``YYYY_MM`` label ``by`` months later."""
    year, number = (int(p) for p in month.split("_"))
    total = year * 12 + number - 1 + by
    return f"{total // 12:04d}_{total % 12 + 1:02d}"


def _window(last: str, months: int) -> list[str]:
    return [_shift(last, -back) for back in range(months - 1, -1, -1)]


def _series_title(spec: Mapping[str, Any]) -> str:
    """Return what the lines of a chart stand for: its legend's title."""
    shared = {"encounter_types": "Encounter type"}
    return str(spec.get("series_title") or shared.get(str(spec.get("types")), "Records"))


def _first_day(month: str) -> str:
    return month.replace("_", "-") + "-01"


def _month_name(month: str | None) -> str | None:
    """``1943_08`` as ``1943_Aug``."""
    if not month or "_" not in month:
        return month
    year, number = month.split("_")
    return f"{year}_{_MONTHS[int(number) - 1]}"


def _deviation(values: Sequence[float]) -> tuple[float, float] | None:
    """Return ``(mean, sample standard deviation)``."""
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


# --------------------------------------------------------------- the inputs

_KEYS = {
    "t": "TABLE_NAME",
    "v": "VARIABLE",
    "cv": "CROSS_VARIABLE",
    "c": "CATEGORY",
    "x": "CROSS_CATEGORY",
    "x2": "CROSS_CATEGORY2",
}


class _Facts:
    """The characterization rows, looked up by dataset."""

    def __init__(self, doc: Mapping[str, Any]) -> None:
        names = [str(n) for n in doc["columns"]]
        self._rows: dict[str, list[_Row]] = defaultdict(list)
        for row in doc["rows"]:
            record = dict(zip(names, row, strict=True))
            self._rows[str(record["DC_NAME"])].append(record)

    def has(self, name: str) -> bool:
        """Return whether the run characterized this dataset at all."""
        return bool(self._rows.get(name))

    def rows(self, term: Mapping[str, Any]) -> Iterable[_Row]:
        """Yield the rows a term names."""
        wanted = {
            _KEYS[k]: {str(v) for v in (value if isinstance(value, list) else [value])}
            for k, value in term.items()
            if k in _KEYS
        }
        stat = term.get("s", "RECORD_N")
        stats = set(stat) if isinstance(stat, list) else {stat}
        for row in self._rows.get(str(term["d"]), ()):
            if row["STATISTIC"] in stats and all(
                str(row[k] or "") in values for k, values in wanted.items()
            ):
                yield row

    def number(self, term: Mapping[str, Any]) -> float | None:
        """Return the sum of a term; ``None`` for a mean or a median not there."""
        values = [r["RESULTN"] for r in self.rows(term) if r["RESULTN"] is not None]
        if not values and term.get("s") in ("MEAN", "MEDIAN"):
            return None
        return float(sum(values))

    def text(self, term: Mapping[str, Any]) -> str | None:
        """Return the text of the first row a term names."""
        for row in self.rows(term):
            if row["RESULTC"] not in (None, ""):
                return str(row["RESULTC"])
            if row["RESULTN"] is not None:
                return f"{row['RESULTN']:g}"
        return None

    def months(self, term: Mapping[str, Any], by: str) -> dict[str, float]:
        """Return records per ``YYYY_MM``; ``by`` says which key holds the month."""
        out: dict[str, float] = defaultdict(float)
        for row in self.rows(term):
            month = str(row[_KEYS[by]] or "")
            if len(month) == 7 and month[4] == "_" and row["RESULTN"] is not None:
                out[month] += float(row["RESULTN"])
        return dict(out)


class _Checks:
    """The check results, looked up by check number."""

    def __init__(self, report: Mapping[str, Any], required: Iterable[str]) -> None:
        self._checks = {str(c.get("id")): c for c in report.get("checks") or []}
        self._required = set(required)

    def get(self, check: str) -> Mapping[str, Any]:
        return self._checks.get(check) or {}

    def ran(self, check: str) -> bool:
        return self.get(check).get("status") in ("passed", "exception")

    def colour(self, check: str) -> str:
        """Return the highlight of an exception to this check."""
        return "required" if check in self._required else "investigative"

    def metrics(self, check: str) -> list[_Row]:
        """Return the metrics with their details beside them."""
        return [
            {**(m.get("details") or {}), "table": m.get("source_table") or "", **m}
            for m in self.get(check).get("metrics") or []
        ]

    def flag(self, check: str | None, **match: Any) -> str | None:
        """Return the highlight when a metric like this is an exception."""
        if not check:
            return None
        for m in self.metrics(check):
            if m.get("exception_flag") and all(m.get(k) == v for k, v in match.items()):
                return self.colour(check)
        return None


# ------------------------------------------------------------ the datasets


def _text(name: str, title: str) -> _Row:
    return column(name, "text", title)


def _count(name: str, title: str) -> _Row:
    return column(name, "quantitative", title, is_count=True)


def _number(name: str, title: str, of: str | None = None) -> _Row:
    return column(name, "quantitative", title, derived_from=of)


_LEVEL = column("level", "quantitative", "Indent")
_FLAG = column("flag", "nominal", "Highlight")


class _Report:
    """Builds the datasets of one report."""

    def __init__(self, report: Mapping[str, Any]) -> None:
        self.report = report
        self.ref = reference()
        self.facts = _Facts(report["characterization"])
        self.checks = _Checks(report, self.ref["checks"]["required"])
        self.types: dict[str, str] = self.ref["labels"]["encounter_types"]
        self.missing: list[str] = self.ref["labels"]["missing"]
        self.as_of = str(report["characterization"].get("as_of") or report["generated_at"])[:10]
        refresh = str(report.get("refresh_date") or self.as_of)
        self.refresh = refresh[:10]
        self.last_month = self.refresh[:7].replace("-", "_")
        self.query_month = self.as_of[:7].replace("-", "_")

    # -- front matter --------------------------------------------------------

    def contents(self) -> _Row:
        rows = [
            {
                "section": part["section"] if i == 0 else "",
                "table": item[0],
                "description": item[1],
                "checks": item[2],
            }
            for part in self.ref["contents"]
            for i, item in enumerate(part["items"])
        ]
        columns = [
            _text("section", "Section"),
            _text("table", "Table"),
            _text("description", "Table Description"),
            _text("checks", "Data Check(s)"),
        ]
        return dataset("Table of contents", columns, rows)

    def _outcome(self, check: str, part: str | None) -> tuple[str, bool]:
        found = self.checks.get(check)
        status = str(found.get("status") or "not_applicable")
        if status in _NOT_RUN:
            return _NOT_RUN[status], False
        metrics = self.checks.metrics(check)
        failed = any(
            m.get("exception_flag") for m in metrics if part is None or m.get("part") == part
        )
        if part is None:
            failed = status == "exception"
        return ("Yes" if failed else "No"), failed

    def check_summary(self) -> _Row:
        spec = self.ref["checks"]
        network = network_results().get("percent") or {}
        rows = []
        for check, found in sorted(self.checks._checks.items()):
            if check[:1] not in spec["categories"]:
                continue
            parts: dict[str | None, str] = spec["parts"].get(check) or {None: ""}
            for part, words in parts.items():
                outcome, failed = self._outcome(check, part)
                rows.append(
                    {
                        "check": f"DC {check}"
                        + (f" ({m})" if (m := spec["marks"].get(check)) else ""),
                        "table": f"Table {part}" if part else found.get("edc_table") or "",
                        "description": words
                        or " ".join(str(found.get("description") or "").split()),
                        "category": spec["categories"][check[0]],
                        "type": "Required" if check in spec["required"] else "Investigative",
                        "exception": outcome,
                        "network": f"{network[check]:g}" if check in network else None,
                        "flag": self.checks.colour(check) if failed else None,
                    }
                )
        columns = [
            _text("check", "Data Check"),
            _text("table", "EDC Table"),
            _text("description", "Data Check Description"),
            _text("category", "Category"),
            _text("type", "Type"),
            column("exception", "nominal", "Exception?"),
            _text("network", "% DataMarts w/ exceptions"),
            _FLAG,
        ]
        return dataset("Data Check Exception Summary", columns, rows)

    def texts(self) -> dict[str, str]:
        """Return the run's facts, and which checks did not run."""
        facts = self.facts
        version = facts.text({"d": "XTBL_L3_METADATA", "v": "CDM_VERSION", "s": "VALUE"})
        lookback = f"{int(self.as_of[:4]) - self.ref['lookback_years']}{self.as_of[4:]}"
        lines = [
            ("DataMart", self.report.get("datamart_id")),
            ("Report Run Date", str(self.report.get("generated_at") or "")[:10]),
            ("Query Run Date", self.as_of),
            ("Maximum Table Refresh Date", self.refresh),
            ("Query Package", self.ref["package"]),
            ("Lookback Date", lookback),
            ("CDM Version", version),
        ]
        not_run = []
        for check, found in sorted(self.checks._checks.items()):
            if found.get("status") in _NOT_RUN and check[:1] in self.ref["checks"]["categories"]:
                reason = found.get("error") or found.get("skip_reason") or "no reason given"
                not_run.append(f"- **DC {check}**: {str(reason).rstrip('.')}.")
        out = {"run_facts": "\n".join(f"- **{k}:** {v}" for k, v in lines if v)}
        out["not_run"] = (
            "Data checks that were not run:\n\n" + "\n".join(not_run)
            if not_run
            else "All data checks were run."
        )
        out["network"] = str(network_results().get("note") or "")
        return out

    # -- counts with a share -------------------------------------------------

    def listed(
        self, title: str, items: Sequence[Mapping[str, Any]], names: Sequence[tuple[str, str]]
    ) -> _Row:
        """Return one row per item: its label(s), a number, a share and the source."""
        rows = []
        for item in items:
            n = self.facts.number(item["n"]) if "n" in item else None
            of = self.facts.number(item["of"]) if "of" in item else None
            pct = _pct(n, of)
            decimals = item.get("decimals", 1)
            rows.append(
                {
                    **{name: item.get(name, "") for name, _ in names},
                    "n": n,
                    "of": of,
                    "pct": pct,
                    "share": None if pct is None else f"{pct:.{decimals}f}",
                    "source": item.get("source", ""),
                    "level": item.get("level", 0),
                    "flag": self.checks.flag(item.get("check")),
                }
            )
        columns = [
            *(_text(name, words) for name, words in names),
            _count("n", "N"),
            _count("of", "Out of"),
            _number("pct", "%", "n"),
            column("share", "text", "%", derived_from="n"),
            _text("source", "Source table"),
            _LEVEL,
            _FLAG,
        ]
        return dataset(title, columns, rows)

    def records_by_table(self) -> _Row:
        facts, rows = self.facts, []
        for t in self.ref["tables"]:
            name, prefix = t["table"], t["prefix"]
            everything = facts.number({"d": "DATAMART_ALL", "t": name})
            if not everything:
                continue
            source = f"{prefix}_L3_N"
            patient = {"d": source, "v": t.get("patient", "PATID"), "s": "DISTINCT_N"}
            encounter = {"d": source, "v": "ENCOUNTERID", "s": "DISTINCT_N"}
            dates = {"d": "XTBL_L3_DATES", "t": name, "v": t.get("date")}
            refreshed = facts.text({"d": "XTBL_L3_REFRESH_DATE", "t": name, "s": "REFRESH_DATE"})
            rows.append(
                {
                    "table": name,
                    "all_records": everything,
                    "refresh_date": refreshed or "N/A",
                    "records": facts.number({"d": source, "v": t["key"], "s": ["ALL_N", "NULL_N"]}),
                    "patients": facts.number(patient) if any(facts.rows(patient)) else None,
                    "encounters": facts.number(encounter)
                    if name != "DEMOGRAPHIC" and any(facts.rows(encounter))
                    else None,
                    "field": f"{t['date']}{t.get('note', '')}" if "date" in t else None,
                    "p5": _month_name(facts.text({**dates, "s": "P5"})) if "date" in t else None,
                    "p95": _month_name(facts.text({**dates, "s": "P95"})) if "date" in t else None,
                    "source": f"{source}; XTBL_L3_DATES" if "date" in t else source,
                    "flag": self.checks.flag("1.18", table=name),
                }
            )
        columns = [
            _text("table", "Table"),
            _count("all_records", "Records"),
            _text("refresh_date", "Refresh Date"),
            _count("records", "Records"),
            _count("patients", "Patients"),
            _count("encounters", "Encounters"),
            _text("field", "Field name"),
            _text("p5", "5th Percentile"),
            _text("p95", "95th Percentile"),
            _text("source", "Source Tables"),
            _FLAG,
        ]
        return dataset("Records, refresh dates and date ranges by table", columns, rows)

    # -- one row per encounter type ------------------------------------------

    def _by_type(self) -> list[tuple[str, list[str]]]:
        """Return ``(label, encounter types)`` in reading order."""
        known = [(label, [code]) for code, label in self.types.items()]
        return [*known, (self.ref["labels"]["other_encounter_types"], self.missing)]

    def by_encounter_type(self) -> _Row:
        series = self.ref["by_encounter_type"]
        kinds = self._by_type()
        every = [code for _, codes in kinds for code in codes]
        totals = {s["name"]: self.facts.number({"d": s["d"], "c": every}) for s in series}
        rows: list[_Row] = []
        for label, codes in kinds:
            row: _Row = {"encounter_type": label}
            for s in series:
                n = self.facts.number({"d": s["d"], "c": codes})
                row[s["name"]] = n
                row[f"{s['name']}_pct"] = _pct(n, totals[s["name"]]) if n else None
            rows.append(row)
        rows.append({"encounter_type": "Total", **totals})
        columns = [_text("encounter_type", "Encounter Type")]
        for s in series:
            columns += [_count(s["name"], "N"), _number(f"{s['name']}_pct", "%", s["name"])]
        return dataset("Records per table by encounter type", columns, rows)

    def encounters_per_visit(self) -> _Row:
        stats = {
            "encounters": "RECORD_N",
            "patients": "DISTINCT_PATID_N",
            "known": "ELIG_RECORD_N",
            "visits": "DISTINCT_VISIT_N",
        }
        source = self.ref["per_encounter"]["encounters"]
        rows = []
        for label, codes in self._by_type():
            row: _Row = {
                k: self.facts.number({"d": source, "c": codes, "s": s}) for k, s in stats.items()
            }
            row["encounter_type"] = label
            row["per_patient"] = _ratio(row["encounters"], row["patients"])
            row["per_visit"] = _ratio(row["known"], row["visits"])
            row["source"] = source
            row["flag"] = self.checks.flag("2.04", category=codes[0])
            rows.append(row)
        columns = [
            _text("encounter_type", "Encounter Type"),
            _count("encounters", "Encounters"),
            _count("patients", "Patients"),
            _number("per_patient", "Encounters per Patient", "patients"),
            _count("known", "Encounters with known PROVIDERID"),
            _count("visits", "Visit (unique PATID, ENC_TYPE, ADMIT_DATE and PROVIDERID)"),
            _number("per_visit", "Encounters with known PROVIDERID per visit", "visits"),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset("Encounters per visit and per patient", columns, rows)

    def per_encounter(self, spec: Mapping[str, Any]) -> _Row:
        encounters = self.ref["per_encounter"]["encounters"]
        kinds = self._by_type()
        kinds.append(("Total", [code for _, codes in kinds for code in codes]))
        rows = []
        for label, codes in kinds:
            records = self.facts.number({"d": spec["d"], "c": codes})
            known = self.facts.number({"d": spec["known"], "c": codes, "x": "Populated"})
            visits = self.facts.number({"d": encounters, "c": codes})
            rows.append(
                {
                    "encounter_type": label,
                    "records": records,
                    "known": known,
                    "encounters": visits,
                    "per_encounter": _ratio(records, visits),
                    "known_per_encounter": _ratio(known, visits),
                    "source": f"{spec['d']}; {spec['known']}; {encounters}",
                    "flag": self.checks.flag(spec["check"], category=codes[0])
                    if len(codes) == 1
                    else None,
                }
            )
        columns = [
            _text("encounter_type", "Encounter Type"),
            _count("records", "Records"),
            _count("known", "Records with known type"),
            _count("encounters", "ENCOUNTER records"),
            _number("per_encounter", "Records per encounter", "encounters"),
            _number("known_per_encounter", "Records with known type per encounter", "encounters"),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset(spec["title"], columns, rows)

    def principal_diagnoses(self) -> _Row:
        spec, rows = self.ref["principal_diagnoses"], []
        for code in spec["types"]:
            for i, (origin, words) in enumerate(spec["origins"].items()):
                at = {"c": code, "x2": origin}
                grouped = {**at, "d": spec["encounters"], "s": "DISTINCT_ENCID_N"}
                with_one = self.facts.number({**grouped, "x": "P"}) or 0.0
                without = self.facts.number({**grouped, "x": "U"}) or 0.0
                principal = self.facts.number({**at, "d": spec["records"], "x": "P"})
                rows.append(
                    {
                        "encounter_type": self.types[code] if i == 0 else "",
                        "origin": words,
                        "with_one": with_one,
                        "without": without,
                        "without_pct": _pct(without, with_one + without),
                        "principal": principal,
                        "per_encounter": _ratio(principal, with_one),
                        "source": [spec["records"], spec["encounters"], "", ""][min(i, 3)],
                    }
                )
        columns = [
            _text("encounter_type", "Encounter Type"),
            _text("origin", "DX_ORIGIN"),
            _count("with_one", "Distinct encounter IDs with a principal diagnosis"),
            _count("without", "Distinct encounter IDs without a principal diagnosis"),
            _number("without_pct", "% of encounters without a principal diagnosis", "without"),
            _count("principal", "Principal diagnoses"),
            _number(
                "per_encounter",
                "Principal diagnoses per encounter with any principal diagnosis",
                "with_one",
            ),
            _text("source", "Source table"),
        ]
        return dataset("Principal diagnoses for institutional encounters", columns, rows)

    # -- dates ---------------------------------------------------------------

    def date_management(self) -> _Row:
        spec, rows = self.ref["date_management"], []
        for name in spec["fields"]:
            value = self.facts.text({"d": spec["dataset"], "v": name, "s": "VALUE"}) or ""
            code = value.zfill(2) if value.isdigit() else value
            rows.append(
                {
                    "table": spec["table"],
                    "field": name,
                    "management": spec["labels"].get(code, code),
                    "source": spec["dataset"],
                    "flag": "obfuscated" if code in spec["obfuscated"] else None,
                }
            )
        columns = [
            _text("table", "Table"),
            _text("field", "Field"),
            _text("management", "DATE_MGMT"),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset("Date obfuscation or imputation", columns, rows)

    def _series(self, spec: Mapping[str, Any]) -> Iterable[tuple[str, str, dict[str, float]]]:
        """Yield ``(code, label, records per month)`` for each line of a chart."""
        if "types" not in spec:
            yield "", "Records", self.facts.months(spec["of"], spec["by"])
            return
        types = spec["types"]
        labels = self.ref["labels"][types] if isinstance(types, str) else types
        chosen = spec["of"].get("c", list(labels))
        for code in chosen:
            yield code, labels[code], self.facts.months({**spec["of"], "c": code}, spec["by"])

    def trend(self, spec: Mapping[str, Any]) -> _Row:
        """Return monthly records as deviations from their own mean."""
        months, rows = _window(self.last_month, _FIVE_YEARS), []
        for code, label, counts in self._series(spec):
            seen = [counts[m] for m in months if m in counts]
            spread = _deviation(seen)
            if spread is None or (spread[0] <= 0 and spread[1] <= 0):
                continue
            mean, std = spread
            rows += [
                {
                    "month": _first_day(m),
                    "code": code,
                    "series": label,
                    "records": counts[m],
                    "z_score": (counts[m] - mean) / std if std else 0.0,
                }
                for m in months
                if m in counts
            ]
        columns = [
            column("month", "temporal", "Month"),
            column("code", "nominal", "Code"),
            column("series", "nominal", _series_title(spec)),
            _count("records", "Records"),
            _number("z_score", "z scores", "records"),
        ]
        return dataset(spec["title"], columns, rows)

    def outliers(self, spec: Mapping[str, Any]) -> _Row:
        """Return monthly records with the outlying ones marked.

        Nothing is drawn unless a month in view is an outlier: far below the
        observed months before it, as the SAS report's charts judge it.
        """
        rules, rows, found = self.ref["outliers"], [], False
        months = _window(_shift(self.query_month, -rules["skip_recent"] - 1), _FIVE_YEARS)
        for _code, label, counts in self._series(spec):
            seen = sorted(counts)
            marked = set()
            for i, month in enumerate(seen):
                before = [counts[m] for m in seen[max(0, i - rules["window"]) : i]]
                spread = _deviation(before)
                if spread is None or month in rules["skip_months"]:
                    continue
                mean, std = spread
                if mean >= rules["floor"] and std and (counts[month] - mean) / std < rules["limit"]:
                    marked.add(month)
            found = found or any(m in marked for m in months)
            rows += [
                {
                    "month": _first_day(m),
                    "series": label,
                    "records": counts[m],
                    "outlier": m in marked,
                }
                for m in months
                if m in counts
            ]
        columns = [
            column("month", "temporal", "Month"),
            column("series", "nominal", _series_title(spec)),
            _count("records", "Number of records"),
            column("outlier", "boolean", "Exception"),
        ]
        return dataset(spec["title"], columns, rows if found else [])

    def rate_per_encounter(self, spec: Mapping[str, Any]) -> _Row:
        per, rows = self.ref["per_encounter"], []
        for code in per["chart_types"]:
            records = self.facts.months({"d": spec["monthly"], "c": code}, "x")
            encounters = self.facts.months({"d": per["chart_encounters"], "c": code}, "x")
            rows += [
                {
                    "month": _first_day(m),
                    "encounter_type": code,
                    "encounters": encounters[m],
                    "per_encounter": records.get(m, 0.0) / encounters[m],
                }
                for m in _window(self.last_month, _FIVE_YEARS)
                if encounters.get(m)
            ]
        columns = [
            column("month", "temporal", "Month"),
            column("encounter_type", "nominal", "Encounter type"),
            _count("encounters", "Encounters"),
            _number("per_encounter", "Records per encounter", "encounters"),
        ]
        return dataset(f"{spec['title']} by month", columns, rows)

    def latency(self, spec: Mapping[str, Any]) -> _Row:
        """Return the last 24 months against a benchmark of the twelve before."""
        first, last = self.ref["latency"]["benchmark"]
        series = spec["series"]
        counts = {s["name"]: self.facts.months(s["of"], s["by"]) for s in series}
        present = {s["name"]: self.facts.has(s["of"]["d"]) for s in series}
        average = {
            name: sum(by.get(_shift(self.query_month, -b), 0.0) for b in range(first, last + 1))
            / (last - first + 1)
            for name, by in counts.items()
        }
        rows: list[_Row] = []
        for back in range(last + 1):
            if back == first:
                rows.append({"month": "Benchmark Period", "level": 0})
            label = _shift(self.query_month, -back)
            row: _Row = {
                "month": f"Month -{back}",
                "calendar": f"{label[5:]}/{label[:4]}",
                "level": 1,
            }
            for s in series:
                name = s["name"]
                n = counts[name].get(label, 0.0)
                row[name] = n if present[name] else "N/A"
                row[f"{name}_pct"] = _pct(n, average[name]) if n else None
                row[f"{name}_flag"] = self.checks.flag(
                    spec.get("check"), table=s["table"], months_back=back
                )
            rows.append(row)
        rows.append(
            {
                "month": "Benchmark average",
                "level": 0,
                **{n: average[n] if present[n] else "N/A" for n in counts},
            }
        )
        columns = [_text("month", "Month"), _text("calendar", "Calendar Month"), _LEVEL]
        for s in series:
            name = s["name"]
            columns += [
                _count(name, "Records") if present[name] else _text(name, "Records"),
                _number(
                    f"{name}_pct", "Percent of benchmark average", name if present[name] else None
                ),
                column(f"{name}_flag", "nominal", "Highlight"),
            ]
        return dataset(spec["title"], columns, rows)

    # -- check results -------------------------------------------------------

    def primary_keys(self) -> _Row:
        words = self.ref["primary_keys"]
        sources = {t["table"]: f"{t['prefix']}_L3_N" for t in self.ref["tables"]}
        rows = [
            {
                "table": m["table"],
                "definition": words.get(m["table"], f"{m.get('field') or ''} is unique"),
                "exception": "Yes" if m["exception_flag"] else "No",
                "source": sources.get(m["table"], "XTBL_L3_METADATA"),
                "flag": "required" if m["exception_flag"] else None,
            }
            for m in sorted(self.checks.metrics("1.05"), key=lambda m: m["table"].replace("_", "~"))
        ]
        columns = [
            _text("table", "Table"),
            _text("definition", "CDM specifications for primary keys"),
            _text("exception", "Exception to specifications"),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset("Primary key errors", columns, rows)

    def nonconforming(self, check: str, title: str, counted: str) -> _Row:
        """Return the fields with a problem, or one row that says there is none."""
        rows: list[_Row] = [
            {
                "table": m["table"],
                "field": m.get("field"),
                "records": m.get("numerator"),
                "source": m.get("source"),
                "flag": self.checks.colour(check) if m["exception_flag"] else None,
            }
            for m in self.checks.metrics(check)
            if m.get("numerator")
        ]
        if not rows:
            conform = "All fields conform to specifications"
            rows = [{"table": conform if self.checks.ran(check) else "Not run"}]
        columns = [
            _text("table", "Table"),
            _text("field", "Field"),
            _count("records", counted),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset(title, columns, rows)

    def diagnostics(self) -> _Row:
        rows = []
        for item in self.ref["diagnostics"]:
            check = item["check"]
            failed = [m for m in self.checks.metrics(check) if m["exception_flag"]]
            tables = sorted({m["table"] for m in failed if m["table"]})
            fields = sorted({str(m["field"]) for m in failed if m.get("field")})
            none = "None" if self.checks.ran(check) else "Not run"
            rows.append(
                {
                    "check": check,
                    "description": item["description"],
                    "exception": item["exception"],
                    "tables": ", ".join(tables) or none,
                    "fields": "n/a" if item.get("fields") is False else ", ".join(fields) or none,
                    "source": item["source"],
                    "flag": self.checks.colour(check) if failed else None,
                }
            )
        columns = [
            _text("check", "Data Check"),
            _text("description", "Data Check Description"),
            _text("exception", "Exception"),
            _text("tables", "Table(s)"),
            _text("fields", "Field(s)"),
            _text("source", "Source table(s)"),
            _FLAG,
        ]
        return dataset("Diagnostic errors", columns, rows)

    def _distinct_ids(self, table: str, field: str) -> float | None:
        """Return how many different ids of this kind the table holds."""
        for t in self.ref["tables"]:
            if t["table"] == table:
                name = t.get("patient" if field == "PATID" else "provider", field)
                return self.facts.number({"d": f"{t['prefix']}_L3_N", "v": name, "s": "DISTINCT_N"})
        return None

    def relations(self) -> _Row:
        rows: list[_Row] = []
        for item in self.ref["relations"]:
            check, found = item["check"], []
            for m in self.checks.metrics(check):
                count = m.get("numerator") or 0.0
                pct = m["value_num"] if m["metric"].endswith("_PCT") else None
                if item.get("remainder"):
                    count = (m.get("denominator") or 0.0) - count
                if not count or (item.get("only_exceptions") and not m["exception_flag"]):
                    continue
                field = str(m.get("field") or "")
                name = field.removesuffix(" Orphan").removesuffix(" Mismatch")
                if field.endswith(" Orphan") and pct is None:
                    pct = _pct(count, self._distinct_ids(m["table"], name))
                found.append(
                    {
                        "tables": m["table"],
                        "fields": name,
                        "count": count,
                        "pct": pct,
                        "flag": self.checks.colour(check) if m["exception_flag"] else None,
                    }
                )
            if not found:
                found = [{"tables": "None" if self.checks.ran(check) else "Not run"}]
            words = {k: item[k] for k in ("check", "description", "exception", "source")}
            rows += [{**(words if i == 0 else {}), **row} for i, row in enumerate(found)]
        columns = [
            _text("check", "Data Check"),
            _text("description", "Data Check Description"),
            _text("exception", "Exception"),
            _text("tables", "Table(s)"),
            _text("fields", "Field(s)"),
            _count("count", "Count"),
            _number("pct", "%", "count"),
            _text("source", "Source table(s)"),
            _FLAG,
        ]
        return dataset("Orphan records, replication errors and duplication", columns, rows)

    def code_errors(self) -> _Row:
        found = {
            (str(r["TABLE_NAME"]), str(r["CATEGORY"]))
            for r in self.facts.rows({"d": "CODE_SUMMARY", "s": "RECORDS"})
        }
        rows = []
        for table, kind in sorted(found, key=lambda k: (k[0].replace("_", "~"), k[1])):
            at = {"d": "CODE_SUMMARY", "t": table, "c": kind}
            n = {
                s: self.facts.number({**at, "s": s})
                for s in ("CODES", "RECORDS", "BAD_RECORDS", "MISPLACED_RECORDS")
            }
            rows.append(
                {
                    "table": table,
                    "code_type": kind,
                    "codes": n["CODES"],
                    "records": n["RECORDS"],
                    "bad": n["BAD_RECORDS"],
                    "bad_pct": _pct(n["BAD_RECORDS"], n["RECORDS"]),
                    "misplaced": n["MISPLACED_RECORDS"],
                    "misplaced_pct": _pct(n["MISPLACED_RECORDS"], n["RECORDS"]),
                    "flag": self.checks.flag("1.13", table=table, category=kind),
                    "misplaced_flag": self.checks.flag("1.16", table=table, category=kind),
                }
            )
        columns = [
            _text("table", "Table"),
            _text("code_type", "Code Type"),
            _count("codes", "Distinct Codes"),
            _count("records", "Records"),
            _count("bad", "Records with Code Type Errors"),
            _number("bad_pct", "Percent of Records with Code Type Errors (Data Check 1.13)", "bad"),
            _count("misplaced", "Records in the Wrong Table"),
            _number(
                "misplaced_pct",
                "Percentage of Records in the Wrong Table (Data Check 1.16)",
                "misplaced",
            ),
            _FLAG,
            column("misplaced_flag", "nominal", "Highlight"),
        ]
        return dataset("Potential code errors", columns, rows)

    def counted(self, check: str, title: str, metrics: list[_Row], keep_zero: bool = True) -> _Row:
        """Return numerator, denominator and share of each metric of a check."""
        rows = [
            {
                "table": m["table"],
                "field": m.get("field"),
                "constraint": m.get("constraint", ""),
                "numerator": m.get("numerator"),
                "denominator": m.get("denominator"),
                "pct": _pct(m.get("numerator"), m.get("denominator"))
                if keep_zero or m.get("numerator")
                else None,
                "source": m.get("source"),
                "flag": self.checks.colour(check) if m.get("exception_flag") else None,
            }
            for m in metrics
        ]
        columns = [
            _text("table", "Table"),
            _text("field", "Field"),
            _text("constraint", "Encounter Type Constraint"),
            _count("numerator", "Numerator"),
            _count("denominator", "Denominator"),
            _number("pct", "%", "numerator"),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset(title, columns, rows)

    def future_dates(self) -> _Row:
        spec, metrics = self.ref["future_dates"], []
        for m in self.checks.metrics("2.01"):
            metrics.append({**m, "source": spec["source"]})
            if m.get("field") == spec["refresh"]["after"]:
                metrics.append({**spec["refresh"], "numerator": 0.0})
        return self.counted("2.01", "Future dates", metrics)

    def missing_values(self, part: str, title: str) -> _Row:
        limits = {
            f: words for words, fields in self.ref["missing_constraints"].items() for f in fields
        }
        metrics = [
            {**m, "constraint": limits.get(f"{m['table']}.{m.get('field')}", "")}
            for m in self.checks.metrics("3.03")
            if m.get("part") == part
        ]
        metrics.sort(key=lambda m: (m["table"], str(m.get("field"))))
        return self.counted("3.03", title, metrics, keep_zero=False)

    def extremes(self) -> _Row:
        found = {
            (m["table"], m.get("field"), m.get("part")): m for m in self.checks.metrics("2.02")
        }
        rows = []
        for item in self.ref["extremes"]:
            at = (item["table"], item["field"])
            low, high = found.get((*at, "low")), found.get((*at, "high"))
            if low is None or high is None:
                continue
            records = low.get("denominator")
            rows.append(
                {
                    "table": item["table"],
                    "field": item.get("label", item["field"]),
                    "low": item["low"],
                    "high": item["high"],
                    "records": records,
                    "low_n": low.get("numerator"),
                    "low_pct": _pct(low.get("numerator"), records),
                    "high_n": high.get("numerator"),
                    "high_pct": _pct(high.get("numerator"), records),
                    "median": self.facts.number(item["median"]) if "median" in item else None,
                    "source": item["source"],
                    "low_flag": "investigative" if low["exception_flag"] else None,
                    "high_flag": "investigative" if high["exception_flag"] else None,
                }
            )
        columns = [
            _text("table", "Table"),
            _text("field", "Field"),
            _text("low", "Low"),
            _text("high", "High"),
            _count("records", "Records"),
            _count("low_n", "N"),
            _number("low_pct", "%", "low_n"),
            _count("high_n", "N"),
            _number("high_pct", "%", "high_n"),
            _number("median", "Median"),
            _text("source", "Source table"),
            column("low_flag", "nominal", "Highlight"),
            column("high_flag", "nominal", "Highlight"),
        ]
        return dataset("Records with extreme values", columns, rows)

    def date_logic(self) -> _Row:
        spec, rows = self.ref["date_logic"], []
        found = {m.get("category"): m for m in self.checks.metrics("2.03")}
        patients = next((m.get("denominator") for m in found.values()), None)
        for item in spec["comparisons"] if self.checks.ran("2.03") else ():
            rule = item if isinstance(item, dict) else {"is": item, "label": item}
            m = found.get(rule["is"], {})
            n = m.get("numerator", 0.0)
            rows.append(
                {
                    "comparison": rule["label"],
                    "patients": n,
                    "pct": _pct(n, patients),
                    "source": spec["source"],
                    "flag": "investigative" if m.get("exception_flag") else None,
                }
            )
        columns = [
            _text("comparison", "DATE_COMPARISON"),
            _count("patients", "Patients"),
            _number("pct", "Percentage of total patients in the ENCOUNTER table", "patients"),
            _text("source", "Source tables"),
            _FLAG,
        ]
        return dataset("Illogical dates", columns, rows)

    def volume_outliers(self) -> _Row:
        rows: list[_Row] = [
            {
                "table": m["table"],
                "window": f"{_month_name(m.get('from'))} to {_month_name(m.get('to'))}",
                "encounter_type": m.get("category") or "n/a",
                "month": _month_name(m.get("month")),
                "records": m.get("records", m.get("numerator")),
                "average": m.get("average"),
                "deviation": m.get("deviation"),
                "ratio": m["value_num"],
                "source": m.get("source"),
                "flag": "investigative",
            }
            for m in self.checks.metrics("2.08")
            if m["exception_flag"]
        ]
        if not rows:
            clean = "No Data Table contains a Data Check Exception"
            rows = [{"table": clean if self.checks.ran("2.08") else "Not run"}]
        columns = [
            _text("table", "Table"),
            _text("window", "Evaluation Window^"),
            _text("encounter_type", "Encounter Type"),
            _text("month", "Exception Month"),
            _count("records", "Records"),
            _number("average", "Average Records in the Previous 12 Months"),
            _number("deviation", "Standard Deviation in the Previous 12 Months"),
            _number("ratio", "Difference Ratio^^"),
            _text("source", "Source table"),
            _FLAG,
        ]
        return dataset("Monthly record volume outliers", columns, rows)

    def result_definitions(self) -> _Row:
        names = {
            "description": "Description",
            "source": "Source Table Row",
            "code": "CODE criteria",
            "number": "RESULT_NUM criteria",
            "modifier": "RESULT_MODIFIER criteria",
            "other": "Other criteria",
        }
        rows = [dict(zip(names, row, strict=True)) for row in self.ref["result_definitions"]]
        return dataset(
            "Result completeness definitions", [_text(k, v) for k, v in names.items()], rows
        )

    def numbered(
        self, title: str, items: Sequence[Mapping[str, Any]], names: Sequence[tuple[str, str]]
    ) -> _Row:
        """Like :meth:`listed`, with the table named once and the check beside it."""
        shown, last = [], None
        for item in items:
            table = item["table"] if item["table"] != last else ""
            last = item["table"]
            shown.append({**item, "table": table, "check_id": item.get("check", "n/a")})
        return self.listed(title, shown, names)

    # -- persistence ---------------------------------------------------------

    def _pairs(self, check: str) -> dict[tuple[str, str, str], dict[str, _Row]]:
        """Return the metrics of a change check by (table, category, part)."""
        out: dict[tuple[str, str, str], dict[str, _Row]] = defaultdict(dict)
        for m in self.checks.metrics(check):
            at = (m["table"], str(m.get("category") or ""), str(m.get("part") or ""))
            out[at][m["metric"].split("_")[0].lower()] = m
        return out

    def _change(self, check: str, found: Mapping[str, _Row], measures: Sequence[str]) -> _Row:
        row: _Row = {}
        for name in measures:
            m = found.get(name, {})
            row[f"{name}_before"] = m.get("previous")
            row[f"{name}_now"] = m.get("current")
            row[f"{name}_change"] = m.get("value_num")
            row[f"{name}_flag"] = self.checks.colour(check) if m.get("exception_flag") else None
        return row

    def _change_columns(self, measures: Sequence[str]) -> list[_Row]:
        out = []
        for name in measures:
            out += [
                _count(f"{name}_before", "Previous Refresh"),
                _count(f"{name}_now", "Current Refresh"),
                _number(f"{name}_change", "Percent Change", f"{name}_now"),
                column(f"{name}_flag", "nominal", "Highlight"),
            ]
        return out

    def table_changes(self) -> _Row:
        pairs = {at[0]: found for at, found in self._pairs("4.01").items()}
        order = sorted((t for t in self.ref["tables"] if t["changes"]), key=lambda t: t["changes"])
        rows = [
            {
                "table": t["table"],
                **self._change("4.01", pairs.get(t["table"], {}), ("records", "patients")),
                "source": f"{t['prefix']}_L3_N",
            }
            for t in order
            if pairs
        ]
        for row, t in zip(rows, order, strict=False):
            if t["table"] not in pairs:
                row.update({k: 0.0 for k in row if k.endswith(("_before", "_now"))})
        columns = [
            _text("table", "Table"),
            *self._change_columns(("records", "patients")),
            _text("source", "Source table"),
        ]
        return dataset("Changes in tables", columns, rows)

    def _grouped_changes(
        self, check: str, title: str, heading: Any, measures: Sequence[str], by_part: bool
    ) -> _Row:
        rows: list[_Row] = []
        last = None
        for (table, category, part), found in self._pairs(check).items():
            group = category if by_part else table
            if group != last:
                rows.append({"label": heading(group), "level": 0})
                last = group
            row = self._change(check, found, measures)
            whole = any(
                m.get("previous") or m.get("current")
                for at, others in self._pairs(check).items()
                if at[0] == table
                for m in others.values()
            )
            if not by_part and whole:
                # A code type the last refresh did not have.
                row.update({k: None for k, v in row.items() if k.endswith("_before") and not v})
            source = next(iter(found.values())).get("source")
            rows.append({"label": part or category, "level": 1, **row, "source": source})
        columns = [
            _text("label", "Encounter Type" if by_part else "Code Type"),
            *self._change_columns(measures),
            _text("source", "Source table"),
            _LEVEL,
        ]
        return dataset(title, columns, rows)

    # -- everything ----------------------------------------------------------

    def datasets(self) -> dict[str, _Row]:
        """Return every dataset, by name."""
        ref = self.ref
        out = {
            "contents": self.contents(),
            "check_summary": self.check_summary(),
            "demographics": self.listed(
                "Demographic summary", ref["demographics"], [("label", "")]
            ),
            "pools": self.listed(
                "Potential pools of patients",
                ref["pools"],
                [("label", "Metric"), ("description", "Metric Description")],
            ),
            "body_measures": self.listed(
                "Height, weight and BMI", ref["body_measures"], [("label", "")]
            ),
            "records_by_table": self.records_by_table(),
            "by_encounter_type": self.by_encounter_type(),
            "date_management": self.date_management(),
            "primary_keys": self.primary_keys(),
            "outside_values": self.nonconforming(
                "1.06",
                "Values outside of CDM specifications",
                "Number of records with values outside of specifications",
            ),
            "missing_required": self.nonconforming(
                "1.07", "Non-permissible missing values", "Number of records with missing values"
            ),
            "diagnostics": self.diagnostics(),
            "relations": self.relations(),
            "code_errors": self.code_errors(),
            "panel_codes": self.counted("1.20", "LOINC panel codes", self.checks.metrics("1.20")),
            "future_dates": self.future_dates(),
            "extremes": self.extremes(),
            "date_logic": self.date_logic(),
            "encounters_per_visit": self.encounters_per_visit(),
            "volume_outliers": self.volume_outliers(),
            "missing_core": self.missing_values(
                "IVC", "Missing or unknown values, required tables"
            ),
            "missing_optional": self.missing_values(
                "IVD", "Missing or unknown values, optional tables"
            ),
            "principal_diagnoses": self.principal_diagnoses(),
            "term_types": self.numbered(
                "RXNORM term type mapping",
                ref["term_types"],
                [
                    ("table", "Table"),
                    ("label", "Term Type Tier"),
                    ("description", "Term Type Tier Description"),
                    ("terms", "Term Types"),
                ],
            ),
            "result_completeness": self.numbered(
                "Result data completeness",
                ref["result_completeness"],
                [("table", "Table"), ("check_id", "Data Check"), ("description", "Description")],
            ),
            "result_definitions": self.result_definitions(),
            "table_changes": self.table_changes(),
            "encounter_changes": self._grouped_changes(
                "4.02",
                "Changes in selected encounter types and domains",
                lambda code: ref["changes"]["encounter_types"].get(code, code),
                ("records", "patients"),
                by_part=True,
            ),
            "code_changes": self._grouped_changes(
                "4.03", "Changes in selected code types", str, ("records", "codes"), by_part=False
            ),
        }
        out |= {spec["name"]: self.trend(spec) for spec in ref["trends"]}
        out |= {spec["name"]: self.outliers(spec) for spec in ref["outliers"]["charts"]}
        for spec in ref["per_encounter"]["tables"]:
            out[spec["name"]] = self.per_encounter(spec)
            out[spec["chart"]] = self.rate_per_encounter(spec)
        out |= {spec["name"]: self.latency(spec) for spec in ref["latency"]["tables"]}
        return out


def build(report: Mapping[str, Any], *, key: str | None = None) -> dict[str, Any]:
    """Return the EDC report source of a parsed health report.

    Raises:
        SourceError: The run saved no complete characterization of the package
            this report is made for (an older run, another package, or a run
            of chosen checks only).
    """
    found = report.get("characterization") or {}
    if not found.get("complete") or found.get("spec") != reference()["characterization"]:
        raise SourceError("this run has no complete EDC characterization")
    content = _Report(report)
    instance = str(report.get("instance_id") or key or "edc")
    subject = report.get("datamart_id") or report.get("pipeline") or "DataMart"
    return make_source(
        kind="edc",
        key=key or instance,
        title=f"PCORnet EDC report — {subject}, refresh {content.refresh}",
        datasets=content.datasets(),
        texts=content.texts(),
        instance_id=report.get("instance_id"),
        pipeline=report.get("pipeline"),
        batch_id=report.get("batch_id"),
        cdm=report.get("cdm"),
        generated_at=report.get("generated_at"),
        provenance={"spec": found["spec"], "as_of": found.get("as_of")},
        templates=["edc.edc_report"],
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("library module")
