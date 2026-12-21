"""The voice-demo reset: idempotent, restores the broken state, never clobbers."""

from __future__ import annotations

import csv
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

from ovid2 import workspaces
from ovid2.demo import voice_reset

_REPO = Path(__file__).resolve().parents[3]
_WS = "voice-demo-test"


@pytest.fixture()
def demo_ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """An isolated XDG tree holding one non-default workspace."""
    for var, sub in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_CACHE_HOME", "cache"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_RUNTIME_DIR", "runtime"),
    ):
        (tmp_path / sub).mkdir()
        monkeypatch.setenv(var, str(tmp_path / sub))
    monkeypatch.setenv("OVID2_SCHEDULER_DB", str(tmp_path / "state" / "scheduler.db"))
    monkeypatch.setenv("OVID2_SETTINGS_FILE", str(tmp_path / "config" / "ovid2" / "settings.json"))
    for var in (
        "OVID2_WORKSPACE",
        "OVID2_PACKS_DIR",
        "OVID2_PACKS_ENABLED",
        "OVID2_WORKSPACE_PACKAGES_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    for name in [m for m in sys.modules if m.startswith("ovid2_pipelines.voice_demo")]:
        monkeypatch.delitem(sys.modules, name)

    from ovid2.packs import discovery
    from ovid2.web.services import workspaces_svc

    discovery.clear_cache()
    workspaces_svc.create_workspace(_WS, "Voice demo test", actor="test")
    yield _WS
    for name in [m for m in sys.modules if m.startswith("ovid2_pipelines.voice_demo")]:
        sys.modules.pop(name, None)
    discovery.clear_cache()


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and "__pycache__" not in p.parts
        and not p.name.endswith((".db", ".db-wal", ".db-shm"))
        and "audit" not in p.name
    }


