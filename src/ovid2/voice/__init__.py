"""Local speech sidecar: speech to text and text to speech on the host's CPU.

``ovid2.voice`` is an **executor-tier** package. It runs as its own small
HTTP service (``python -m ovid2.voice serve``, default ``127.0.0.1:8095``)
that the web tier calls over loopback; the web tier and the MCP server never
import it (``tests/contract/test_voice_tier_isolation.py``).

PHI posture:

* Audio never leaves the host and is never written to disk. Uploads are
  decoded from memory, answers are encoded into memory.
* Logs carry durations, byte counts and character counts only — never a
  transcript, never the text that was spoken.
* Models are loaded once from a local folder with ``HF_HUB_OFFLINE=1``; only
  ``fetch-models`` touches the network.

Importing this package is cheap: the speech libraries (``faster_whisper``,
``kokoro_onnx``, ``onnxruntime``, ``av``, ``soundfile``) are imported lazily
inside :mod:`ovid2.voice.stt` / :mod:`ovid2.voice.tts` when a model loads.
"""

from __future__ import annotations

__all__ = [
    "DEFAULT_BIND",
    "DEFAULT_STT_MODEL",
    "DEFAULT_VOICE",
]

#: Loopback-only default, mirroring ``ovid2 web``'s secure default.
DEFAULT_BIND: str = "127.0.0.1:8095"

#: faster-whisper model (int8 on CPU); ``base.en`` is the documented fallback.
DEFAULT_STT_MODEL: str = "small.en"

#: Kokoro-82M voice used when a request names none.
DEFAULT_VOICE: str = "am_echo"
