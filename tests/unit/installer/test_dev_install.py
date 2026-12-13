"""The guided developer-instance set-up (``ovid2 install`` → Dev)."""

from __future__ import annotations

import argparse
import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from ovid2.cli import dev
from ovid2.installer import dev_install
from ovid2.installer.flow import FlowEngine
from ovid2.installer.plain import PlainUI
from ovid2.installer.theme import ColorDepth


@pytest.fixture()
def dev_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the instance home, lease registry and command folder at ``tmp_path``."""
    monkeypatch.setenv("OVID2_DEV_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OVID2_DEV_REGISTRY", str(tmp_path / "registry"))
    monkeypatch.setenv("OVID2_DEV_PORT_RANGE", "18200-18219")
    monkeypatch.setenv("OVID2_DEV_HOST", "127.0.0.1")
    monkeypatch.setenv("OVID2_BIN_DIR", str(tmp_path / "bin"))
    monkeypatch.delenv("OVID2_MATERIAL_DIR", raising=False)
    return tmp_path


def _ui() -> tuple[PlainUI, io.StringIO]:
    out = io.StringIO()
    return PlainUI(depth=ColorDepth.MONO, assume_yes=True, out=out, reader=lambda _p: ""), out


def _answers(**kw: object) -> dict[str, object]:
    answers: dict[str, object] = {
        "deployment": "dev",
        "name": "feat",
        "code": "installer",
        "material": "own",
        "dev_image": "later",
        "mcp": False,
        "alias": "ovid2-feat",
        "start_now": False,
    }
    answers.update(kw)
    return answers


def test_flow_walks_every_dev_step_and_validates_the_alias(dev_env: Path) -> None:
    engine = FlowEngine()
    assert engine.answer("dev") is None
    assert engine.answer("feat") is None
    assert engine.answer("other") is None
    assert engine.current().id == "python"  # type: ignore[union-attr]
    assert engine.answer(str(dev_env / "nope")) is not None
    assert engine.answer(sys.executable) is None
    assert engine.answer("shared") is None
    assert engine.current().id == "material_dir"  # type: ignore[union-attr]
    assert engine.answer(str(dev_env / "missing")) is not None
    assert engine.answer(str(dev_env)) is None
    assert engine.answer("later") is None
    assert engine.answer(False) is None
    assert engine.default(engine.current()) == "ovid2-feat"  # type: ignore[arg-type]
    assert "main command" in (engine.answer("ovid2") or "")
    assert engine.answer("Not Valid") is not None
    assert engine.answer("ls") is not None  # already a command on PATH
    assert engine.answer("ovid2-feat") is None
    assert engine.answer(True) is None
    assert engine.done


def test_name_of_an_existing_instance_is_refused_unless_its_setup_stopped(dev_env: Path) -> None:
    root = dev.instance_root("feat")
    root.mkdir(parents=True)
    dev.write_meta(root, {"name": "feat"})
    engine = FlowEngine(answers={"deployment": "dev"})
    assert "already exists" in (engine.answer("feat") or "")
    dev.write_meta(root, {"name": "feat", "setup": "incomplete"})
    assert engine.answer("feat") is None


def test_dry_run_shows_the_plan_and_writes_nothing(dev_env: Path) -> None:
    ui, out = _ui()
    code = dev_install.install_dev(ui, _answers(), argparse.Namespace(), dry_run=True)
    assert code == 0
    text = out.getvalue()
    assert "Your dev instance" in text and "What will happen" in text
    assert dev.default_image("feat") in text
    assert not (dev_env / "home").exists()
    assert not (dev_env / "bin").exists()


def test_install_creates_an_isolated_instance_with_its_command(dev_env: Path) -> None:
    ui, out = _ui()
    code = dev_install.install_dev(ui, _answers(), argparse.Namespace(), dry_run=False)
    assert code == 0, out.getvalue()
    root = dev.instance_root("feat")
    meta = dev.read_meta(root)
    assert meta["setup"] == "done"
    assert meta["alias"] == "ovid2-feat"
    assert meta["image"] == dev.default_image("feat")
    assert meta["python"] == sys.executable
    assert meta["material_dir"] == ""
    assert (root / "config" / "ovid2" / "configs").is_dir()

    wrapper = dev_env / "bin" / "ovid2-feat"
    body = wrapper.read_text()
    assert body.startswith("#!/bin/sh\n")
    assert "dev exec feat --" in body
    assert f"OVID2_DEV_HOME={dev_env / 'home'}" in body
    assert stat.S_IMODE(wrapper.stat().st_mode) == 0o755
    assert dev.alias_owner(wrapper) == ("feat", str(dev_env / "home"))
    assert "ovid2 dev up feat" in out.getvalue()  # not started: tells how

    # A second instance cannot take the same command.
    assert "already calls" in (dev.check_alias("ovid2-feat", "other") or "")


def test_the_command_runs_ovid2_inside_the_instance(dev_env: Path) -> None:
    ui, _ = _ui()
    assert dev_install.install_dev(ui, _answers(), argparse.Namespace(), dry_run=False) == 0
    import subprocess

    env = dict(os.environ)

    done = subprocess.run(
        [str(dev_env / "bin" / "ovid2-feat"), "dev", "env", "feat"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    root = dev.instance_root("feat")
    assert f"export XDG_STATE_HOME={root / 'state'}" in done.stdout


def test_a_failed_preflight_stops_before_anything_is_created(
    dev_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dev_install.questions, "docker_available", lambda: False)
    ui, out = _ui()
    code = dev_install.install_dev(
        ui, _answers(dev_image="tag"), argparse.Namespace(), dry_run=False
    )
    assert code == 2
    assert "Docker was not found" in out.getvalue()
    assert not dev.instance_root("feat").exists()


def test_meta_written_by_the_installer_survives_dev_up(
    dev_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ui, _ = _ui()
    assert dev_install.install_dev(ui, _answers(mcp=True), argparse.Namespace(), dry_run=False) == 0
    spawned: list[list[str]] = []

    def fake_spawn(argv: list[str], **_kw: object) -> int:
        spawned.append(argv)
        return os.getpid()

    monkeypatch.setattr(dev, "_spawn", fake_spawn)
    monkeypatch.setattr(dev, "_wait_listening", lambda *a, **k: True)
    monkeypatch.setattr(dev, "_ensure_image", lambda image: None)
    args = argparse.Namespace(
        name="feat", port=None, host=None, image=None, no_worker=False, mcp=False, timeout=5.0
    )
    assert dev._cmd_up(args) == 0
    meta = json.loads((dev.instance_root("feat") / "instance.json").read_text())
    assert meta["alias"] == "ovid2-feat" and meta["setup"] == "done"
    assert set(meta["pids"]) == {"web", "worker", "mcp"}  # mcp remembered from the install
    assert any("mcp" in argv for argv in spawned)
