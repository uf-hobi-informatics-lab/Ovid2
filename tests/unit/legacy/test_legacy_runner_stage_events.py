"""Legacy runner: per-table phase events, per-table publishing and scratch cleanup.

The ``legacy_ovid`` runner maps a table, then fixes and publishes every
table whose fix inputs are mapped (``fix_stage.fix_plan``), so a table is
in the output when its row turns done — before the next table starts.
Tables whose fixes read a later table wait for it; tables a multi-table
fix rewrites wait for those fixes. (Before 2026-12-01 every table was
mapped first and nothing reached the output until the very end.) These
tests pin the per-table ``stage.progress`` pause / resume events, the
publish order, the skip of a table without input, and that the run's
scratch is removed however the run ends.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from ovid2.core.events import Event
from ovid2.legacy import csv_roundtrip, fix_stage, runner

pytestmark = pytest.mark.unit

_IID = "20261124-120000-abc123"


class _Bus:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def emit(self, event: Event) -> None:
        self.events.append(event)


class _Formatter:
    def format(self, _df: Any) -> str:
        return "df"


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    fail_fix: str = "",
    plan: fix_stage.FixPlan | None = None,
    published: list[str] | None = None,
) -> None:
    import ovid2.config.settings as settings

    monkeypatch.setattr(settings, "WORK_DIR", tmp_path)
    monkeypatch.setattr(settings, "LEGACY_SCRATCH_ROOT", tmp_path)
    monkeypatch.setenv("OVID2_INSTANCE_ID", _IID)
    monkeypatch.delenv("OVID2_LEGACY_KEEP_SCRATCH", raising=False)
    monkeypatch.setattr("ovid2.cdm.registry.resolve_cdm_for_pipeline", lambda _p: None)

    def _write_tab(_df: Any, folder: str, name: str) -> None:
        Path(folder, name).write_text("x\n", encoding="utf-8")
        # A round-trip scratch dir, as the real mapper stage creates.
        Path(csv_roundtrip._mkscratch("legacy_rt_"), "t.csv").write_text("x", encoding="utf-8")

    monkeypatch.setattr("ovid2.legacy.fix_shim.write_tab_file", _write_tab)
    monkeypatch.setattr(fix_stage, "fixer_tables", lambda _p: ["a", "b"])
    the_plan = plan or fix_stage.FixPlan(
        inputs={"a": frozenset(), "b": frozenset()}, deferred=frozenset()
    )
    monkeypatch.setattr(fix_stage, "fix_plan", lambda _p: the_plan)

    def _fixes(_spark: Any, *, table: str, work_root: str, **_kw: Any) -> None:
        if table == fail_fix:
            raise RuntimeError("fix boom")
        Path(work_root, "fixer_output", f"fixed_{table}.csv").write_text("x\n", encoding="utf-8")

    monkeypatch.setattr(fix_stage, "run_table_fixes", _fixes)
    monkeypatch.setattr(fix_stage, "run_multi_table_fixes", lambda *_a, **_k: None)
    sink = published if published is not None else []
    monkeypatch.setattr(
        runner, "_publish_fixed", lambda _o, _s, _p, table, _path: sink.append(table)
    )


def _run(bus: _Bus, tables: list[str] | None = None) -> runner.LegacyRunResult:
    return runner.run_legacy_pipeline(
        engine=object(),  # type: ignore[arg-type]
        spark=None,  # type: ignore[arg-type]
        pipeline="demo",
        batch_id="in/b1",
        tables=tables or ["a", "b"],
        transformations=[],
        transformation_names=["format", "map", "fix"],
        input_address=object(),  # type: ignore[arg-type]
        output_address=object(),  # type: ignore[arg-type]
        input_address_name="in",
        bus=bus,
        instance_id=_IID,
        load_formatter=lambda *_a, **_k: _Formatter(),
    )


def _trace(bus: _Bus) -> list[tuple[str, str, str]]:
    out = []
    for e in bus.events:
        p = e.payload
        state = (p.get("extra") or {}).get("state", "") if e.kind == "stage.progress" else ""
        detail = f"{p.get('stage')}:{state}" if e.kind == "stage.progress" else ""
        out.append((e.kind, str(p.get("table")), detail))
    return out


def test_tables_pause_between_phases(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _setup(monkeypatch, tmp_path)
    bus = _Bus()
    result = _run(bus)
    assert result.succeeded == ["a", "b"]
    # Each table is mapped, fixed and published before the next starts.
    assert _trace(bus) == [
        ("table.started", "a", ""),
        ("stage.progress", "a", "format:active"),
        ("stage.progress", "a", "execute:active"),
        ("stage.progress", "a", "map:waiting"),
        ("stage.progress", "a", "fix:active"),
        ("stage.progress", "a", "fix:waiting"),
        ("stage.progress", "a", "write:active"),
        ("table.completed", "a", ""),
        ("table.started", "b", ""),
        ("stage.progress", "b", "format:active"),
        ("stage.progress", "b", "execute:active"),
        ("stage.progress", "b", "map:waiting"),
        ("stage.progress", "b", "fix:active"),
        ("stage.progress", "b", "fix:waiting"),
        ("stage.progress", "b", "write:active"),
        ("table.completed", "b", ""),
    ]


def test_only_one_table_is_ever_active(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Folded through the run-page fold, at most one table runs at a time."""
    from ovid2.web.services.run_items_svc import fold_events

    _setup(monkeypatch, tmp_path)
    bus = _Bus()
    _run(bus)
    seen: list[dict[str, Any]] = []
    for e in bus.events:
        seen.append(e.to_json_dict())
        running = [r.item for r in fold_events(seen) if r.status == "running"]
        assert len(running) <= 1, running


