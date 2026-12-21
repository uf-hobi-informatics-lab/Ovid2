"""Text to speech: Kokoro-82M (ONNX) on CPU, WAV encoded in memory.

:func:`split_sentences` is the helper that lets a caller speak a long answer
one sentence at a time, so the first sentence plays while the rest is still
being synthesised. The server exposes it as ``POST /split`` because the web
tier may not import this package.

Disk note: phonemizer's espeak backend copies the espeak-ng shared library
into a ``tempfile.mkdtemp()`` folder each time a backend is built (the copy is
the library, never audio or text). ``kokoro_onnx`` builds a fresh backend on
every ``create()`` through ``phonemizer.phonemize()``, and with the
phonemizer-fork that kokoro-onnx 0.4.x pulls in those folders are never
removed — a ``--read-only`` container's ``/tmp`` tmpfs fills after a few
dozen sentences. :class:`EspeakPhonemizer` therefore builds **one** backend
per engine and Kokoro is handed phonemes (``is_phonemes=True``), so ``/tmp``
holds a fixed number of library copies for the life of the process. Run the
image with ``--tmpfs /tmp:rw,exec`` (the copy is ``dlopen``ed).
"""

from __future__ import annotations

import io
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

__all__ = [
    "EspeakPhonemizer",
    "KokoroTTS",
    "Speech",
    "TextToSpeech",
    "split_sentences",
]

logger = logging.getLogger("ovid2.voice")

# Words whose trailing dot does not end a sentence.
_ABBREVIATIONS: frozenset[str] = frozenset(
    {"e.g", "i.e", "etc", "vs", "dr", "mr", "mrs", "ms", "st", "no", "approx", "fig", "inc"}
)
# A sentence ends at . ! ? or … (optionally followed by closing quotes / brackets).
_END = re.compile(r"""([.!?…]+["')\]]*)\s+""")
_SOFT_BREAK = re.compile(r"(?<=[,;:])\s+")


@dataclass(frozen=True)
class Speech:
    """What :meth:`TextToSpeech.synthesize` returns."""

    wav: bytes
    duration_s: float


class TextToSpeech(Protocol):
    """The TTS engine the server talks to (stubbed in unit tests)."""

    @property
    def name(self) -> str:
        """Model name, e.g. ``kokoro-v1.0``."""
        ...

    def voices(self) -> list[str]:
        """Return the voice ids this model can speak with, sorted."""
        ...

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> Speech:
        """Speak ``text`` with ``voice`` at ``speed`` into an in-memory 16-bit WAV."""
        ...


def _wrap(sentence: str, max_chars: int) -> list[str]:
    """Break an over-long sentence at commas / semicolons, then at spaces."""
    if len(sentence) <= max_chars:
        return [sentence]
    out: list[str] = []
    current = ""
    pieces = _SOFT_BREAK.split(sentence)
    words = [w for piece in pieces for w in ([piece] if len(piece) <= max_chars else piece.split())]
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars:
            out.append(current)
            current = word
        else:
            current = candidate
    if current:
        out.append(current)
    return out


def split_sentences(text: str, *, max_chars: int = 300, min_chars: int = 12) -> list[str]:
    """Split ``text`` into speakable sentences.

    Breaks at sentence punctuation followed by whitespace and at line breaks
    (paragraphs, bullet lists); keeps common abbreviations (``e.g.``,
    ``Dr.``) and decimals (``3.5``) intact; folds fragments shorter than
    ``min_chars`` into the previous sentence; wraps anything longer than
    ``max_chars`` at commas, then spaces.

    Args:
        text: The answer to speak.
        max_chars: Longest piece returned.
        min_chars: Shorter pieces are joined to their neighbour.

    Returns:
        Non-empty, whitespace-normalised sentences in order.
    """
    sentences: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line)  # bullet / list markers
        line = " ".join(line.split())
        if not line:
            continue
        start = 0
        for match in _END.finditer(line + " "):
            piece = line[start : match.end()].strip()
            last_word = piece.rsplit(" ", 1)[-1].rstrip(".").lower()
            if match.group(1) == "." and last_word in _ABBREVIATIONS:
                continue
            if piece:
                sentences.append(piece)
            start = match.end()
        tail = line[start:].strip()
        if tail:
            sentences.append(tail)
    merged: list[str] = []
    for piece in sentences:
        if merged and (len(piece) < min_chars or len(merged[-1]) < min_chars):
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)
    return [part for piece in merged for part in _wrap(piece, max_chars)]


