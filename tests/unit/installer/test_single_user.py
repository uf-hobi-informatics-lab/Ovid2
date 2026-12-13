"""Single-user deployment: the questions, the profile they give, and the place."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from ovid2.installer import deployments, install, instance, launch
from ovid2.installer.flow import FlowEngine
from ovid2.installer.flow import questions as flow_questions
from ovid2.profiles.schema import validate_doc


def _walk(preset: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """Answer every question with its default; return the ids asked and the answers."""
    engine = FlowEngine(answers=preset)
    assert not engine.preset_errors, engine.preset_errors
    asked = []
    while (question := engine.current()) is not None:
        asked.append(question.id)
        assert engine.answer(engine.default(question)) is None, question.id
    return asked, dict(engine.answers)


def test_single_user_is_offered_and_flags_stay_closed() -> None:
    spec = deployments.get("user")
    assert spec.ready and spec.limits
    for known in deployments.DEPLOYMENTS:
        assert known.flags <= deployments.FLAGS, known.id
    assert all(question.needs <= deployments.FLAGS for question in flow_questions.QUESTIONS)


def test_questions_follow_the_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flow_questions, "docker_available", lambda: True)
    asked, answers = _walk({"deployment": "user"})
    assert asked == ["name", "location", "exposure", "port", "execution", "image", "packs"]
    assert answers["name"] == "main" and answers["execution"] == "container"

    asked, answers = _walk({"deployment": "user", "location": "folder", "execution": "inprocess"})
    assert asked == ["name", "root", "exposure", "port", "packs", "samples", "run_selftest"]
    assert answers["root"] == "~/ovid2-main"

    asked, _ = _walk({"deployment": "user", "execution": "inprocess", "samples": False})
    assert "run_selftest" not in asked  # nothing to test without the samples

    asked, _ = _walk({"deployment": "trial"})
    assert asked == ["name", "run_selftest"]  # the quick test is unchanged


def test_container_runs_need_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flow_questions, "docker_available", lambda: False)
    engine = FlowEngine(answers={"deployment": "user", "execution": "container"})
    assert "execution" in engine.preset_errors
    _asked, answers = _walk({"deployment": "user"})
    assert answers["execution"] == "inprocess"
    choice = next(c for c in flow_questions._execution_choices({}) if c.value == "container")
    assert choice.disabled


@pytest.mark.parametrize(
    ("question", "value", "ok"),
    [
        ("port", "8088", True),
        ("port", "80", False),
        ("port", "abc", False),
        ("root", "relative/path", False),
        ("root", "/definitely/not/here/x", False),
        ("packs", "", True),
        ("packs", "no_such_pack", False),
    ],
)
def test_answers_are_checked(question: str, value: str, ok: bool) -> None:
    spec = next(q for q in flow_questions.QUESTIONS if q.id == question)
    assert spec.validate is not None
    assert (spec.validate(value, {}) is None) is ok


def test_profile_from_answers_is_valid_and_keeps_sign_in(tmp_path: Path) -> None:
    place = instance.Place("main", tmp_path / "inst")
    local = instance.build_profile(
        place, {"exposure": "local", "port": "8123", "execution": "inprocess", "packs": ""}
    )
    assert validate_doc(local) == []
    assert local["runtime"]["web"]["bind"] == "127.0.0.1:8123"
    assert local["runtime"]["execution_mode"] == "inprocess"
    assert local["runtime"]["paths"]["pipeline_packages_dir"].startswith(str(place.state_dir))
    assert "ovid2_samples" in local["workspaces"]["default"]["connections"]
    assert "auth" not in local["settings"]  # applying keeps sign-in as it is: on
    assert local["install"] == {"deployment": "user", "prefix": str(place.root)}

    shared = instance.build_profile(
        instance.Place("main"), {"exposure": "network", "port": "9000", "execution": "container"}
    )
    assert validate_doc(shared) == []
    assert shared["runtime"]["web"]["bind"] == "0.0.0.0:9000"
    assert shared["runtime"]["execution_mode"] == "container"
    assert "paths" not in shared["runtime"]
    assert "connections" not in shared["workspaces"]["default"]
    assert "prefix" not in shared["install"]


def test_place_in_a_folder_is_self_contained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OVID2_DEPLOYMENT", "dev")
    place = instance.Place("main", tmp_path / "inst")
    env = place.base_env()
    assert env["XDG_CONFIG_HOME"] == str(tmp_path / "inst" / "config")
    assert "OVID2_DEPLOYMENT" not in env  # an installed Ovid2 is production mode
    assert "OVID2_WEB_BIND" not in env  # the bind comes from the applied profile
    assert place.config_dir == tmp_path / "inst" / "config" / "ovid2"
    assert place.control_dir == tmp_path / "inst" and not place.exists

    place.config_dir.mkdir(parents=True)
    from ovid2.profiles import envfile

    envfile.write_runtime(
        {"web": {"bind": "127.0.0.1:8123", "public_url": "http://127.0.0.1:8123"}},
        place.config_dir / "web.env",
    )
    assert place.env()["OVID2_WEB_BIND"] == "127.0.0.1:8123"
    assert instance.status(place).url == "http://127.0.0.1:8123"


def test_account_place_never_claims_to_be_a_dev_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OVID2_DEPLOYMENT", "dev")
    env = instance.Place("main").base_env()
    assert "OVID2_DEPLOYMENT" not in env
    assert instance.Place("main").label == "your account"


def test_start_refuses_before_a_profile_was_applied(tmp_path: Path) -> None:
    with pytest.raises(instance.InstanceError, match="No settings profile"):
        instance.start(instance.Place("main", tmp_path / "empty"))


def _args(**over: Any) -> argparse.Namespace:
    base = {"deployment": None, "name": None, "skip_test": False, "set": None, "resume": False,
            "from_trial": None, "root": None}  # fmt: skip
    return argparse.Namespace(**{**base, **over})


def test_answers_given_in_advance_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(install, "_state_path", lambda: tmp_path / "answers.json")
    preset = install._preset(_args(deployment="user", set=["port=9001", "samples=no"]))
    assert preset == {"deployment": "user", "port": "9001", "samples": False}
    with pytest.raises(SystemExit, match="no such question"):
        install._preset(_args(set=["bogus=1"]))

    assert install._preset(_args(from_trial="demo"))["deployment"] == "user"

    install._save_state({"deployment": "user", "name": "kept"})
    assert (tmp_path / "answers.json").stat().st_mode & 0o777 == 0o600
    assert install._preset(_args(resume=True)) == {"deployment": "user", "name": "kept"}
    assert install._preset(_args()) == {}
    (tmp_path / "answers.json").write_text("not json")
    assert install._preset(_args(resume=True)) == {}


def test_place_comes_from_root_or_answers(tmp_path: Path) -> None:
    answers = {"name": "main", "location": "folder", "root": str(tmp_path / "a")}
    assert install._place(answers, _args()).root == tmp_path / "a"
    assert install._place(answers, _args(root=str(tmp_path / "b"))).root == tmp_path / "b"
    assert install._place({"name": "main", "location": "account"}, _args()).root is None


def test_launch_reads_the_name_and_probes(tmp_path: Path) -> None:
    root = tmp_path / "inst"
    profiles = root / "config" / "ovid2" / "profiles"
    profiles.mkdir(parents=True)
    (profiles / ".active.json").write_text(json.dumps({"name": "staging"}))
    place = launch._place(argparse.Namespace(root=str(root)))
    assert (place.name, place.root) == ("staging", root)
    assert launch.probe("") == (False, "no address configured")
    ok, said = launch.probe("http://127.0.0.1:9", timeout=1)
    assert not ok and said.startswith("does not answer")
