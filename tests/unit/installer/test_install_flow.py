"""The installer's deployment catalogue, question flow and line-mode interface."""

from __future__ import annotations

import ast
import io
from pathlib import Path

import pytest

from ovid2.installer import deployments, samples, trial
from ovid2.installer.flow import QUESTIONS, FlowEngine
from ovid2.installer.flow import questions as questions_module
from ovid2.installer.plain import Cancelled, PlainUI
from ovid2.installer.theme import ColorDepth
from ovid2.profiles.schema import DEPLOYMENTS as SCHEMA_DEPLOYMENTS
from ovid2.profiles.schema import validate_doc


def test_catalogue_is_closed_and_matches_the_profile_schema() -> None:
    ids = deployments.ids()
    assert len(set(ids)) == len(ids)
    assert set(ids) == set(SCHEMA_DEPLOYMENTS)
    for spec in deployments.DEPLOYMENTS:
        assert spec.flags <= deployments.FLAGS, spec.id
    assert deployments.ids()[0] == "trial"
    for question in QUESTIONS:
        assert question.needs <= deployments.FLAGS, question.id


def test_questions_never_branch_on_a_deployment_name() -> None:
    """Relevance comes from flags: no deployment id appears as a literal in a comparison."""
    tree = ast.parse(Path(questions_module.__file__).read_text(encoding="utf-8"))
    literals = {
        node.value
        for compare in ast.walk(tree)
        if isinstance(compare, ast.Compare)
        for node in ast.walk(compare)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert not literals & set(deployments.ids())


def test_trial_flow_asks_name_and_test_then_finishes() -> None:
    engine = FlowEngine()
    assert engine.current().id == "deployment"  # type: ignore[union-attr]
    assert engine.answer("trial") is None
    assert engine.current().id == "name"  # type: ignore[union-attr]
    assert engine.answer("Not A Name") is not None
    assert engine.answer("demo") is None
    assert engine.current().id == "run_selftest"  # type: ignore[union-attr]
    assert engine.answer(False) is None
    assert engine.done
    assert engine.install_block() == {"deployment": "trial", "run_selftest": False}
    assert engine.progress() == (3, 3)


def test_back_forgets_the_last_answer_and_changes_relevance() -> None:
    engine = FlowEngine()
    engine.answer("dev")
    assert [q.id for q in engine.relevant()] == [
        "deployment",
        "name",
        "code",
        "material",
        "dev_image",
        "mcp",
        "alias",
        "start_now",
    ]
    assert engine.default(engine.current()) == "dev"  # type: ignore[arg-type]
    assert engine.back()
    assert engine.current().id == "deployment"  # type: ignore[union-attr]
    assert not engine.back()


def test_a_deployment_that_is_not_ready_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    import dataclasses

    from ovid2.installer import deployments

    real = deployments.get
    monkeypatch.setattr(
        deployments, "get", lambda ident: dataclasses.replace(real(ident), ready=ident != "system")
    )
    engine = FlowEngine()
    assert "not available" in (engine.answer("system") or "")
    assert FlowEngine(answers={"deployment": "system"}).preset_errors
    assert engine.answer("trial") is None


def test_every_deployment_is_carried_out_by_this_version() -> None:
    from ovid2.installer import deployments

    assert all(spec.ready for spec in deployments.DEPLOYMENTS)


def _ui(replies: list[str], *, assume_yes: bool = False) -> tuple[PlainUI, io.StringIO]:
    out = io.StringIO()
    feed = iter(replies)

    def reader(_prompt: str) -> str:
        try:
            return next(feed)
        except StopIteration as exc:
            raise EOFError from exc

    return PlainUI(depth=ColorDepth.MONO, assume_yes=assume_yes, out=out, reader=reader), out


def test_plain_flow_takes_numbers_defaults_help_and_back() -> None:
    ui, out = _ui(["?", "1", "b", "1", "", "n"])
    answers = ui.run_flow(FlowEngine())
    assert answers == {"deployment": "trial", "name": "trial", "run_selftest": False}
    text = out.getvalue()
    assert "A quick test is a complete Ovid2" in text  # the help line
    assert "Single user" in text
    assert "\x1b[" not in text  # mono: no colour escapes


def test_plain_flow_unattended_takes_defaults_and_stops_on_a_bad_preset() -> None:
    ui, _ = _ui([], assume_yes=True)
    assert ui.run_flow(FlowEngine()) == {
        "deployment": "trial",
        "name": "trial",
        "run_selftest": True,
    }
    ui, _ = _ui([], assume_yes=True)
    with pytest.raises(Cancelled):
        ui.run_flow(FlowEngine(answers={"name": "Bad Name"}))


def test_quitting_raises_cancelled() -> None:
    ui, _ = _ui(["q"])
    with pytest.raises(Cancelled):
        ui.run_flow(FlowEngine())


def test_trial_profile_is_a_valid_profile_and_holds_no_secret(tmp_path: Path) -> None:
    doc = trial.build_profile("demo", tmp_path, 8123)
    assert validate_doc(doc) == []
    assert doc["install"]["deployment"] == "trial"
    assert doc["runtime"]["execution_mode"] == "inprocess"
    assert doc["runtime"]["web"]["bind"].startswith("127.0.0.1:")
    assert "auth" not in doc["settings"]  # sign-in is left as the secure default: on
    resources = doc["workspaces"]["default"]
    assert set(resources["addresses"]) == {samples.INPUT_ADDRESS, samples.OUTPUT_ADDRESS}


def test_trial_environment_is_production_mode_and_self_contained(tmp_path: Path) -> None:
    env = trial.trial_env(tmp_path, name="demo", port=8123, mcp_port=8124)
    assert "OVID2_DEPLOYMENT" not in env
    assert "OVID2_DEV_INSTANCE" not in env
    assert env["OVID2_EXECUTION_MODE"] == "inprocess"
    assert env["OVID2_WEB_BIND"] == "127.0.0.1:8123"
    for var in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        assert Path(env[var]).is_relative_to(tmp_path)
    assert Path(env["OVID2_PIPELINE_PACKAGES_DIR"]).is_relative_to(tmp_path)


def test_every_help_key_is_a_manual_page() -> None:
    from importlib import resources

    manual = resources.files("ovid2.resources.manual")
    keys = {q.help_key for q in QUESTIONS} | {d.help_key for d in deployments.DEPLOYMENTS}
    missing = sorted(k for k in keys if not manual.joinpath(f"{k}.md").is_file())
    assert not missing


def test_purge_with_yes_removes_without_asking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    from ovid2.installer import install

    calls: list[bool] = []
    monkeypatch.setattr(
        trial,
        "stop",
        lambda name, root, purge=False: calls.append(purge) or trial.status(name, root),
    )
    args = argparse.Namespace(trial_action="down", name="demo", root=str(tmp_path), purge=True)
    ui, out = _ui([], assume_yes=True)
    assert install._trial_entry(args, ui) == 0
    assert calls == [True] and "removed" in out.getvalue()

    args = argparse.Namespace(trial_action="down", name="demo", root=str(tmp_path), purge=True)
    ui, out = _ui(["n"])
    assert install._trial_entry(args, ui) == 0
    assert calls == [True, False] and "removed" not in out.getvalue()
