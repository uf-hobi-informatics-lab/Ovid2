"""Relay to the local voice service (speech in, speech out).

Speech-to-text (Whisper) and text-to-speech (Kokoro) run in the
``ovid2 voice serve`` sidecar (:mod:`ovid2.voice`, executor tier) on the
same host. This module is the web tier's only contact with it: plain HTTP
to ``settings.voice.service_url``. It never imports a speech library
(``test_voice_tier_isolation.py``) and never stores audio or transcripts:
bytes pass through memory once, and the audit row holds only sizes and
durations.

ADR: the adr-voice-genui design note.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

from ovid2.web import db as web_db
from ovid2.web.services import settings_svc

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_SPEAK_CHARS",
    "OVID_SPEEDS",
    "OVID_VOICES",
    "VoiceError",
    "audio_byte_cap",
    "speak",
    "status",
    "transcribe",
]

#: Longest answer read aloud in one request (the panel sends one sentence at a time).
MAX_SPEAK_CHARS = 600

#: Voices a user may pick for Ovid (Kokoro-82M American male voices, en-us).
#: Closed list: the panel renders it as a select and ``speak`` refuses others.
OVID_VOICES: tuple[tuple[str, str], ...] = (
    ("am_echo", "Echo"),
    ("am_michael", "Michael"),
    ("am_fenrir", "Fenrir"),
    ("am_eric", "Eric"),
    ("am_puck", "Puck"),
    ("am_adam", "Adam"),
    ("am_liam", "Liam"),
    ("am_onyx", "Onyx"),
    ("am_santa", "Santa"),
)

#: Speaking rates a user may pick (closed list; the panel renders a select).
OVID_SPEEDS: tuple[float, ...] = (1.0, 1.1, 1.2, 1.3, 1.4, 1.5)

#: Audio types the page may send (MediaRecorder webm/ogg opus, or WAV).
_AUDIO_TYPES = frozenset(
    {"audio/webm", "audio/ogg", "audio/wav", "audio/x-wav", "audio/wave", "audio/mp4"}
)


class VoiceError(RuntimeError):
    """The voice service could not answer.

    Attributes:
        code: ``off`` / ``too_large`` / ``bad_audio`` / ``unavailable`` / ``failed``.
        status: HTTP status the route should answer with.
    """

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _settings() -> Any:
    voice = settings_svc.get_settings().voice
    if not voice.enabled:
        raise VoiceError("off", "Voice mode is off.", 404)
    return voice


def audio_byte_cap(max_seconds: int) -> int:
    """Largest upload accepted for ``max_seconds`` of audio (16 kHz 16-bit WAV + margin)."""
    return int(max_seconds) * 32_000 + 64_000


def _client(timeout: float) -> httpx.Client:
    # The sidecar is on this host; never go through a proxy with audio.
    return httpx.Client(timeout=timeout, trust_env=False)


def _audit(action: str, actor: str, detail: dict[str, Any]) -> None:
    try:
        web_db.ensure_schema()
        web_db.audit(actor=actor, action=action, target="voice", detail_json=json.dumps(detail))
    except Exception:
        logger.exception("Failed to audit %s", action)


def transcribe(
    audio: bytes, content_type: str, *, actor: str, partial: bool = False
) -> dict[str, Any]:
    """Return ``{text, duration_s}`` for one recorded question.

    Args:
        audio: The recording (whole, from its start).
        content_type: Its MIME type.
        actor: Who asked (audit).
        partial: ``True`` for the live words shown while the user is still
            talking (the panel re-sends the growing recording about once a
            second); same caps, audited with ``partial: true``.

    Raises:
        VoiceError: When voice is off, the audio is too large or of the wrong
            type, or the service is down.
    """
    voice = _settings()
    kind = (content_type or "").split(";", 1)[0].strip().lower()
    if kind not in _AUDIO_TYPES:
        raise VoiceError("bad_audio", f"Unsupported audio type '{kind or 'none'}'.", 415)
    if not audio:
        raise VoiceError("bad_audio", "The recording was empty.", 400)
    if len(audio) > audio_byte_cap(voice.max_audio_seconds):
        raise VoiceError(
            "too_large", f"Recordings are limited to {voice.max_audio_seconds} seconds.", 413
        )
    started = time.monotonic()
    try:
        with _client(timeout=60.0) as client:
            resp = client.post(
                f"{voice.service_url.rstrip('/')}/stt",
                content=audio,
                headers={"Content-Type": kind},
            )
    except httpx.HTTPError as exc:
        raise VoiceError(
            "unavailable", f"The voice service is not answering ({type(exc).__name__}).", 503
        ) from None
    if resp.status_code != 200:
        raise VoiceError("failed", f"Speech-to-text failed (HTTP {resp.status_code}).", 502)
    try:
        body = resp.json()
        text = str(body.get("text") or "").strip()
        duration = float(body.get("duration_s") or 0.0)
    except (ValueError, AttributeError):
        raise VoiceError("failed", "The voice service sent a malformed answer.", 502) from None
    if duration > voice.max_audio_seconds + 1:
        raise VoiceError(
            "too_large", f"Recordings are limited to {voice.max_audio_seconds} seconds.", 413
        )
    elapsed = int((time.monotonic() - started) * 1000)
    # Sizes and timings only: the transcript may contain PHI.
    _audit(
        "voice.stt",
        actor,
        {
            "bytes": len(audio),
            "duration_s": round(duration, 2),
            "chars": len(text),
            "ms": elapsed,
            "partial": partial,
        },
    )
    return {"text": text[:2000], "duration_s": round(duration, 2), "elapsed_ms": elapsed}


def speak(
    text: str, *, actor: str, voice_id: str | None = None, speed: float | None = None
) -> bytes:
    """Return a WAV reading ``text`` aloud.

    Args:
        text: One sentence of the answer.
        actor: Who asked (audit).
        voice_id: A voice from :data:`OVID_VOICES` the user picked; ``None``
            uses ``settings.voice.voice``.
        speed: A rate from :data:`OVID_SPEEDS` the user picked; ``None``
            uses ``settings.voice.speed``.

    Raises:
        VoiceError: When voice is off, the voice is not one of
            :data:`OVID_VOICES`, the text is too long or empty, or the
            service is down.
    """
    voice = _settings()
    if voice_id is not None and voice_id not in dict(OVID_VOICES):
        raise VoiceError("bad_voice", "That voice is not offered.", 400)
    if speed is not None and speed not in OVID_SPEEDS:
        raise VoiceError("bad_speed", "That speed is not offered.", 400)
    rate = speed if speed is not None else voice.speed
    speaker = voice_id or voice.voice
    text = " ".join(str(text or "").split())
    if not text:
        raise VoiceError("bad_text", "Nothing to say.", 400)
    if len(text) > MAX_SPEAK_CHARS:
        raise VoiceError(
            "too_large", f"Read-aloud text is limited to {MAX_SPEAK_CHARS} characters.", 413
        )
    started = time.monotonic()
    try:
        with _client(timeout=30.0) as client:
            resp = client.post(
                f"{voice.service_url.rstrip('/')}/tts",
                json={"text": text, "voice": speaker, "speed": rate},
            )
    except httpx.HTTPError as exc:
        raise VoiceError(
            "unavailable", f"The voice service is not answering ({type(exc).__name__}).", 503
        ) from None
    if resp.status_code != 200 or not resp.content:
        raise VoiceError("failed", f"Text-to-speech failed (HTTP {resp.status_code}).", 502)
    _audit(
        "voice.tts",
        actor,
        {
            "chars": len(text),
            "bytes": len(resp.content),
            "ms": int((time.monotonic() - started) * 1000),
        },
    )
    return resp.content


def status() -> dict[str, Any]:
    """Return ``{ok, message}`` for the voice service (never raises)."""
    try:
        voice = _settings()
    except VoiceError as exc:
        return {"ok": False, "message": exc.message}
    try:
        with _client(timeout=3.0) as client:
            resp = client.get(f"{voice.service_url.rstrip('/')}/healthz")
    except httpx.HTTPError:
        return {"ok": False, "message": "The voice service is not running (ovid2 voice serve)."}
    if resp.status_code != 200:
        return {"ok": False, "message": f"The voice service answered HTTP {resp.status_code}."}
    return {"ok": True, "message": "Voice service ready."}


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by the ovid2 web routes.")
