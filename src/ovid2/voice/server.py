"""The voice sidecar's HTTP surface: a dependency-free ASGI app served by uvicorn.

Endpoints:

* ``GET  /healthz`` → ``{status, stt_model, tts_model, default_voice, voices, limits}``
* ``POST /stt``     audio bytes (any container PyAV reads) → ``{text, duration_s}``
* ``POST /tts``     ``{"text", "voice"?, "speed"?}`` → ``audio/wav`` (header
  ``X-Audio-Duration``); ``speed`` is 0.5–2.0, default 1.0
* ``POST /split``   ``{"text"}`` → ``{sentences: [...]}`` (speak one at a time)

Errors are ``{"error": <code>, "detail": <message>}`` with 400 / 404 / 405 /
413 / 415 / 500. Request bodies are read into memory under a hard cap; nothing
is written to disk. Log lines carry byte counts, durations and character
counts only — never a transcript or the text being spoken.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ovid2.voice import DEFAULT_BIND, DEFAULT_STT_MODEL, DEFAULT_VOICE
from ovid2.voice.stt import AudioDecodeError, AudioTooLongError, SpeechToText
from ovid2.voice.tts import TextToSpeech, split_sentences

__all__ = [
    "Limits",
    "RemoteBindRefusedError",
    "VoiceApp",
    "is_loopback",
    "load_engines",
    "parse_bind",
    "serve",
]

logger = logging.getLogger("ovid2.voice")

#: Speaking-rate bounds for ``POST /tts`` (Kokoro's usable range).
MIN_SPEED = 0.5
MAX_SPEED = 2.0

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
_Response = tuple[int, str, bytes, dict[str, str]]
_Handler = Callable[[Scope, Receive, dict[str, str]], Awaitable[_Response]]


@dataclass(frozen=True)
class Limits:
    """Request caps (the web tier applies its own, tighter ones too)."""

    max_audio_bytes: int = 10 * 1024 * 1024
    max_audio_seconds: float = 60.0
    max_text_chars: int = 2_000
    max_json_bytes: int = 64 * 1024


class RemoteBindRefusedError(ValueError):
    """``serve`` was asked for a non-loopback bind without ``--allow-remote``."""


class _HttpError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


async def _read_body(receive: Receive, limit: int, headers: dict[str, str]) -> bytes:
    declared = headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise _HttpError(413, "body_too_large", f"request body is over {limit} bytes")
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise _HttpError(400, "client_disconnected", "client went away")
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise _HttpError(413, "body_too_large", f"request body is over {limit} bytes")
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _json_body(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _HttpError(400, "bad_json", "body must be a JSON object") from exc
    if not isinstance(payload, dict):
        raise _HttpError(400, "bad_json", "body must be a JSON object")
    return payload


def _text_field(payload: dict[str, Any], limit: int) -> str:
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise _HttpError(400, "text_required", "'text' must be a non-empty string")
    if len(text) > limit:
        raise _HttpError(413, "text_too_long", f"'text' is over {limit} characters")
    return text.strip()


class VoiceApp:
    """ASGI application around one STT and one TTS engine (loaded beforehand).

    Args:
        stt: Speech-to-text engine.
        tts: Text-to-speech engine.
        limits: Request caps.
        default_voice: Voice used when a ``/tts`` request names none.
    """

    def __init__(
        self,
        stt: SpeechToText,
        tts: TextToSpeech,
        *,
        limits: Limits | None = None,
        default_voice: str = DEFAULT_VOICE,
    ) -> None:
        self.stt = stt
        self.tts = tts
        self.limits = limits or Limits()
        self.voices = tts.voices()
        if default_voice not in self.voices:
            raise ValueError(f"default voice {default_voice!r} is not in the TTS model")
        self.default_voice = default_voice
        self._routes: dict[tuple[str, str], _Handler] = {
            ("GET", "/healthz"): self._healthz,
            ("POST", "/stt"): self._stt,
            ("POST", "/tts"): self._tts,
            ("POST", "/split"): self._split,
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """ASGI entry point (``http`` and ``lifespan`` scopes)."""
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope["type"] != "http":
            return
        method, path = scope["method"], scope["path"]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        handler = self._routes.get((method, path))
        try:
            if handler is None:
                if any(p == path for _m, p in self._routes):
                    raise _HttpError(405, "method_not_allowed", f"{method} not allowed on {path}")
                raise _HttpError(404, "not_found", f"no route {path}")
            status, ctype, body, extra = await handler(scope, receive, headers)
        except _HttpError as exc:
            logger.info("%s %s -> %d %s", method, path, exc.status, exc.code)
            status, ctype, extra = exc.status, "application/json", {}
            body = json.dumps({"error": exc.code, "detail": exc.detail}).encode()
        except Exception:
            logger.exception("%s %s -> 500", method, path)
            status, ctype, extra = 500, "application/json", {}
            body = b'{"error": "internal", "detail": "voice sidecar error"}'
        out_headers = [
            (b"content-type", ctype.encode()),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
            *((k.encode(), v.encode()) for k, v in extra.items()),
        ]
        await send({"type": "http.response.start", "status": status, "headers": out_headers})
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def _lifespan(receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return

    @staticmethod
    def _json(payload: Any, status: int = 200) -> _Response:
        return status, "application/json", json.dumps(payload).encode(), {}

    async def _healthz(
        self, _scope: Scope, _receive: Receive, _headers: dict[str, str]
    ) -> _Response:
        return self._json(
            {
                "status": "ok",
                "stt_model": self.stt.name,
                "tts_model": self.tts.name,
                "default_voice": self.default_voice,
                "voices": self.voices,
                "limits": asdict(self.limits),
            }
        )

    async def _stt(self, _scope: Scope, receive: Receive, headers: dict[str, str]) -> _Response:
        audio = await _read_body(receive, self.limits.max_audio_bytes, headers)
        if not audio:
            raise _HttpError(400, "audio_required", "send the audio file as the request body")
        started = time.perf_counter()
        try:
            result = await asyncio.to_thread(
                self.stt.transcribe, audio, max_seconds=self.limits.max_audio_seconds
            )
        except AudioTooLongError as exc:
            raise _HttpError(413, "audio_too_long", str(exc)) from exc
        except AudioDecodeError as exc:
            raise _HttpError(415, "audio_unreadable", str(exc)) from exc
        logger.info(
            "stt ok bytes=%d audio_s=%.2f chars=%d took_s=%.3f",
            len(audio),
            result.duration_s,
            len(result.text),
            time.perf_counter() - started,
        )
        return self._json({"text": result.text, "duration_s": result.duration_s})

    async def _tts(self, _scope: Scope, receive: Receive, headers: dict[str, str]) -> _Response:
        payload = _json_body(await _read_body(receive, self.limits.max_json_bytes, headers))
        text = _text_field(payload, self.limits.max_text_chars)
        voice = payload.get("voice") or self.default_voice
        if not isinstance(voice, str) or voice not in self.voices:
            raise _HttpError(400, "unknown_voice", "'voice' must be one of GET /healthz voices")
        speed = payload.get("speed", 1.0)
        if (
            isinstance(speed, bool)
            or not isinstance(speed, (int, float))
            or not MIN_SPEED <= float(speed) <= MAX_SPEED
        ):
            raise _HttpError(
                400, "bad_speed", f"'speed' must be a number from {MIN_SPEED} to {MAX_SPEED}"
            )
        started = time.perf_counter()
        speech = await asyncio.to_thread(self.tts.synthesize, text, voice, float(speed))
        logger.info(
            "tts ok chars=%d audio_s=%.2f bytes=%d took_s=%.3f",
            len(text),
            speech.duration_s,
            len(speech.wav),
            time.perf_counter() - started,
        )
        return 200, "audio/wav", speech.wav, {"x-audio-duration": f"{speech.duration_s:.3f}"}

    async def _split(self, _scope: Scope, receive: Receive, headers: dict[str, str]) -> _Response:
        payload = _json_body(await _read_body(receive, self.limits.max_json_bytes, headers))
        text = _text_field(payload, self.limits.max_text_chars)
        return self._json({"sentences": split_sentences(text)})


def parse_bind(bind: str) -> tuple[str, int]:
    """Split ``host:port`` (``[::1]:8095`` for IPv6).

    Raises:
        ValueError: Not ``host:port`` with a port in 1–65535.
    """
    host, sep, port = bind.rpartition(":")
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"--bind must be host:port, got {bind!r}")
    return host.strip("[]"), int(port)


def is_loopback(host: str) -> bool:
    """Return True for ``localhost`` and loopback IPv4 / IPv6 literals."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_engines(
    root: Path,
    *,
    stt_model: str = DEFAULT_STT_MODEL,
    stt_threads: int = 16,
    tts_threads: int = 0,
) -> tuple[SpeechToText, TextToSpeech]:
    """Load both models from ``root`` with the Hub forced offline.

    Raises:
        FileNotFoundError: A model file is missing (run ``fetch-models``).
    """
    from ovid2.voice.models import kokoro_paths, missing_models, whisper_dir
    from ovid2.voice.stt import WhisperSTT
    from ovid2.voice.tts import KokoroTTS

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    missing = missing_models(root, stt_model)
    if missing:
        raise FileNotFoundError(
            f"voice models missing under {root}: {', '.join(missing)} — run "
            "`python -m ovid2.voice fetch-models`"
        )
    stt = WhisperSTT(whisper_dir(root, stt_model), threads=stt_threads)
    model, voices = kokoro_paths(root)
    tts = KokoroTTS(model, voices, threads=tts_threads)
    return stt, tts


