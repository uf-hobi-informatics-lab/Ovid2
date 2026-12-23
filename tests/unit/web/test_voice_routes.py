"""Voice-mode routes + relay (adr-voice-genui.md), against a fake local voice service."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ovid2.web import db as web_db
from ovid2.web.app import create_app
from ovid2.web.models import SettingsVoice
from ovid2.web.services import genui_svc, settings_svc

_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 24


class _FakeVoice(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []
    tts_bodies: list[dict[str, Any]] = []

    def log_message(self, *_a: object) -> None:
        return

    def do_GET(self) -> None:
        self._send(200, b'{"ok": true}', "application/json")

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        _FakeVoice.seen.append(
            {"path": self.path, "type": self.headers.get("Content-Type"), "len": len(body)}
        )
        if self.path == "/tts":
            _FakeVoice.tts_bodies.append(json.loads(body))
        if self.path == "/stt":
            self._send(
                200,
                json.dumps({"text": "what went wrong", "duration_s": 1.5}).encode(),
                "application/json",
            )
        elif self.path == "/tts":
            self._send(200, _WAV, "audio/wav")
        else:
            self._send(404, b"{}", "application/json")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def fake_voice() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVoice)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _FakeVoice.seen = []
    _FakeVoice.tts_bodies = []
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


@pytest.fixture()
def client(isolated_xdg: Path) -> Iterator[TestClient]:
    web_db.ensure_schema()
    settings_svc.invalidate_cache()
    c = TestClient(create_app())
    try:
        yield c
    finally:
        c.close()
        settings_svc.invalidate_cache()


def _voice(**kw: Any) -> None:
    current = settings_svc.get_settings()
    settings_svc.save_settings(
        current.model_copy(update={"voice": SettingsVoice(**kw)}), actor="test"
    )


def test_voice_is_404_while_off(client: TestClient) -> None:
    assert client.get("/voice/status").status_code == 404
    assert client.post("/voice/speak", json={"text": "hi"}).status_code == 404


def test_there_is_no_voice_page_and_no_nav_item(client: TestClient, fake_voice: str) -> None:
    _voice(enabled=True, service_url=fake_voice)
    assert client.get("/voice").status_code in (404, 405)
    home = client.get("/")
    assert home.status_code == 200
    assert 'data-nav="voice"' not in home.text and 'href="/voice"' not in home.text
    # Voice lives in the Agent Ovid panel instead.
    assert 'id="llm-voice-toggle"' in home.text and "/static/llm_voice.js" in home.text
    assert "data-panel-grip" in home.text and "/static/panel_resize.js" in home.text


def test_panel_has_no_voice_controls_while_off(client: TestClient) -> None:
    home = client.get("/")
    assert 'id="llm-voice-toggle"' not in home.text and "/static/llm_voice.js" not in home.text


def test_status_lists_the_closed_voice_choices(client: TestClient, fake_voice: str) -> None:
    _voice(enabled=True, service_url=fake_voice)
    body = client.get("/voice/status").json()
    assert body["ok"] is True and body["voice"] == "am_echo"
    assert body["voices"][0]["id"] == "am_echo"
    assert all(v["id"].startswith("am_") for v in body["voices"])


def test_status_flags_a_missing_service(client: TestClient) -> None:
    _voice(enabled=True, service_url="http://127.0.0.1:9")
    body = client.get("/voice/status").json()
    assert body["ok"] is False and "not running" in body["message"]


def test_transcribe_relays_audio_and_audits_sizes_only(client: TestClient, fake_voice: str) -> None:
    _voice(enabled=True, service_url=fake_voice)
    r = client.post(
        "/voice/transcribe",
        files={"audio": ("q.webm", b"\x1aE\xdf\xa3" * 100, "audio/webm;codecs=opus")},
    )
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "what went wrong"
    assert _FakeVoice.seen[-1] == {"path": "/stt", "type": "audio/webm", "len": 400}
    with web_db.connect() as conn:
        rows = conn.execute(
            "SELECT detail_json FROM web_audit WHERE action = ?", ("voice.stt",)
        ).fetchall()
    assert rows and "what went wrong" not in rows[-1][0]
    assert json.loads(rows[-1][0])["chars"] == len("what went wrong")
    assert json.loads(rows[-1][0])["partial"] is False


def test_partial_transcripts_are_relayed_and_marked(client: TestClient, fake_voice: str) -> None:
    _voice(enabled=True, service_url=fake_voice)
    r = client.post(
        "/voice/transcribe",
        files={"audio": ("q.webm", b"\x1aE\xdf\xa3" * 10, "audio/webm")},
        data={"partial": "1"},
    )
    assert r.status_code == 200 and r.json()["text"] == "what went wrong"
    with web_db.connect() as conn:
        row = conn.execute(
            "SELECT detail_json FROM web_audit WHERE action = ? ORDER BY rowid DESC LIMIT 1",
            ("voice.stt",),
        ).fetchone()
    assert json.loads(row[0])["partial"] is True


def test_transcribe_refuses_wrong_type_and_oversize(client: TestClient, fake_voice: str) -> None:
    _voice(enabled=True, service_url=fake_voice, max_audio_seconds=3)
    r = client.post("/voice/transcribe", files={"audio": ("q.txt", b"hello", "text/plain")})
    assert r.status_code == 415
    big = b"\x00" * (3 * 32_000 + 64_001)
    r = client.post("/voice/transcribe", files={"audio": ("q.wav", big, "audio/wav")})
    assert r.status_code == 413
    assert not [s for s in _FakeVoice.seen if s["path"] == "/stt"]


def test_speak_returns_wav(client: TestClient, fake_voice: str) -> None:
    _voice(enabled=True, service_url=fake_voice)
    r = client.post("/voice/speak", json={"text": "All checks pass."})
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/wav" and r.content == _WAV
    assert r.headers["cache-control"] == "no-store"
    # Ovid's default: Echo, a little faster than its own pace.
    assert _FakeVoice.tts_bodies[-1] == {
        "text": "All checks pass.",
        "voice": "am_echo",
        "speed": 1.3,
    }


def test_speak_takes_a_picked_voice_from_the_closed_list(
    client: TestClient, fake_voice: str
) -> None:
    _voice(enabled=True, service_url=fake_voice)
    r = client.post("/voice/speak", json={"text": "Hi.", "voice": "am_onyx"})
    assert r.status_code == 200 and _FakeVoice.tts_bodies[-1]["voice"] == "am_onyx"
    r = client.post("/voice/speak", json={"text": "Hi.", "voice": "af_heart"})
    assert r.status_code == 400 and r.json()["error"] == "bad_voice"


def test_speak_takes_a_picked_speed_from_the_closed_list(
    client: TestClient, fake_voice: str
) -> None:
    _voice(enabled=True, service_url=fake_voice)
    r = client.post("/voice/speak", json={"text": "Hi.", "speed": 1.4})
    assert r.status_code == 200 and _FakeVoice.tts_bodies[-1]["speed"] == 1.4
    r = client.post("/voice/speak", json={"text": "Hi.", "speed": 1.25})
    assert r.status_code == 400 and r.json()["error"] == "bad_speed"
    body = client.get("/voice/status").json()
    assert body["speed"] == 1.3 and 1.3 in body["speeds"]


def test_service_down_is_a_clear_503(client: TestClient) -> None:
    _voice(enabled=True, service_url="http://127.0.0.1:9")
    r = client.post("/voice/speak", json={"text": "hi"})
    assert r.status_code == 503 and r.json()["error"] == "unavailable"


def test_component_route_uses_the_same_gate(
    client: TestClient, fake_voice: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _voice(enabled=True, service_url=fake_voice)
    r = client.post("/voice/component", json={"component": "chart", "props": {}})
    assert r.status_code == 422
    monkeypatch.setattr(
        genui_svc,
        "_FACTS",
        {
            **genui_svc._FACTS,
            "run_card": lambda p: {
                "title": "voice-demo",
                "status": "succeeded",
                "tone": "ok",
                "href": "/workflows/voice-demo",
                "steps": [],
                "health": [],
                "live": False,
                "ids": {"workflow_runs": ["r1"], "jobs": [], "health_instances": []},
                "props": {"workflow_run_id": "r1"},
            },
        },
    )
    r = client.post(
        "/voice/component", json={"component": "run_card", "props": {"workflow_run_id": "r1"}}
    )
    assert r.status_code == 200
    assert 'data-genui="run_card"' in r.json()["html"]
    assert r.json()["stage"]["workflow_runs"] == ["r1"]


def test_mutations_need_csrf_when_auth_is_on(client: TestClient, fake_voice: str) -> None:
    from ovid2.web.models import SettingsAuth

    _voice(enabled=True, service_url=fake_voice)
    current = settings_svc.get_settings()
    settings_svc.save_settings(
        current.model_copy(update={"auth": SettingsAuth(enabled=True)}), actor="test"
    )
    r = client.post("/voice/speak", json={"text": "hi"}, follow_redirects=False)
    assert r.status_code in (401, 403, 303)
    assert not _FakeVoice.seen
