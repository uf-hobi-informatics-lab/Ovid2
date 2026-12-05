"""``fix_stage.fix_plan``: which tables a legacy table's fixes read, and which wait.

The runner publishes each ``legacy_ovid`` table as soon as it is fixed;
this plan (parsed from the vendored ``fixes`` dicts, never executed) says
when that is safe. Pinned on the real vendored acme scripts.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovid2.legacy import fix_stage
from ovid2.legacy.fix_stage import LegacyFixEntry, _referenced_tables

pytestmark = pytest.mark.unit


def _require_vendor_tree() -> None:
    """Skip where the vendored legacy tree is absent (the public mirror)."""
    try:
        present = (fix_stage.vendor_root() / "partners").is_dir()
    except FileNotFoundError:
        present = False
    if not present:
        pytest.skip("legacy vendor tree absent (public mirror: site ports are excluded)")


def test_acme_plan_matches_the_vendored_fixer_scripts() -> None:
    _require_vendor_tree()
    plan = fix_stage.fix_plan("acme")
    # ``remove_unreferenced_provider_fix`` reads six mapped tables.
    assert plan.inputs["provider"] == frozenset(
        {"encounter", "diagnosis", "procedures", "prescribing", "obs_clin", "obs_gen"}
    )
    assert plan.inputs["encounter"] >= {"demographic", "provider"}
    assert plan.inputs["demographic"] == frozenset()
    assert plan.inputs["harvest"] == frozenset()
    # ``loinc_mover_fix`` rewrites lab / obs_* after every table.
    assert plan.deferred == frozenset({"lab_result_cm", "obs_clin", "obs_gen"})
    assert not plan.is_deferred("demographic")


def test_references_in_src_and_hard_coded_harvest() -> None:
    entry = LegacyFixEntry("common", "future_date_to_null_fix", "1.0", "RX_END_DATE", "NotUsed")
    assert _referenced_tables(entry) == {"harvest"}
    entry = LegacyFixEntry(
        "common",
        "remove_unreferenced_provider_fix",
        "1.0",
        "mapped_encounter.csv:PROVIDERID,mapped_obs_gen.csv:OBSGEN_PROVIDERID",
        "NotUsed",
    )
    assert _referenced_tables(entry) == {"encounter", "obs_gen"}


def test_unknown_multi_table_fix_defers_everything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    scripts = tmp_path / "partners" / "demo" / "fixer_scripts"
    scripts.mkdir(parents=True)
    (scripts / "a_fixer.py").write_text("fixes = {}\n", encoding="utf-8")
    (scripts / "multi_tables_fixer.py").write_text(
        'fixes = {"1": {"fix_name": "brand_new_fix", "src1": "x", "src2": "y"}}\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("OVID2_LEGACY_VENDOR_DIR", str(tmp_path))
    plan = fix_stage.fix_plan("demo")
    assert plan.deferred is None and plan.is_deferred("a")


def test_every_vendored_multi_table_fix_declares_its_outputs() -> None:
    _require_vendor_tree()
    """A new multi-table fix must be added to ``MULTI_FIX_OUTPUTS``."""
    root = fix_stage.vendor_root() / "partners"
    names = {
        entry.fix_name
        for script in root.glob("*/fixer_scripts/multi_tables_fixer.py")
        for entry in fix_stage.read_fixes(script)
    }
    assert names <= set(fix_stage.MULTI_FIX_OUTPUTS), names - set(fix_stage.MULTI_FIX_OUTPUTS)


def test_legacy_formatter_missing_input_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import ovid2.config.settings as settings
    from ovid2.legacy.formatter import LegacyFormatter

    monkeypatch.setattr(settings, "LEGACY_SCRATCH_ROOT", tmp_path / "scratch")
    batch = tmp_path / "in" / "20260911"
    batch.mkdir(parents=True)
    (batch / "person.csv").write_text("x\n", encoding="utf-8")

    class _Addr:
        root_path = str(batch)

    class _Ctx:
        input_address = _Addr()
        pipeline = "demo"
        batch_id = "in/20260911"
        spark = None

    def _make(pattern: str) -> LegacyFormatter:
        cls = type("F", (LegacyFormatter,), {"TABLE": "t", "INPUT_GLOB": pattern})
        fmt = cls()
        fmt.set_context(_Ctx())  # type: ignore[arg-type]
        return fmt

    assert _make("*PREVENTABLE*").missing_input_reason() == (
        "no input file matches *PREVENTABLE* in the batch folder"
    )
    assert _make("*person.csv").missing_input_reason() is None
    assert _make("*").missing_input_reason() is None
