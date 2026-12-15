"""The sample bundle, the true-test result and the system report."""

from __future__ import annotations

import csv
from pathlib import Path

import yaml

from ovid2.installer import report, samples, selftest
from ovid2.installer.doctor import CheckResult


def test_bundle_installs_and_matches_the_expected_row_counts(tmp_path: Path) -> None:
    layout = samples.install_samples(tmp_path / "bundle")
    package = layout.packages / "ovid2_pipelines" / samples.PIPELINE
    assert (package / "pipeline_settings.py").is_file()
    assert not list(layout.root.rglob("__pycache__"))
    for table in samples.TABLES:
        spec = yaml.safe_load((package / "formatters" / f"{table}.yaml").read_text("utf-8"))
        assert spec["adapter"] == "source_passthrough"
        with (layout.input / f"{table}.csv").open(encoding="utf-8") as handle:
            rows = list(csv.reader(handle))[1:]
        assert len(rows) > samples.EXPECTED_ROWS[table]  # the input holds duplicates
        assert len({tuple(row) for row in rows}) == samples.EXPECTED_ROWS[table]
    assert f'cdm = "{samples.CDM}"' in (package / "pipeline_settings.py").read_text("utf-8")


def test_output_rows_are_counted_and_cleared(tmp_path: Path) -> None:
    layout = samples.install_samples(tmp_path / "bundle")
    assert samples.count_output_rows(layout) == {"patient": None, "visit": None}
    (layout.output / "patient.csv").write_text("A\tB\n1\t2\n3\t4\n", encoding="utf-8")
    (layout.output / "visit").mkdir()
    (layout.output / "visit" / "part-0.csv").write_text("A\n1\n", encoding="utf-8")
    assert samples.count_output_rows(layout) == {"patient": 2, "visit": 1}
    samples.clear_output(layout)
    assert list(layout.output.iterdir()) == []


def test_output_rows_ignore_dedup_side_tables(tmp_path: Path) -> None:
    """``patient_key_conflicts`` beside ``patient`` is not counted as the table."""
    layout = samples.install_samples(tmp_path / "bundle")
    (layout.output / "patient.csv").write_text("A\n1\n2\n", encoding="utf-8")
    (layout.output / "patient_key_conflicts.csv").write_text("A\n9\n9\n9\n", encoding="utf-8")
    assert samples.count_output_rows(layout)["patient"] == 2


def test_sample_resources_point_at_the_bundle(tmp_path: Path) -> None:
    layout = samples.SampleLayout(tmp_path)
    resources = samples.sample_resources(layout)
    assert resources["connections"][samples.CONNECTION]["args"]["host_path"] == str(layout.data)
    assert resources["addresses"][samples.OUTPUT_ADDRESS]["location"] == {"path": "out"}


def test_selftest_result_text_says_which_path_ran() -> None:
    passed = selftest.SelfTestResult(
        ok=True, via="api", engine="duck", seconds=3.0, tables={"patient": 40, "visit": 120}
    )
    assert "PASSED" in selftest.format_result(passed)
    assert "web panel + worker" in selftest.format_result(passed)
    failed = selftest.SelfTestResult(
        ok=False,
        via="cli",
        engine="duck",
        tables={"patient": None, "visit": 3},
        message="boom",
        notes=["CLI path — the web panel and the worker were not exercised."],
        log_tail="last line",
    )
    text = selftest.format_result(failed)
    assert (
        "FAILED" in text and "missing" in text and "not exercised" in text and "last line" in text
    )


def test_api_base_accepts_only_http_urls() -> None:
    assert (
        selftest._api_base({"OVID2_WEB_URL": "http://127.0.0.1:8100/"}) == "http://127.0.0.1:8100"
    )
    assert selftest._api_base({"OVID2_WEB_BIND": "127.0.0.1:9"}) == "http://127.0.0.1:9"
    assert selftest._api_base({"OVID2_WEB_URL": "file:///etc/passwd"}) is None
    assert selftest._api_base({}) is None


def test_report_exit_code_follows_the_worst_finding(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    fine = report.SystemReport(
        sections=[report.Section("Host", [CheckResult("python", "ok", "3.12")])],
        created_at="2026-01-01T00:00:00Z",
    )
    assert (fine.worst, fine.exit_code) == ("ok", 0)
    fine.sections.append(
        report.Section("Security", [CheckResult("sign-in", "warning", "OFF", "turn it on")])
    )
    assert fine.exit_code == 1
    fine.sections.append(report.Section("True test", [CheckResult("sample", "error", "FAILED")]))
    assert fine.exit_code == 2
    text = report.format_report(fine)
    assert "→ turn it on" in text and "There are problems to fix." in text
    saved = report.save_report(fine)
    assert saved.read_text(encoding="utf-8").startswith("Ovid2 system report")
    assert (saved.parent / "system-report-latest.json").is_file()
