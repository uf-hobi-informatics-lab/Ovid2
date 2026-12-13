"""Applying settings profiles through the real store writers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ovid2.profiles import apply as profile_apply
from ovid2.profiles import capture, checks, store
from ovid2.profiles.model import ProfileError
from ovid2.web import db as web_db
from ovid2.web.services import profiles_svc, settings_svc

pytestmark = pytest.mark.unit


@pytest.fixture()
def root(isolated_xdg: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for var in ("OVID2_PROFILES_DIR", "OVID2_LLMS_DIR", "OVID2_WEB_BIND", "OVID2_MCP_BIND"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OVID2_DEPLOYMENT", "production")
    settings_svc.invalidate_cache()
    return isolated_xdg / "config" / "ovid2"


def _doc(**sections: Any) -> dict[str, Any]:
    return {"ovid2_profile": 1, **sections}


def _apply(name: str, doc: dict[str, Any], **kwargs: Any) -> Any:
    return profile_apply.apply(
        name,
        doc,
        writers=profiles_svc.SvcWriters(),
        known_secret_names=checks.visible_secret_names(),
        actor="test",
        **kwargs,
    )


_LAB = {
    "settings": {"ui": {"display_timezone": "UTC"}, "defaults": {"engine": "quack"}},
    "runtime": {"web": {"bind": "127.0.0.1:8123"}},
    "workspaces": {
        "default": {
            "engines": {"quack": {"type": "duckdb", "args": {}}},
            "connections": {"local": {"type": "disc", "args": {"host_path": "/srv/x"}}},
            "addresses": {"in": {"connection": "local", "location": {"path": "in"}}},
        }
    },
}


def test_capture_of_a_fresh_install_diffs_to_nothing(root: Path) -> None:
    doc = capture.capture()
    pre = profile_apply.preview(doc, known_secret_names=set())
    assert pre.issues == []
    assert pre.changes == []


def test_apply_writes_every_store_and_is_idempotent(root: Path) -> None:
    result = _apply("lab", _doc(**_LAB))
    assert result.applied, result.issues or result.error
    assert json.loads((root / "engines" / "quack.json").read_text())["type"] == "duckdb"
    assert json.loads((root / "connections" / "local.json").read_text())["args"] == {
        "host_path": "/srv/x"
    }
    assert json.loads((root / "configs" / "in.json").read_text())["connection"] == "local"
    saved = json.loads((root / "settings.json").read_text())
    assert saved["ui"]["display_timezone"] == "UTC"
    assert saved["auth"]["enabled"] is None
    assert "OVID2_WEB_BIND=127.0.0.1:8123" in (root / "web.env").read_text()
    assert result.restart == ("web",)
    assert result.snapshot and result.snapshot.startswith("auto-")

    active = store.get_active()
    assert active is not None and active.name == "lab"
    assert profile_apply.drifted() is False
    assert profile_apply.preview(_doc(**_LAB), known_secret_names=set()).changes == []

    with web_db.connect() as conn:
        actions = [r[0] for r in conn.execute("SELECT action FROM web_audit ORDER BY rowid")]
    assert actions[-1] == "profile.applied"
    assert "settings.saved" in actions


def test_drift_is_detected_after_a_manual_edit(root: Path) -> None:
    assert _apply("lab", _doc(**_LAB)).applied
    path = root / "engines" / "quack.json"
    path.write_text(json.dumps({"type": "duckdb", "args": {"threads": 2}}), encoding="utf-8")
    assert profile_apply.drifted() is True


def test_switching_back_to_the_snapshot_restores_settings(root: Path) -> None:
    first = _apply("lab", _doc(**_LAB))
    snapshot = store.read_profile(first.snapshot).doc
    assert snapshot is not None
    assert _apply(first.snapshot, snapshot).applied
    settings_svc.invalidate_cache()
    assert settings_svc.get_settings().ui.display_timezone == "America/New_York"


def test_sign_in_cannot_be_switched_off_without_confirmation(root: Path) -> None:
    doc = _doc(settings={"auth": {"enabled": False}})
    refused = _apply("open", doc)
    assert not refused.applied
    assert any(i.path == "settings.auth.enabled" for i in refused.issues)
    assert not (root / "settings.json").exists()
    assert _apply("open", doc, confirm_auth_off=True).applied
    assert json.loads((root / "settings.json").read_text())["auth"]["enabled"] is False


def test_omitting_auth_keeps_the_live_auth_block(root: Path) -> None:
    assert _apply(
        "open", _doc(settings={"auth": {"enabled": False}}), confirm_auth_off=True
    ).applied
    assert _apply("tz", _doc(settings={"ui": {"display_timezone": "UTC"}})).applied
    assert json.loads((root / "settings.json").read_text())["auth"]["enabled"] is False


def test_network_bind_without_sign_in_is_a_blocker_with_no_override(root: Path) -> None:
    doc = _doc(settings={"auth": {"enabled": False}}, runtime={"web": {"bind": "0.0.0.0:8090"}})
    result = _apply("exposed", doc, confirm_auth_off=True)
    assert not result.applied
    assert any(i.path == "runtime.web.bind" and i.severity == "blocker" for i in result.issues)
    assert not (root / "web.env").exists()


def test_missing_secret_file_blocks_and_inline_secret_is_an_error(root: Path) -> None:
    conn = {"type": "disc", "args": {"host_path": "/srv/x"}, "secret_ref": "absent"}
    blocked = _apply("s", _doc(workspaces={"default": {"connections": {"c": conn}}}))
    assert not blocked.applied
    assert [i.severity for i in blocked.issues] == ["blocker"]

    inline = {"type": "snowflake", "args": {"account": "a", "user": "u", "password": "hunter2!"}}
    pre = profile_apply.preview(
        _doc(workspaces={"default": {"connections": {"c": inline}}}), known_secret_names=set()
    )
    assert any(i.path.endswith("args.password") and i.severity == "error" for i in pre.issues)
    assert not (root / "connections" / "c.json").exists()


def test_bad_resource_arguments_are_caught_before_any_write(root: Path) -> None:
    doc = _doc(
        settings={"ui": {"display_timezone": "UTC"}},
        workspaces={"default": {"connections": {"c": {"type": "disc", "args": {}}}}},
    )
    result = _apply("bad", doc)
    assert not result.applied
    assert any("host_path" in i.message for i in result.issues)
    assert not (root / "settings.json").exists()
    assert result.snapshot is None


def test_stale_preview_is_refused(root: Path) -> None:
    result = _apply("lab", _doc(**_LAB), expected_preview_sha="not-the-current-one")
    assert not result.applied
    assert any("Preview again" in i.message for i in result.issues)


def test_a_failed_write_rolls_back_to_the_snapshot(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _apply("base", _doc(settings={"ui": {"display_timezone": "UTC"}})).applied

    def boom(self: Any, runtime: dict[str, Any], *, actor: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(profiles_svc.SvcWriters, "write_runtime", boom)
    doc = _doc(
        settings={"ui": {"display_timezone": "Europe/Paris"}},
        runtime={"web": {"bind": "127.0.0.1:9"}},
    )
    result = _apply("next", doc)
    assert not result.applied
    assert result.error and "disk full" in result.error
    assert result.rolled_back
    assert json.loads((root / "settings.json").read_text())["ui"]["display_timezone"] == "UTC"
    active = store.get_active()
    assert active is not None and active.name == "base"


def test_store_names_snapshots_and_delete_rules(root: Path) -> None:
    with pytest.raises(ProfileError):
        store.validate_name("../etc")
    assert _apply("lab", _doc(**_LAB)).applied
    store.write_profile("lab", "ovid2_profile: 1\n")
    with pytest.raises(ProfileError):
        store.delete_profile("lab")
    for n in range(store.KEEP_SNAPSHOTS + 3):
        store.write_snapshot(f"p{n:02d}", {"ovid2_profile": 1})
    autos = [n for n in store.list_profiles() if n.startswith(store.AUTO_PREFIX)]
    assert len(autos) <= store.KEEP_SNAPSHOTS + 1
    assert store.list_profiles(include_auto=False) == ["lab"]
