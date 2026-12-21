"""``KokoroTTS`` reuses one espeak backend: synthesis must not grow ``/tmp``.

Regression: kokoro-onnx built a new phonemizer espeak backend on every
``create()``; each one copies ``libespeak-ng.so`` into a fresh
``tempfile.mkdtemp()`` folder, and with phonemizer-fork 3.3.1 (what
kokoro-onnx 0.4.7 pulls in on Python 3.14) those folders were never removed,
so a read-only container's 64 MB ``/tmp`` tmpfs filled after ~15 sentences.
"""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest

from ovid2.voice.models import kokoro_paths, models_dir
from ovid2.voice.tts import KokoroTTS

_N_CALLS = 60


def _tmp_dirs(root: Path) -> int:
    return sum(1 for p in root.iterdir() if p.is_dir())


class _FakeKokoro:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def create(self, text: str, **kwargs: Any) -> tuple[list[float], int]:
        if not kwargs.get("is_phonemes"):
            raise AssertionError("Kokoro must be handed phonemes, not text")
        self.calls.append((text, kwargs))
        return [0.0, 0.1, -0.1, 0.0], 24_000


def test_synthesize_hands_kokoro_phonemes_from_the_shared_phonemizer() -> None:
    pytest.importorskip("soundfile")
    tts = KokoroTTS.__new__(KokoroTTS)
    fake = _FakeKokoro()
    seen: list[str] = []

    def phonemize(text: str) -> str:
        seen.append(text)
        return "h@loU"

    tts._kokoro = fake  # type: ignore[assignment]
    tts._phonemize = phonemize  # type: ignore[assignment]
    tts._voices = ["af_heart"]
    tts._lang = "en-us"
    tts._lock = threading.Lock()

    speech = tts.synthesize("Hello.", "af_heart")
    assert seen == ["Hello."]
    assert fake.calls == [
        ("h@loU", {"voice": "af_heart", "speed": 1.0, "lang": "en-us", "is_phonemes": True})
    ]
    assert speech.wav[:4] == b"RIFF"


def test_phonemizer_builds_one_backend_for_many_calls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The real espeak backend: N calls leave the temp folder count flat."""
    pytest.importorskip("phonemizer")
    tokenizer_mod = pytest.importorskip("kokoro_onnx.tokenizer")
    from ovid2.voice.tts import EspeakPhonemizer

    tokenizer = tokenizer_mod.Tokenizer()  # points phonemizer at the bundled espeak-ng
    text = "The future date check failed on the encounter table, e.g. 3.5 percent."
    expected = tokenizer.phonemize(text, "en-us")

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    phonemize = EspeakPhonemizer("en-us", tokenizer.vocab)
    after_build = _tmp_dirs(tmp_path)
    assert phonemize(text) == expected  # same output as kokoro's own tokenizer
    for i in range(_N_CALLS):
        phonemize(f"Sentence number {i} is short.")
    assert _tmp_dirs(tmp_path) == after_build


def test_real_synthesis_keeps_tmp_flat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """End to end with the real models, when this host has them."""
    pytest.importorskip("kokoro_onnx")
    pytest.importorskip("soundfile")
    model, voices = kokoro_paths(models_dir())
    if not (model.is_file() and voices.is_file()):
        pytest.skip("Kokoro model files not fetched on this host")

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    tts = KokoroTTS(model, voices)
    after_load = _tmp_dirs(tmp_path)
    for _ in range(_N_CALLS):
        assert tts.synthesize("Hi there.", "af_heart").wav[:4] == b"RIFF"
    assert _tmp_dirs(tmp_path) == after_load
    assert sum(f.stat().st_size for f in tmp_path.rglob("*") if f.is_file()) < 50 * 2**20
    assert os.listdir(tmp_path)  # the one live library copy is there while tts lives