def test_shipped_data_is_deterministic_and_has_twelve_future_encounters() -> None:
    done = subprocess.run(
        [sys.executable, str(_REPO / "scripts" / "demo" / "gen_voice_demo_data.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    data = _REPO / "src" / "ovid2" / "resources" / "samples" / "voice_demo" / "data"
    with (data / "encounter.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    future = [r for r in rows if r["admit_date"].startswith("2099-")]
    assert len(rows) == 240
    assert len(future) == voice_reset.FUTURE_ROWS
    # The fix nulls ADMIT_DATE only, so nothing else may be in the future.
    assert all(r["discharge_date"] < "2027" for r in rows)
    with (data / "diagnosis.csv").open(encoding="utf-8") as handle:
        dx = list(csv.DictReader(handle))
    assert len(dx) == 480
    assert all(r["dx_date"] < "2027" for r in dx)
    assert len({(r["encounterid"], r["dx"], r["dx_type"]) for r in dx}) == len(dx)


def test_reset_is_idempotent(demo_ws: str, tmp_path: Path) -> None:
    first = voice_reset.reset(workspace=demo_ws)
    assert first.changed
    assert first.package_dir == (
        workspaces.packages_dir(demo_ws) / "ovid2_pipelines" / voice_reset.PIPELINE  # type: ignore[operator]
    )
    before = _snapshot(tmp_path / "config")
    second = voice_reset.reset(workspace=demo_ws)
    assert second.changed == []
    assert _snapshot(tmp_path / "config") == before
    assert second.as_dict()["output_dir"] == str(first.output_dir)


def test_reset_writes_the_demo_resources(demo_ws: str) -> None:
    result = voice_reset.reset(workspace=demo_ws)
    fixers = yaml.safe_load((result.package_dir / "fixer_configs.yaml").read_text("utf-8"))
    assert all(
        step["fix"] != voice_reset.FIX["fix"] for step in fixers["fixer_chains"]["encounter"]
    )
    assert sorted(p.name for p in result.input_dir.iterdir()) == [
        "demographic.csv",
        "diagnosis.csv",
        "encounter.csv",
        "harvest.csv",
    ]
    assert list(result.output_dir.iterdir()) == []
    assert list(result.health_dir.iterdir()) == []

    from ovid2.web.services import addresses_svc, pipelines_svc, workflows_svc

    with workspaces.use_workspace(demo_ws):
        for name in (
            voice_reset.INPUT_ADDRESS,
            voice_reset.OUTPUT_ADDRESS,
            voice_reset.HEALTH_OUTPUT_ADDRESS,
        ):
            assert addresses_svc.get_address(name) is not None
        etl = pipelines_svc.get_pipeline(voice_reset.ETL_CONFIG)
        health = pipelines_svc.get_pipeline(voice_reset.HEALTH_CONFIG)
        workflow = workflows_svc.get_workflow(voice_reset.WORKFLOW)
    assert etl is not None and etl.engine == voice_reset.ENGINE and etl.kind == "etl"
    assert health is not None and health.packages == [voice_reset.HEALTH_PACKAGE]
    assert workflow is not None
    assert [s.pipeline for s in workflow.steps] == [
        voice_reset.ETL_CONFIG,
        voice_reset.HEALTH_CONFIG,
    ]
    assert [(e.source, e.target, e.type) for e in workflow.edges] == [("etl", "health", "data")]


def test_reset_selects_the_demo_checks_through_the_pack(demo_ws: str) -> None:
    voice_reset.reset(workspace=demo_ws)
    from ovid2.transformations.quality import registry

    specs = registry.select_specs(packages=[voice_reset.HEALTH_PACKAGE])
    assert sorted(s.id for s in specs) == sorted(voice_reset.HEALTH_CHECKS)


def test_reset_restores_the_broken_state(demo_ws: str) -> None:
    from ovid2.web.services import builder_svc

    result = voice_reset.reset(workspace=demo_ws)
    fixed = (
        (result.package_dir / "fixer_configs.yaml")
        .read_text("utf-8")
        .replace(
            "    - {fix: patid_orphans, src1: demographic}\n  diagnosis:",
            "    - {fix: patid_orphans, src1: demographic}\n"
            "    - {fix: future_date_to_null, src1: ADMIT_DATE, src2: REFRESH_ENCOUNTER_DATE}\n"
            "  diagnosis:",
        )
    )
    with workspaces.use_workspace(demo_ws):
        builder_svc.save_fixers(voice_reset.PIPELINE, fixed, actor="test")
    (result.output_dir / "encounter.csv").write_text("ENCOUNTERID\nX\n", encoding="utf-8")
    (result.health_dir / "report.json").write_text("{}", encoding="utf-8")
    (result.input_dir / "encounter.csv").write_text("tampered\n", encoding="utf-8")

    again = voice_reset.reset(workspace=demo_ws)
    assert any("fixer_configs.yaml restored" in line for line in again.changed)
    assert (
        "future_date_to_null"
        not in yaml.safe_load((again.package_dir / "fixer_configs.yaml").read_text("utf-8"))[
            "fixer_chains"
        ].__repr__()
    )
    assert list(again.output_dir.iterdir()) == []
    assert list(again.health_dir.iterdir()) == []
    assert (again.input_dir / "encounter.csv").read_text("utf-8").startswith("encounterid,")
    assert voice_reset.reset(workspace=demo_ws).changed == []


def test_reset_never_overwrites_a_foreign_package(demo_ws: str) -> None:
    root = workspaces.packages_dir(demo_ws)
    assert root is not None
    foreign = root / "ovid2_pipelines" / voice_reset.PIPELINE
    foreign.mkdir(parents=True)
    (foreign / "__init__.py").write_text('"""Someone else\'s package."""\n', encoding="utf-8")
    with pytest.raises(voice_reset.ResetError, match="not created by the voice-demo reset"):
        voice_reset.reset(workspace=demo_ws)
    assert (foreign / "__init__.py").read_text("utf-8").startswith('"""Someone else')


def test_reset_refuses_an_unknown_workspace(demo_ws: str) -> None:
    del demo_ws
    with pytest.raises(voice_reset.ResetError, match="does not exist"):
        voice_reset.reset(workspace="no-such-ws")


def test_main_reports_a_no_op(demo_ws: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert voice_reset.main(["--workspace", demo_ws]) == 0
    assert voice_reset.main(["--workspace", demo_ws]) == 0
    assert "nothing to change" in capsys.readouterr().out