def serve(
    *,
    bind: str = DEFAULT_BIND,
    allow_remote: bool = False,
    models_root: Path,
    stt_model: str = DEFAULT_STT_MODEL,
    stt_threads: int = 16,
    tts_threads: int = 0,
    limits: Limits | None = None,
    default_voice: str = DEFAULT_VOICE,
) -> None:
    """Load the models once, then serve until interrupted.

    Raises:
        RemoteBindRefusedError: Non-loopback ``bind`` without ``allow_remote``
            (checked before any model loads).
        FileNotFoundError: Models are missing.
    """
    host, port = parse_bind(bind)
    if not is_loopback(host) and not allow_remote:
        raise RemoteBindRefusedError(
            f"refusing to bind the voice sidecar to {host}: it does not authenticate "
            "callers. Bind to 127.0.0.1, or pass --allow-remote (e.g. inside a "
            "container whose port is published on 127.0.0.1 only)."
        )
    stt, tts = load_engines(
        models_root, stt_model=stt_model, stt_threads=stt_threads, tts_threads=tts_threads
    )
    app = VoiceApp(stt, tts, limits=limits, default_voice=default_voice)
    import uvicorn

    logger.info("voice sidecar listening on %s:%d", host, port)
    # access_log off: our own lines are the audit trail and carry sizes only.
    uvicorn.run(app, host=host, port=port, access_log=False, lifespan="on", log_level="info")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("Use `python -m ovid2.voice serve`.")