class EspeakPhonemizer:
    """One espeak-ng phonemizer backend, built once and reused for every call.

    Produces exactly what ``kokoro_onnx.Tokenizer.phonemize`` does
    (``preserve_punctuation=True, with_stress=True``, filtered to the model's
    vocabulary, stripped) without building — and leaking — a new backend per
    call. Not thread-safe: espeak-ng holds process-global state, so callers
    serialise (``KokoroTTS`` holds its lock around it).

    Build it after ``kokoro_onnx.Kokoro`` (its tokenizer points phonemizer at
    the bundled espeak-ng library and data).

    Args:
        lang: espeak-ng language, e.g. ``en-us``.
        vocab: Phoneme symbols the model knows; others are dropped.
    """

    def __init__(self, lang: str, vocab: Any) -> None:
        from phonemizer.backend import EspeakBackend

        self._backend = EspeakBackend(lang, preserve_punctuation=True, with_stress=True)
        self._vocab = vocab

    def __call__(self, text: str) -> str:
        """Return Kokoro-ready phonemes for ``text``."""
        out = self._backend.phonemize([text.strip()])
        phonemes = out[0] if out else ""
        return "".join(p for p in phonemes if p in self._vocab).strip()


class KokoroTTS:
    """Kokoro-82M ONNX model, loaded once.

    Args:
        model_path: ``kokoro-v1.0.onnx``.
        voices_path: ``voices-v1.0.bin``.
        threads: onnxruntime intra-op threads (0 = library default).
        lang: espeak-ng language for phonemisation.
    """

    def __init__(
        self, model_path: Path, voices_path: Path, *, threads: int = 0, lang: str = "en-us"
    ) -> None:
        import onnxruntime as ort
        from kokoro_onnx import Kokoro

        ort.set_default_logger_severity(3)  # hide the GPU-discovery warning on CPU hosts
        started = time.perf_counter()
        options = ort.SessionOptions()
        if threads > 0:
            options.intra_op_num_threads = threads
        session = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._kokoro = Kokoro.from_session(session, str(voices_path))
        self._phonemize = EspeakPhonemizer(lang, self._kokoro.tokenizer.vocab)
        self._name = model_path.stem
        self._lang = lang
        self._voices = sorted(self._kokoro.get_voices())
        self._lock = threading.Lock()
        logger.info(
            "tts model loaded model=%s voices=%d load_s=%.2f",
            self._name,
            len(self._voices),
            time.perf_counter() - started,
        )

    @property
    def name(self) -> str:
        """Model name (the ONNX file's stem)."""
        return self._name

    def voices(self) -> list[str]:
        """Return the available voice ids, sorted."""
        return list(self._voices)

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> Speech:
        """Speak ``text`` into an in-memory 16-bit mono WAV.

        Args:
            text: What to say (one sentence for lowest latency).
            voice: A voice id from :meth:`voices`.
            speed: Speaking rate (1.0 = the voice's own; Ovid uses 1.1).

        Returns:
            The WAV bytes and their duration.

        Raises:
            KeyError: Unknown voice.
        """
        import soundfile

        if voice not in self._voices:
            raise KeyError(voice)
        with self._lock:
            phonemes = self._phonemize(text)
            samples, rate = self._kokoro.create(
                phonemes, voice=voice, speed=speed, lang=self._lang, is_phonemes=True
            )
        buf = io.BytesIO()
        soundfile.write(buf, samples, rate, format="WAV", subtype="PCM_16")
        return Speech(wav=buf.getvalue(), duration_s=round(len(samples) / rate, 3))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("Imported by ovid2.voice.server.")
