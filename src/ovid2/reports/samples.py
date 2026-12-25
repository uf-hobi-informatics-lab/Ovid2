"""Synthetic, site-neutral sample artifacts for every report-source kind.

Used by ``tests/contract/test_report_catalogues.py`` (every adapter has a
template and every template validates + renders against a sample source)
and by the unit suites. Values are invented; nothing here is real data.
"""

from __future__ import annotations

from typing import Any

__all__ = ["edc_report", "health_report", "sample_sources"]


def health_report(instance_id: str = "20260101-000000-aaaaa1", passed: int = 1) -> dict[str, Any]:
    """Return a minimal ``health-report-<id>.json`` document."""
    rows = [
        ("exception", "part1", "DEMOGRAPHIC"),
        ("passed", "part1", "ENCOUNTER"),
        ("error", "part2", "DIAGNOSIS"),
        ("passed", "part3", "LAB_RESULT_CM"),
        ("exception", "mapping", "PROCEDURES"),
    ]
    checks = []
    for i, (status, part, table) in enumerate(rows):
        checks.append(
            {
                "id": f"1.0{i}",
                "name": f"DC_1_0{i}",
                "part": part,
                "edc_table": "Table IA",
                "description": "Synthetic check",
                "status": status,
                "exception_count": 3 * i if status == "exception" else 0,
                "metric_count": 2,
                "error": "boom" if status == "error" else None,
                "doc_interpretation": "Synthetic interpretation.",
                "metrics": [
                    {
                        "source_table": table,
                        "metric": "M",
                        "value_num": float(i),
                        "value_str": None,
                        "threshold_num": 1.0,
                        "exception_flag": status == "exception",
                        "details": {},
                    },
                    {
                        "source_table": "HARVEST",
                        "metric": "N",
                        "value_num": 2.0,
                        "value_str": "abc",
                        "threshold_num": None,
                        "exception_flag": False,
                        "details": {},
                    },
                ],
            }
        )
    return {
        "v": 1,
        "instance_id": instance_id,
        "pipeline": "demo",
        "batch_id": "demo/b" + instance_id[-2:],
        "cdm": "pcornet_7_0",
        "generated_at": f"2026-01-0{max(1, min(9, passed))}T00:00:00+00:00",
        "summary": {
            "checks_total": 5,
            "checks_passed": passed,
            "checks_exception": 2,
            "checks_error": 1,
            "checks_skipped": 0,
            "checks_not_applicable": 0,
            "parts": {"part1": {}, "part2": {}, "part3": {}, "mapping": {}},
        },
        "checks": checks,
    }


_EDC_COLUMNS = [
    "DC_NAME", "TABLE_NAME", "VARIABLE", "CROSS_VARIABLE", "CATEGORY", "CROSS_CATEGORY",
    "CROSS_VARIABLE2", "CROSS_CATEGORY2", "STATISTIC", "RESULTC", "RESULTN",
]  # fmt: skip


def _edc_rows() -> list[list[Any]]:
    """Return the invented characterization of a small EDC checks run."""

    def row(data: str, table: str, field: str, stat: str, value: Any, *at: str) -> list[Any]:
        category, cross, other = (*at, "", "", "")[:3]
        text = value if isinstance(value, str) else None
        number = None if isinstance(value, str) else float(value)
        return [data, table, field, other, category, cross, "", "", stat, text, number]

    rows = [
        row("XTBL_L3_METADATA", "XTBL", name, "VALUE", value)
        for name, value in (("DATAMARTID", "DEMO"), ("DATAMART_NAME", "Demo DataMart"))
    ]
    for table, prefix, key, records in (
        ("DEMOGRAPHIC", "DEM", "PATID", 5000),
        ("ENCOUNTER", "ENC", "ENCOUNTERID", 60000),
        ("DIAGNOSIS", "DIA", "DIAGNOSISID", 90000),
        ("VITAL", "VIT", "VITALID", 40000),
    ):
        rows.append(row("DATAMART_ALL", table, "NOBS", "RECORD_N", records))
        for field, distinct in ((key, records), ("PATID", 4800)):
            rows += [
                row(f"{prefix}_L3_N", table, field, "ALL_N", records),
                row(f"{prefix}_L3_N", table, field, "NULL_N", 0),
                row(f"{prefix}_L3_N", table, field, "DISTINCT_N", distinct),
            ]
    for sex, records in (("F", 2700), ("M", 2250), ("UN", 50)):
        rows.append(row("DEM_L3_SEXDIST", "DEMOGRAPHIC", "SEX", "RECORD_N", records, sex))
    for table, field, low, high in (
        ("DEMOGRAPHIC", "BIRTH_DATE", "1940_03", "2020_06"),
        ("ENCOUNTER", "ADMIT_DATE", "2018_01", "2025_10"),
        ("VITAL", "MEASURE_DATE", "2018_02", "2025_10"),
    ):
        rows += [
            row("XTBL_L3_DATES", table, field, "P5", low),
            row("XTBL_L3_DATES", table, field, "P95", high),
        ]
    months = [f"{2021 + i // 12}_{i % 12 + 1:02d}" for i in range(60)]
    for kind, base in (("AV", 700), ("OA", 150), ("ED", 60), ("IP", 40)):
        rows.append(row("ENC_L3_ENCTYPE", "ENCOUNTER", "ENC_TYPE", "RECORD_N", base * 60, kind))
        rows += [
            row(
                "ENC_L3_ENCTYPE_ADATE_YM",
                "ENCOUNTER",
                "ENC_TYPE",
                "RECORD_N",
                base + i + 5 * (i % 4),
                kind,
                month,
                "ADMIT_DATE",
            )
            for i, month in enumerate(months)
        ]
    rows += [
        row("VIT_L3_MDATE_YM", "VITAL", "MEASURE_DATE", "RECORD_N", 600 + 7 * (i % 5), month)
        for i, month in enumerate(months)
    ]
    return rows


