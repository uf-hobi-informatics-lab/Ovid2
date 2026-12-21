"""Stub speech engines and a tiny in-memory WAV for the voice sidecar tests."""

from __future__ import annotations

import io
import math
import struct
import wave
from collections.abc import Callable

import pytest

from ovid2.voice.stt import AudioDecodeError, AudioTooLongError, Transcript
from ovid2.voice.tts import Speech


def make_wav(seconds: float = 0.5, rate: int = 8_000) -> bytes:
    """Return a mono 16-bit sine-wave WAV, built in memory."""
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(int(seconds * rate))
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(frames)
    return buf.getvalue()


class FakeSTT:
    """Records calls; returns a fixed transcript."""

    name = "fake-stt"

    def __init__(self, text: str = "show me the failed checks", duration_s: float = 2.0) -> None:
        self.text = text
        self.duration_s = duration_s
        self.calls: list[int] = []
        self.raise_exc: Exception | None = None

    def transcribe(self, audio: bytes, *, max_seconds: float | None = None) -> Transcript:
        self.calls.append(len(audio))
        if self.raise_exc is not None:
            raise self.raise_exc
        if not audio.startswith(b"RIFF"):
            raise AudioDecodeError("cannot decode audio: InvalidDataError")
        if max_seconds is not None and self.duration_s > max_seconds:
            raise AudioTooLongError(self.duration_s, max_seconds)
        return Transcript(self.text, self.duration_s)


class FakeTTS:
    """Returns a real (tiny) WAV for any text."""

    name = "fake-tts"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.speeds: list[float] = []
        self.raise_exc: Exception | None = None

    def voices(self) -> list[str]:
        return ["am_adam", "am_echo"]

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> Speech:
        self.calls.append((text, voice))
        self.speeds.append(speed)
        if self.raise_exc is not None:
            raise self.raise_exc
        return Speech(wav=make_wav(0.25), duration_s=0.25)


@pytest.fixture
def wav_factory() -> Callable[..., bytes]:
    return make_wav


@pytest.fixture
def fake_stt() -> FakeSTT:
    return FakeSTT()


@pytest.fixture
def fake_tts() -> FakeTTS:
    return FakeTTS()
