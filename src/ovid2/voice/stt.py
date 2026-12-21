"""Speech to text: faster-whisper on CPU, audio decoded in memory.

Audio is decoded here with PyAV (any container the browser records —
``audio/webm;codecs=opus``, ``audio/ogg``, WAV, …) into 16 kHz mono float32
and handed to faster-whisper as an array. faster-whisper's own decoder is not
used: it passes an argument PyAV 19 removed, and it accepts file paths, which
would invite writing audio to disk.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = [
    "SAMPLE_RATE",
    "AudioDecodeError",
    "AudioTooLongError",
    "SpeechToText",
    "Transcript",
    "WhisperSTT",
    "decode_audio",
]

logger = logging.getLogger("ovid2.voice")

#: Whisper's input rate.
SAMPLE_RATE: int = 16_000


class AudioDecodeError(ValueError):
    """The uploaded bytes are not audio PyAV can decode."""


class AudioTooLongError(ValueError):
    """The clip is longer than the configured cap."""

    def __init__(self, duration_s: float, max_seconds: float) -> None:
        super().__init__(f"audio is {duration_s:.1f} s, the limit is {max_seconds:.0f} s")
        self.duration_s = duration_s
        self.max_seconds = max_seconds


@dataclass(frozen=True)
class Transcript:
    """What :meth:`SpeechToText.transcribe` returns."""

    text: str
    duration_s: float


class SpeechToText(Protocol):
    """The STT engine the server talks to (stubbed in unit tests)."""

    @property
    def name(self) -> str:
        """Model name, e.g. ``small.en``."""
        ...

    def transcribe(self, audio: bytes, *, max_seconds: float | None = None) -> Transcript:
        """Transcribe one in-memory clip.

        Raises:
            AudioDecodeError: The bytes are not decodable audio.
            AudioTooLongError: The clip is longer than ``max_seconds``.
        """
        ...


def decode_audio(data: bytes, *, rate: int = SAMPLE_RATE) -> NDArray[np.float32]:
    """Decode an in-memory audio file to mono float32 at ``rate`` Hz.

    Args:
        data: The complete file (WAV, WebM/Opus, Ogg, MP3, FLAC, …).
        rate: Output sample rate.

    Returns:
        A 1-D float32 array in ``[-1, 1]``.

    Raises:
        AudioDecodeError: Not audio, or no audio stream.
    """
    import av
    import numpy as np

    if not data:
        raise AudioDecodeError("empty audio")
    chunks: list[Any] = []
    try:
        with av.open(io.BytesIO(data), mode="r") as container:
            if not container.streams.audio:
                raise AudioDecodeError("no audio stream")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
            for frame in container.decode(audio=0):
                chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(frame))
            chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(None))
    except AudioDecodeError:
        raise
    except (av.error.FFmpegError, ValueError, IndexError) as exc:
        raise AudioDecodeError(f"cannot decode audio: {type(exc).__name__}") from exc
    if not chunks:
        raise AudioDecodeError("audio stream has no samples")
    pcm = np.concatenate(chunks).astype(np.float32)
    pcm /= 32768.0
    return pcm


#: A segment Whisper itself thinks is probably not speech *and* is unsure of
#: is dropped: that is where "Thank you." and "you" come from on noise.
NO_SPEECH_PROB = 0.6
LOW_LOGPROB = -1.0


def speech_text(segments: Any) -> str:
    """Join the segments that are speech, dropping likely hallucinations.

    Args:
        segments: faster-whisper segments (anything with ``text``,
            ``no_speech_prob`` and ``avg_logprob``).

    Returns:
        The kept text, whitespace-normalised ('' when nothing is speech).
    """
    kept = []
    for seg in segments:
        no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
        logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
        if no_speech > NO_SPEECH_PROB and logprob < LOW_LOGPROB:
            continue
        text = str(getattr(seg, "text", "") or "").strip()
        if text:
            kept.append(text)
    return " ".join(" ".join(kept).split())


class WhisperSTT:
    """faster-whisper model, loaded once, CPU int8 by default.

    Args:
        model_dir: Folder holding the CTranslate2 model (``model.bin`` …).
        threads: CTranslate2 intra-op threads (16 measured best on the dev host).
        compute_type: CTranslate2 compute type.
        beam_size: 1 = greedy (fast, accurate enough for commands).
        language: Fixed language (``.en`` models are English only).
    """

    def __init__(
        self,
        model_dir: Path,
        *,
        threads: int = 16,
        compute_type: str = "int8",
        beam_size: int = 1,
        language: str = "en",
    ) -> None:
        from faster_whisper import WhisperModel

        started = time.perf_counter()
        self._model = WhisperModel(
            str(model_dir), device="cpu", compute_type=compute_type, cpu_threads=threads
        )
        self._name = model_dir.name
        self._beam_size = beam_size
        self._language = language
        self._lock = threading.Lock()
        logger.info(
            "stt model loaded model=%s threads=%d load_s=%.2f",
            self._name,
            threads,
            time.perf_counter() - started,
        )

    @property
    def name(self) -> str:
        """Model name (the model folder's name)."""
        return self._name

    def transcribe(self, audio: bytes, *, max_seconds: float | None = None) -> Transcript:
        """Transcribe one clip held in memory.

        Args:
            audio: The complete audio file.
            max_seconds: Reject clips longer than this.

        Returns:
            The transcript and the clip's duration.

        Raises:
            AudioDecodeError: Not decodable audio.
            AudioTooLongError: Longer than ``max_seconds``.
        """
        pcm = decode_audio(audio)
        duration_s = len(pcm) / SAMPLE_RATE
        if max_seconds is not None and duration_s > max_seconds:
            raise AudioTooLongError(duration_s, max_seconds)
        with self._lock:
            segments, _info = self._model.transcribe(
                pcm,
                beam_size=self._beam_size,
                language=self._language,
                # Silero VAD (bundled with faster-whisper, offline) cuts the
                # silence and noise Whisper would otherwise "hear" words in.
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
                condition_on_previous_text=False,
            )
            text = speech_text(segments)
        return Transcript(text=text, duration_s=round(duration_s, 3))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("Imported by ovid2.voice.server.")
