"""``ovid2.voice.server.VoiceApp`` over real ASGI, with the models stubbed."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from ovid2.voice.server import Limits, VoiceApp
from tests.unit.voice.conftest import FakeSTT, FakeTTS


def _call(app: VoiceApp, method: str, path: str, **kwargs: Any) -> httpx.Response:
    async def go() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://voice") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(go())


@pytest.fixture
def app(fake_stt: FakeSTT, fake_tts: FakeTTS) -> VoiceApp:
    return VoiceApp(fake_stt, fake_tts, limits=Limits(max_audio_seconds=30.0))


def test_healthz_reports_models_voices_and_limits(app: VoiceApp) -> None:
    resp = _call(app, "GET", "/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["stt_model"] == "fake-stt"
    assert body["tts_model"] == "fake-tts"
    assert body["voices"] == ["am_adam", "am_echo"]
    assert body["default_voice"] == "am_echo"
    assert body["limits"]["max_audio_seconds"] == 30.0
    assert resp.headers["cache-control"] == "no-store"


def test_stt_returns_text_and_duration(
    app: VoiceApp, fake_stt: FakeSTT, wav_factory: Callable[..., bytes]
) -> None:
    wav = wav_factory()
    resp = _call(app, "POST", "/stt", content=wav, headers={"content-type": "audio/wav"})
    assert resp.status_code == 200
    assert resp.json() == {"text": "show me the failed checks", "duration_s": 2.0}
    assert fake_stt.calls == [len(wav)]


def test_stt_logs_sizes_never_the_transcript(
    app: VoiceApp, wav_factory: Callable[..., bytes], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="ovid2.voice")
    _call(app, "POST", "/stt", content=wav_factory())
    assert "stt ok" in caplog.text
    assert "chars=25" in caplog.text
    assert "failed checks" not in caplog.text


def test_stt_empty_body_is_400(app: VoiceApp, fake_stt: FakeSTT) -> None:
    resp = _call(app, "POST", "/stt", content=b"")
    assert resp.status_code == 400
    assert resp.json()["error"] == "audio_required"
    assert fake_stt.calls == []


def test_stt_over_byte_cap_is_413_before_decoding(fake_stt: FakeSTT, fake_tts: FakeTTS) -> None:
    app = VoiceApp(fake_stt, fake_tts, limits=Limits(max_audio_bytes=100))
    resp = _call(app, "POST", "/stt", content=b"x" * 101)
    assert resp.status_code == 413
    assert resp.json()["error"] == "body_too_large"
    assert fake_stt.calls == []


def test_stt_undecodable_audio_is_415(app: VoiceApp) -> None:
    resp = _call(app, "POST", "/stt", content=b"not audio at all")
    assert resp.status_code == 415
    assert resp.json()["error"] == "audio_unreadable"


def test_stt_too_long_is_413(fake_tts: FakeTTS, wav_factory: Callable[..., bytes]) -> None:
    app = VoiceApp(FakeSTT(duration_s=45.0), fake_tts, limits=Limits(max_audio_seconds=30.0))
    resp = _call(app, "POST", "/stt", content=wav_factory())
    assert resp.status_code == 413
    assert resp.json()["error"] == "audio_too_long"


def test_tts_returns_wav(app: VoiceApp, fake_tts: FakeTTS) -> None:
    resp = _call(app, "POST", "/tts", json={"text": "  Two checks failed.  ", "voice": "am_adam"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.headers["x-audio-duration"] == "0.250"
    assert resp.content[:4] == b"RIFF" and resp.content[8:12] == b"WAVE"
    assert fake_tts.calls == [("Two checks failed.", "am_adam")]


def test_tts_defaults_the_voice(app: VoiceApp, fake_tts: FakeTTS) -> None:
    assert _call(app, "POST", "/tts", json={"text": "Hello."}).status_code == 200
    assert fake_tts.calls == [("Hello.", "am_echo")]
    assert fake_tts.speeds == [1.0]


def test_tts_passes_the_speed(app: VoiceApp, fake_tts: FakeTTS) -> None:
    resp = _call(app, "POST", "/tts", json={"text": "Hello.", "speed": 1.1})
    assert resp.status_code == 200 and fake_tts.speeds == [1.1]


def test_tts_logs_lengths_never_the_text(app: VoiceApp, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="ovid2.voice")
    _call(app, "POST", "/tts", json={"text": "Patient Jane Roe has a future date."})
    assert "tts ok chars=35" in caplog.text
    assert "Jane" not in caplog.text


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"json": {"text": "hi", "voice": "nope"}}, 400, "unknown_voice"),
        ({"json": {"text": "hi", "voice": 3}}, 400, "unknown_voice"),
        ({"json": {"text": "   "}}, 400, "text_required"),
        ({"json": {"voice": "am_echo"}}, 400, "text_required"),
        ({"json": ["text"]}, 400, "bad_json"),
        ({"content": b"{not json"}, 400, "bad_json"),
        ({"content": b"\xff\xfe"}, 400, "bad_json"),
        ({"json": {"text": "a" * 2001}}, 413, "text_too_long"),
        ({"json": {"text": "hi", "speed": 3}}, 400, "bad_speed"),
        ({"json": {"text": "hi", "speed": "fast"}}, 400, "bad_speed"),
        ({"json": {"text": "hi", "speed": True}}, 400, "bad_speed"),
    ],
)
def test_tts_rejects_bad_requests(
    app: VoiceApp, fake_tts: FakeTTS, kwargs: dict[str, Any], status: int, code: str
) -> None:
    resp = _call(app, "POST", "/tts", **kwargs)
    assert resp.status_code == status
    assert resp.json()["error"] == code
    assert fake_tts.calls == []


def test_split_returns_sentences(app: VoiceApp) -> None:
    resp = _call(app, "POST", "/split", json={"text": "Two checks failed. Want me to fix them?"})
    assert resp.status_code == 200
    assert resp.json() == {"sentences": ["Two checks failed.", "Want me to fix them?"]}


def test_unknown_path_is_404_and_wrong_method_is_405(app: VoiceApp) -> None:
    assert _call(app, "GET", "/nope").status_code == 404
    resp = _call(app, "GET", "/stt")
    assert resp.status_code == 405
    assert resp.json()["error"] == "method_not_allowed"


def test_engine_failure_is_generic_500(
    fake_stt: FakeSTT, fake_tts: FakeTTS, caplog: pytest.LogCaptureFixture
) -> None:
    fake_tts.raise_exc = RuntimeError("boom: secret words")
    app = VoiceApp(fake_stt, fake_tts)
    resp = _call(app, "POST", "/tts", json={"text": "Hello."})
    assert resp.status_code == 500
    assert resp.json() == {"error": "internal", "detail": "voice sidecar error"}
    assert "secret words" not in resp.text


def test_default_voice_must_exist(fake_stt: FakeSTT, fake_tts: FakeTTS) -> None:
    with pytest.raises(ValueError, match="default voice"):
        VoiceApp(fake_stt, fake_tts, default_voice="zz_none")


def test_lifespan_handshake(app: VoiceApp) -> None:
    incoming = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return incoming.pop(0)

    async def send(message: Any) -> None:
        sent.append(dict(message))

    asyncio.run(app({"type": "lifespan"}, receive, send))
    assert [m["type"] for m in sent] == [
        "lifespan.startup.complete",
        "lifespan.shutdown.complete",
    ]