def test_failed_fix_still_pauses_and_fails_the_table(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup(monkeypatch, tmp_path, fail_fix="a")
    bus = _Bus()
    result = _run(bus)
    assert "a" in result.failed and result.succeeded == ["b"]
    trace = _trace(bus)
    assert ("stage.progress", "a", "fix:waiting") in trace
    assert ("table.failed", "a", "") in trace


def test_scratch_is_removed_on_success_and_on_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup(monkeypatch, tmp_path)
    _run(_Bus())
    assert not (tmp_path / f"legacy_rt-{_IID}").exists()
    assert not list((tmp_path / "legacy_scratch").rglob(_IID))

    def _boom(*_a: Any, **_k: Any) -> None:
        raise KeyboardInterrupt  # a cancel escapes the runner

    monkeypatch.setattr(runner, "_publish_fixed", _boom)
    with pytest.raises(KeyboardInterrupt):
        _run(_Bus())
    assert not (tmp_path / f"legacy_rt-{_IID}").exists()
    assert not list((tmp_path / "legacy_scratch").rglob(_IID))


def test_keep_scratch_env_keeps_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _setup(monkeypatch, tmp_path)
    monkeypatch.setenv("OVID2_LEGACY_KEEP_SCRATCH", "1")
    _run(_Bus())
    assert (tmp_path / f"legacy_rt-{_IID}").is_dir()


def test_scratch_dir_falls_back_without_instance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import ovid2.config.settings as settings

    monkeypatch.setattr(settings, "LEGACY_SCRATCH_ROOT", tmp_path)
    monkeypatch.delenv("OVID2_INSTANCE_ID", raising=False)
    assert csv_roundtrip.run_scratch_dir() == str(tmp_path)
    monkeypatch.setenv("OVID2_INSTANCE_ID", _IID)
    assert csv_roundtrip.run_scratch_dir() == os.path.join(str(tmp_path), f"legacy_rt-{_IID}")


def test_table_scratch_is_freed_after_each_table(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A table's round-trip dirs are removed once its mapped file is written.

    Keeping every table's ``legacy_rt_*`` dirs until the run ended filled
    the ``WORK_DIR`` tmpfs on a full acme feed (ENOSPC on later tables).
    """
    _setup(monkeypatch, tmp_path)
    rt_root = tmp_path / f"legacy_rt-{_IID}"
    seen_during: list[int] = []

    real_stage = runner._drop_new_scratch

    def _spy(before: set[str]) -> None:
        seen_during.append(len([p for p in rt_root.iterdir() if p.name.startswith("legacy_rt_")]))
        real_stage(before)
        assert not [p for p in rt_root.iterdir() if p.name.startswith("legacy_rt_")]

    monkeypatch.setattr(runner, "_drop_new_scratch", _spy)
    _run(_Bus())
    # One round-trip dir existed while each table ran, none survived it.
    assert seen_during == [1, 1]


def test_keep_scratch_env_keeps_table_scratch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup(monkeypatch, tmp_path)
    monkeypatch.setenv("OVID2_LEGACY_KEEP_SCRATCH", "1")
    _run(_Bus())
    rt_root = tmp_path / f"legacy_rt-{_IID}"
    assert len([p for p in rt_root.iterdir() if p.name.startswith("legacy_rt_")]) == 2


def test_table_waits_for_the_tables_its_fixes_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``a``'s fixes read ``mapped_b.csv``: ``a`` is published after ``b`` is mapped."""
    published: list[str] = []
    plan = fix_stage.FixPlan(inputs={"a": frozenset({"b"}), "b": frozenset()}, deferred=frozenset())
    _setup(monkeypatch, tmp_path, plan=plan, published=published)
    bus = _Bus()
    result = _run(bus)
    assert sorted(result.succeeded) == ["a", "b"]
    trace = _trace(bus)
    a_wait = next(
        e
        for e in bus.events
        if e.payload.get("table") == "a" and e.payload.get("extra", {}).get("reason")
    )
    assert a_wait.payload["extra"]["reason"] == "mapping of b"
    # ``a`` was not fixed before ``b`` was mapped, and ``b`` waits for no one.
    assert trace.index(("stage.progress", "b", "map:waiting")) < trace.index(
        ("stage.progress", "a", "fix:active")
    )
    assert published == ["a", "b"]


def test_multi_table_outputs_publish_after_the_multi_table_fixes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    published: list[str] = []
    order: list[str] = []
    plan = fix_stage.FixPlan(inputs={"a": frozenset(), "b": frozenset()}, deferred=frozenset({"a"}))
    _setup(monkeypatch, tmp_path, plan=plan, published=published)
    monkeypatch.setattr(
        fix_stage,
        "run_multi_table_fixes",
        lambda *_a, **_k: order.append("multi:" + ",".join(published)),
    )
    bus = _Bus()
    result = _run(bus)
    assert sorted(result.succeeded) == ["a", "b"]
    # ``b`` was already in the output when the multi-table fixes ran; ``a`` after.
    assert order == ["multi:b"]
    assert published == ["b", "a"]
    reasons = [
        e.payload["extra"].get("reason")
        for e in bus.events
        if e.payload.get("table") == "a" and isinstance(e.payload.get("extra"), dict)
    ]
    assert "multi-table fixes" in reasons


def test_only_one_table_is_ever_active_with_dependencies(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from ovid2.web.services.run_items_svc import fold_events

    plan = fix_stage.FixPlan(
        inputs={"a": frozenset({"b"}), "b": frozenset()}, deferred=frozenset({"b"})
    )
    _setup(monkeypatch, tmp_path, plan=plan)
    bus = _Bus()
    _run(bus)
    seen: list[dict[str, Any]] = []
    for e in bus.events:
        seen.append(e.to_json_dict())
        running = [r.item for r in fold_events(seen) if r.status == "running"]
        assert len(running) <= 1, running
    final = {r.item: r for r in fold_events(seen)}
    assert final["a"].status == final["b"].status == "completed"


class _MissingInput:
    INPUT_GLOB = "*PREVENTABLE*"

    def format(self, _df: Any) -> str:
        raise FileNotFoundError("[PATH_NOT_FOUND] Path does not exist: /in/*PREVENTABLE*")

    def missing_input_reason(self) -> str:
        return "no input file matches *PREVENTABLE* in the batch folder"


def test_table_without_input_is_skipped_not_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup(monkeypatch, tmp_path)
    bus = _Bus()
    result = runner.run_legacy_pipeline(
        engine=object(),  # type: ignore[arg-type]
        spark=None,  # type: ignore[arg-type]
        pipeline="demo",
        batch_id="in/b1",
        tables=["a", "b"],
        transformations=[],
        transformation_names=["format", "map", "fix"],
        input_address=object(),  # type: ignore[arg-type]
        output_address=object(),  # type: ignore[arg-type]
        input_address_name="in",
        bus=bus,
        instance_id=_IID,
        load_formatter=lambda _p, table, **_k: _MissingInput() if table == "b" else _Formatter(),
    )
    assert result.succeeded == ["a"]
    assert result.failed == {}
    assert "PREVENTABLE" in result.skipped["b"]
    kinds = [(e.kind, e.payload.get("table")) for e in bus.events if e.kind.startswith("table.")]
    assert ("table.skipped", "b") in kinds and ("table.failed", "b") not in kinds


def test_other_formatter_errors_still_fail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class _Broken(_MissingInput):
        def missing_input_reason(self) -> None:  # type: ignore[override]
            return None

    _setup(monkeypatch, tmp_path)
    result = runner.run_legacy_pipeline(
        engine=object(),  # type: ignore[arg-type]
        spark=None,  # type: ignore[arg-type]
        pipeline="demo",
        batch_id="in/b1",
        tables=["a", "b"],
        transformations=[],
        transformation_names=["format", "map", "fix"],
        input_address=object(),  # type: ignore[arg-type]
        output_address=object(),  # type: ignore[arg-type]
        input_address_name="in",
        bus=_Bus(),
        instance_id=_IID,
        load_formatter=lambda _p, table, **_k: _Broken() if table == "b" else _Formatter(),
    )
    assert "b" in result.failed and not result.skipped
