"""Short-lived service tokens (``ovid2 selftest``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovid2.web.auth import service_token
from ovid2.web.auth.roles import Role


@pytest.fixture()
def secrets_dir(isolated_xdg: Path) -> Path:
    return isolated_xdg / "config" / "ovid2" / "secrets.d"


def test_minted_token_verifies_until_removed(secrets_dir: Path) -> None:
    token, digest = service_token.add_token(Role.PIPELINE_OPERATOR, actor="test")
    stored = secrets_dir / f"{service_token.EPHEMERAL_SECRET_NAME}.json"
    assert stored.stat().st_mode & 0o777 == 0o600
    assert token not in stored.read_text(encoding="utf-8")  # only the digest is stored
    assert service_token.verify_token(token) == Role.PIPELINE_OPERATOR
    assert service_token.token_workspaces(token) == ("default",)
    assert service_token.remove_token(digest, actor="test")
    assert service_token.verify_token(token) is None
    assert not stored.exists()  # the last token removes the file
    assert not service_token.remove_token(digest, actor="test")


def test_expired_token_is_ignored_and_pruned(
    secrets_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token, _ = service_token.add_token(Role.PIPELINE_OPERATOR, actor="test", ttl_seconds=60)
    real = service_token.time.time
    monkeypatch.setattr(service_token.time, "time", lambda: real() + 61)
    assert service_token.verify_token(token) is None
    service_token.add_token(Role.PIPELINE_OPERATOR, actor="test")
    stored = json.loads(
        (secrets_dir / f"{service_token.EPHEMERAL_SECRET_NAME}.json").read_text(encoding="utf-8")
    )
    assert len(stored) == 1  # the expired entry was dropped on the next mint


def test_lifetime_is_capped_and_admin_is_refused(secrets_dir: Path) -> None:
    with pytest.raises(ValueError, match="system_admin"):
        service_token.add_token(Role.SYSTEM_ADMIN, actor="test")
    with pytest.raises(ValueError, match="positive"):
        service_token.add_token(Role.PIPELINE_OPERATOR, actor="test", ttl_seconds=0)
    _, digest = service_token.add_token(Role.PIPELINE_OPERATOR, actor="test", ttl_seconds=10**9)
    packed = service_token._load_ephemeral_raw()[digest]
    expires = service_token._unpack(packed)[1]
    assert expires <= service_token.time.time() + service_token.MAX_EPHEMERAL_TTL_SECONDS + 1


def test_operator_token_map_is_never_rewritten(secrets_dir: Path) -> None:
    secrets_dir.mkdir(parents=True, exist_ok=True)
    main = secrets_dir / f"{service_token.SECRET_NAME}.json"
    main.write_text(json.dumps({"a" * 64: {"role": "viewer", "workspaces": ["lab"]}}))
    main.chmod(0o600)
    before = main.read_bytes()
    token, digest = service_token.add_token(Role.PIPELINE_OPERATOR, actor="test")
    assert service_token.verify_token(token) == Role.PIPELINE_OPERATOR
    service_token.remove_token(digest, actor="test")
    assert main.read_bytes() == before
