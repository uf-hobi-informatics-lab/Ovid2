"""systemd units and the privileged plan of a system installation."""

from __future__ import annotations

import copy
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ovid2.installer import units
from ovid2.installer.flow import FlowEngine
from ovid2.installer.flow import questions as flow_questions


def _plan() -> units.Plan:
    return units.system_plan(
        user="ovid2",
        ovid2_bin="/opt/ovid2/bin/ovid2",
        services=("web", "worker"),
        profile_name="main",
        profile_yaml="ovid2_profile: 1\nname: main\n",
        env_text="OVID2_WEB_BIND=127.0.0.1:8088\n",
    )


@pytest.mark.parametrize("service", sorted(units.SERVICES))
def test_system_units_render_and_can_write_their_configuration(service: str) -> None:
    text = units.render_system_unit(service, user="ovid2", ovid2_bin="/opt/ovid2/bin/ovid2")
    assert "@USER@" not in text and "@OVID2_BIN@" not in text
    assert "User=ovid2" in text and "ExecStart=/opt/ovid2/bin/ovid2 " in text
    assert "OVID2_DEPLOYMENT=production" in text
    writable = next(line for line in text.splitlines() if line.startswith("ReadWritePaths="))
    assert "/etc/ovid2" in writable.split("=", 1)[1].split()  # settings are saved from the panel
    assert "ProtectHome=true" in text


def test_a_program_under_home_stays_visible_to_the_unit() -> None:
    text = units.render_system_unit("web", user="ovid2", ovid2_bin="/home/ops/venv/bin/ovid2")
    assert "ProtectHome=read-only" in text and "ProtectHome=true" not in text


def test_user_unit_selects_the_installation_and_reads_its_profile(tmp_path: Path) -> None:
    text = units.render_user_unit(
        "worker",
        name="main",
        python="/opt/venv/bin/python",
        env_file=tmp_path / "web.env",
        environment={"XDG_CONFIG_HOME": str(tmp_path / "config"), "OVID2_X": "a b"},
        working_dir=tmp_path,
    )
    assert units.user_unit_name("worker", "main") == "ovid2-main-worker.service"
    assert "ExecStart=/opt/venv/bin/python -m ovid2.cli web-worker" in text
    assert f"EnvironmentFile=-{tmp_path / 'web.env'}" in text
    assert "Environment=OVID2_X='a b'" in text
    assert "After=network-online.target ovid2-main-web.service" in text
    assert "WantedBy=default.target" in text and "User=" not in text


def test_plan_round_trips_and_is_pinned_by_its_digest() -> None:
    plan = _plan()
    doc = plan.as_dict()
    again = units.validate_plan(doc)
    assert again.ops == plan.ops
    assert units.plan_sha256(plan) == units.plan_sha256(doc) == units.plan_sha256(again)
    kinds = [op.kind for op in plan.ops]
    assert kinds[0] == "user" and kinds[-3:] == ["systemctl"] * 3
    assert kinds.index("run_as") > kinds.index(
        "file"
    )  # the profile is on disk before it is applied
    changed = copy.deepcopy(doc)
    changed["ops"][1]["mode"] = "0777"
    assert units.plan_sha256(changed) != units.plan_sha256(doc)


def _with(doc: dict[str, Any], index: int, **change: Any) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    out["ops"][index].update(change)
    return out


def test_only_ovid2s_own_operations_and_paths_are_accepted() -> None:
    doc = _plan().as_dict()
    kinds = [op["kind"] for op in doc["ops"]]
    a_file, a_run, a_ctl = kinds.index("file"), kinds.index("run_as"), kinds.index("systemctl")
    bad = [
        _with(doc, a_file, target="/etc/passwd"),
        _with(doc, a_file, target="/etc/ovid2/../shadow"),
        _with(doc, a_file, target="/etc/systemd/system/sshd.service"),
        _with(doc, a_file, owner="root2"),
        _with(doc, a_file, mode="777"),
        _with(doc, a_run, args=["web", "reset-break-glass"]),
        _with(doc, a_run, target="root"),
        _with(doc, a_ctl, args=["stop", "sshd.service"]),
        _with(doc, a_ctl, args=["enable", "sshd.service"]),
        _with(doc, 0, target="someone"),
        _with(doc, 0, kind="shell"),
        {**doc, "user": "root"},
        {**doc, "ovid2_bin": "ovid2"},
        {**doc, "ovid2_system_plan": 2},
    ]
    for candidate in bad:
        with pytest.raises(units.PlanError):
            units.validate_plan(candidate)


def test_plan_as_a_script_is_valid_shell() -> None:
    script = units.plan_script(_plan())
    assert script.startswith("#!/bin/sh") and "set -eu" in script
    assert "useradd --system" in script and "runuser -u ovid2 --" in script
    assert "XDG_CONFIG_HOME=/etc" in script
    shell = shutil.which("sh")
    if shell:
        done = subprocess.run(
            [shell, "-n"], input=script, text=True, capture_output=True, check=False
        )
        assert done.returncode == 0, done.stderr


def test_dry_run_changes_nothing_and_a_real_run_needs_root() -> None:
    plan = _plan()
    lines = units.apply_plan(plan, dry_run=True)
    assert len(lines) == len(plan.ops) and all(line.startswith("would: ") for line in lines)
    if os.geteuid() != 0:
        with pytest.raises(units.PlanError, match="needs root"):
            units.apply_plan(plan)


def test_system_flow_asks_for_the_account_not_for_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flow_questions, "docker_available", lambda: True)
    engine = FlowEngine(answers={"deployment": "system"})
    asked = []
    while (question := engine.current()) is not None:
        asked.append(question.id)
        assert engine.answer(engine.default(question)) is None
    assert asked == ["name", "service_user", "exposure", "port", "execution", "image", "packs"]
    assert engine.answers["service_user"] == "ovid2"
    check = next(q for q in flow_questions.QUESTIONS if q.id == "service_user").validate
    assert check is not None and check("root", {}) and check("Bad Name", {})
    assert engine.install_block()["service_user"] == "ovid2"


def test_the_service_account_gets_a_cache_directory() -> None:
    """A system account has no home: without this ``ovid2 init`` fails as that account."""
    assert units.SYSTEM_ENV["XDG_CACHE_HOME"] == "/var/cache"
    plan = units.system_plan(
        user="ovid2",
        ovid2_bin="/opt/ovid2/bin/ovid2",
        services=("web",),
        profile_name="main",
        profile_yaml="ovid2_profile: 1\n",
        env_text="",
    )
    assert any(op.kind == "dir" and op.target == "/var/cache/ovid2" for op in plan.ops)
    unit = units.render_system_unit("web", user="ovid2", ovid2_bin="/opt/ovid2/bin/ovid2")
    assert "XDG_CACHE_HOME=/var/cache" in unit and "/var/cache/ovid2" in unit
