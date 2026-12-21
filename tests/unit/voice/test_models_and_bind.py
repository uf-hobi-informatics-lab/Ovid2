"""Model paths / fetch and the loopback-only bind rule of ``ovid2.voice``."""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path

import pytest

from ovid2.voice import models, server
from ovid2.voice.models import (
    MODELS_DIR_ENV,
    ModelFetchError,
    fetch_models,
    kokoro_paths,
    missing_models,
    models_dir,
    whisper_dir,
)

# --------------------------------------------------------------------------- paths


def test_models_dir_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(MODELS_DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert models_dir() == tmp_path / "xdg" / "ovid2" / "voice-models"
    monkeypatch.setenv(MODELS_DIR_ENV, str(tmp_path / "env"))
    assert models_dir() == tmp_path / "env"
    assert models_dir(tmp_path / "flag") == tmp_path / "flag"


def test_models_dir_falls_back_to_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(MODELS_DIR_ENV, raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert models_dir() == tmp_path / ".local" / "share" / "ovid2" / "voice-models"


def test_missing_models_lists_what_serve_needs(tmp_path: Path) -> None:
    assert missing_models(tmp_path, "small.en") == [
        "whisper/small.en/model.bin",
        "kokoro/kokoro-v1.0.onnx",
        "kokoro/voices-v1.0.bin",
    ]
    (whisper_dir(tmp_path, "small.en")).mkdir(parents=True)
    (whisper_dir(tmp_path, "small.en") / "model.bin").write_bytes(b"x")
    for p in kokoro_paths(tmp_path):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    assert missing_models(tmp_path, "small.en") == []
    assert missing_models(tmp_path, "base.en") == ["whisper/base.en/model.bin"]


# --------------------------------------------------------------------------- fetch


def _fake_release(monkeypatch: pytest.MonkeyPatch, payloads: dict[str, bytes]) -> list[str]:
    fetched: list[str] = []

    def fake_urlopen(url: str, timeout: float) -> io.BytesIO:
        name = url.rsplit("/", 1)[-1]
        fetched.append(name)
        return io.BytesIO(payloads[name])

    monkeypatch.setattr(models, "urlopen", fake_urlopen)
    return fetched


def test_fetch_verifies_and_is_idempotent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    payloads = {name: f"bytes of {name}".encode() for name in models.KOKORO_FILES}
    monkeypatch.setattr(
        models,
        "KOKORO_FILES",
        {name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()},
    )
    fetched = _fake_release(monkeypatch, payloads)
    lines: list[str] = []
    fetch_models(tmp_path, [], say=lines.append)
    model, voices = kokoro_paths(tmp_path)
    assert model.read_bytes() == payloads[model.name]
    assert voices.read_bytes() == payloads[voices.name]
    assert oct(model.stat().st_mode & 0o777) == "0o644"
    assert not list(tmp_path.rglob("*.part"))
    assert sorted(fetched) == sorted(payloads)

    fetch_models(tmp_path, [], say=lines.append)  # second run: nothing downloaded
    assert len(fetched) == len(payloads)
    assert any("already present" in line for line in lines)


def test_fetch_rejects_a_hash_mismatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _fake_release(monkeypatch, dict.fromkeys(models.KOKORO_FILES, b"tampered"))
    with pytest.raises(ModelFetchError, match="SHA-256 mismatch"):
        fetch_models(tmp_path, [])
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_fetch_rejects_unknown_whisper_model(tmp_path: Path) -> None:
    with pytest.raises(ModelFetchError, match="unknown Whisper model"):
        fetch_models(tmp_path, ["large-v9"])


def test_download_refuses_non_https(tmp_path: Path) -> None:
    with pytest.raises(ModelFetchError, match="non-https"):
        models._download("http://example.org/x", tmp_path / "x", "0", lambda _m: None)


# --------------------------------------------------------------------------- bind


@pytest.mark.parametrize(
    ("bind", "expected"),
    [
        ("127.0.0.1:8095", ("127.0.0.1", 8095)),
        ("localhost:1", ("localhost", 1)),
        ("[::1]:8095", ("::1", 8095)),
        ("0.0.0.0:65535", ("0.0.0.0", 65535)),
    ],
)
def test_parse_bind(bind: str, expected: tuple[str, int]) -> None:
    assert server.parse_bind(bind) == expected


@pytest.mark.parametrize("bind", ["8095", ":8095", "host:", "host:0", "host:70000", "h:x"])
def test_parse_bind_rejects(bind: str) -> None:
    with pytest.raises(ValueError, match="host:port"):
        server.parse_bind(bind)


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("127.0.0.1", True),
        ("127.5.0.1", True),
        ("::1", True),
        ("LOCALHOST", True),
        ("0.0.0.0", False),
        ("::", False),
        ("10.0.0.5", False),
        ("voice.example.org", False),
    ],
)
def test_is_loopback(host: str, loopback: bool) -> None:
    assert server.is_loopback(host) is loopback


def test_serve_refuses_remote_bind_before_loading_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def no_load(*_a: object, **_k: object) -> None:
        raise AssertionError("models must not load for a refused bind")

    monkeypatch.setattr(server, "load_engines", no_load)
    with pytest.raises(server.RemoteBindRefusedError, match="--allow-remote"):
        server.serve(bind="0.0.0.0:8095", models_root=tmp_path)


def test_serve_allows_remote_bind_when_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Loaded(Exception):
        pass

    def fake_load(*_a: object, **_k: object) -> None:
        raise Loaded

    monkeypatch.setattr(server, "load_engines", fake_load)
    with pytest.raises(Loaded):
        server.serve(bind="0.0.0.0:8095", allow_remote=True, models_root=tmp_path)


def test_load_engines_forces_hub_offline_and_names_missing_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    with pytest.raises(FileNotFoundError, match="fetch-models"):
        server.load_engines(tmp_path)
    assert os.environ["HF_HUB_OFFLINE"] == "1"