def edc_report(instance_id: str = "20260101-000000-ddddd1") -> dict[str, Any]:
    """Return the ``health-report-<id>.json`` of a small EDC checks run."""

    def check(number: str, status: str, *metrics: dict[str, Any]) -> dict[str, Any]:
        return {"id": number, "status": status, "metrics": list(metrics), "exception_count": 0}

    ages = {"numerator": 90, "denominator": 60000, "field": "ADMIT_DATE"}
    return {
        "v": 1,
        "instance_id": instance_id,
        "pipeline": "demo",
        "batch_id": "demo/edc",
        "cdm": "pcornet_7_0",
        "datamart_id": "DEMO",
        "refresh_date": "2025-12-31",
        "generated_at": "2026-01-15T00:00:00+00:00",
        "summary": {"checks_total": 3, "checks_passed": 1, "checks_exception": 1},
        "checks": [
            check("1.01", "passed"),
            check(
                "2.01",
                "exception",
                {
                    "source_table": "ENCOUNTER",
                    "metric": "ADMIT_DATE",
                    "value_num": 0.15,
                    "exception_flag": True,
                    "details": ages,
                },
            ),
            {**check("4.01", "not_applicable"), "skip_reason": "No previous refresh was given."},
        ],
        "characterization": {
            "spec": "dcq_v7_03",
            "as_of": "2026-01-15",
            "complete": True,
            "columns": list(_EDC_COLUMNS),
            "rows": _edc_rows(),
        },
    }


def analysis_records() -> list[dict[str, Any]]:
    """Return records shaped like ``analysis-<id>.jsonl``."""
    return [
        {
            "type": "monthly",
            "table": "ENCOUNTER",
            "column": "ADMIT_DATE",
            "rows": [{"month": f"2024-{m:02d}", "records": 100 + m * 7} for m in range(1, 13)],
        },
        {
            "type": "monthly",
            "table": "DIAGNOSIS",
            "column": "DX_DATE",
            "rows": [{"month": f"2024-{m:02d}", "records": 300 - m * 5} for m in range(1, 13)],
        },
        {
            "type": "distinct",
            "table": "ENCOUNTER",
            "column": "ENC_TYPE",
            "total_rows": 1500,
            "n_distinct": 4,
            "null_rows": 30,
            "top": [
                {"value": "AV", "records": 900, "percentage": 60.0},
                {"value": "IP", "records": 5, "percentage": 0.3},
            ],
        },
    ]


def run_timeline(instance_id: str = "20260101-000000-cccccc") -> dict[str, Any]:
    """Return a ``RunTimeline``-shaped dict."""
    return {
        "instance_id": instance_id,
        "started_at": "2026-01-01T00:00:00+00:00",
        "ended_at": "2026-01-01T00:05:00+00:00",
        "success": True,
        "events_seen": 12,
        "warning_count": 1,
        "error_count": 0,
        "stage_counts": {
            "read": {"started": 2, "completed": 2, "failed": 0},
            "fix": {"started": 2, "completed": 1, "failed": 1},
        },
        "tables": [
            {"table": "ENCOUNTER", "status": "completed", "elapsed_ms": 12000},
            {"table": "DIAGNOSIS", "status": "failed", "elapsed_ms": 3000, "error": "boom"},
        ],
        "fixes": [
            {"table": "ENCOUNTER", "fix": "patid_orphans", "status": "applied"},
            {"table": "DIAGNOSIS", "fix": "patid_orphans", "status": "failed", "error": "x"},
        ],
    }


def sample_sources() -> dict[str, dict[str, Any]]:
    """Return one built source per registered kind (``{kind: source}``)."""
    from ovid2.reports.sources import ADAPTERS

    health = ADAPTERS["health"].build(health_report("20260101-000000-aaaaa1"))
    health2 = ADAPTERS["health"].build(health_report("20260102-000000-aaaaa2", passed=2))
    return {
        "health": health,
        "health_trend": ADAPTERS["health_trend"].build([health, health2]),
        "analysis": ADAPTERS["analysis"].build(
            analysis_records(), instance_id="20260101-000000-bbbbbb", pipeline="demo"
        ),
        "edc": ADAPTERS["edc"].build(edc_report()),
        "run_summary": ADAPTERS["run_summary"].build(run_timeline(), pipeline="demo"),
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("library module")
