"""Command line for the voice sidecar: ``fetch-models``, ``serve``, ``probe``.

Run as ``python -m ovid2.voice <command>``. The main ``ovid2`` CLI mounts the
same commands as ``ovid2 voice <command>`` through :func:`register`
(``register(subparsers)`` / ``set_defaults(_entry=…)`` like every
``ovid2.cli`` subcommand module).

Output goes to stdout through :func:`_out` (this module is a CLI; the
``ovid2.cli`` print waiver does not reach this package).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import urllib.error
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from ovid2.voice import DEFAULT_BIND, DEFAULT_STT_MODEL, DEFAULT_VOICE

__all__ = ["PROBE_SENTENCE", "build_parser", "main", "register"]

logger = logging.getLogger("ovid2.voice")

#: Fixed, PHI-free sentence the probe speaks and then transcribes back.
PROBE_SENTENCE: str = "Run the nightly workflow on the demo data and show me the failed checks."


def _out(line: str = "") -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _err(line: str) -> None:
    sys.stderr.write(line + "\n")


def _add_models_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--models-dir",
        default=None,
        help="Voice-models folder (default: $OVID2_VOICE_MODELS_DIR, else "
        "$XDG_DATA_HOME/ovid2/voice-models).",
    )


def _add_stt_model(parser: argparse.ArgumentParser) -> None:
    from ovid2.voice.models import WHISPER_MODELS

    parser.add_argument(
        "--stt-model",
        default=DEFAULT_STT_MODEL,
        choices=sorted(WHISPER_MODELS),
        help=f"faster-whisper model (default: {DEFAULT_STT_MODEL}; base.en is the fallback).",
    )


def _add_commands(parser: argparse.ArgumentParser) -> None:
    """Attach ``fetch-models`` / ``serve`` / ``probe`` under ``parser``."""
    from ovid2.voice.server import Limits

    sub = parser.add_subparsers(dest="voice_command", metavar="COMMAND")
    parser.set_defaults(_entry=_cmd_help, _voice_parser=parser)

    fetch = sub.add_parser("fetch-models", help="Download the speech models (one time).")
    _add_models_dir(fetch)
    fetch.add_argument(
        "--stt-model",
        action="append",
        dest="stt_models",
        metavar="NAME",
        help=f"Whisper model to fetch; repeatable (default: {DEFAULT_STT_MODEL}).",
    )
    fetch.add_argument("--force", action="store_true", help="Re-download present files.")
    fetch.set_defaults(_entry=_cmd_fetch)

    defaults = Limits()
    srv = sub.add_parser("serve", help="Serve /stt, /tts, /split and /healthz.")
    srv.add_argument("--bind", default=DEFAULT_BIND, help=f"host:port (default: {DEFAULT_BIND}).")
    srv.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow a non-loopback bind. The sidecar does not authenticate callers.",
    )
    _add_models_dir(srv)
    _add_stt_model(srv)
    srv.add_argument("--stt-threads", type=int, default=16, help="Whisper CPU threads.")
    srv.add_argument(
        "--tts-threads", type=int, default=0, help="Kokoro CPU threads (0 = onnxruntime default)."
    )
    srv.add_argument("--voice", default=DEFAULT_VOICE, help="Default Kokoro voice.")
    srv.add_argument(
        "--max-audio-seconds",
        type=float,
        default=defaults.max_audio_seconds,
        help="Reject longer clips.",
    )
    srv.add_argument(
        "--max-audio-bytes", type=int, default=defaults.max_audio_bytes, help="Upload cap."
    )
    srv.add_argument(
        "--max-text-chars", type=int, default=defaults.max_text_chars, help="/tts text cap."
    )
    srv.set_defaults(_entry=_cmd_serve)

    probe = sub.add_parser(
        "probe", help="Speak a fixed sentence, transcribe it back, report timings."
    )
    probe.add_argument(
        "--url",
        default=f"http://{DEFAULT_BIND}",
        help=f"Running sidecar to probe (default: http://{DEFAULT_BIND}).",
    )
    probe.add_argument(
        "--in-process",
        action="store_true",
        help="Load the models in this process instead of calling a server.",
    )
    _add_models_dir(probe)
    _add_stt_model(probe)
    probe.add_argument("--voice", default=DEFAULT_VOICE, help="Voice to speak with.")
    probe.set_defaults(_entry=_cmd_probe)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``ovid2 voice …`` on the top-level ``ovid2`` parser."""
    parser = subparsers.add_parser(
        "voice",
        help="Local speech sidecar (speech to text, text to speech).",
        description="Whisper + Kokoro on this host's CPU. Audio never leaves the host.",
    )
    _add_commands(parser)


def build_parser() -> argparse.ArgumentParser:
    """Return the parser behind ``python -m ovid2.voice``."""
    parser = argparse.ArgumentParser(
        prog="python -m ovid2.voice",
        description="Local speech sidecar for Ovid2 (Whisper + Kokoro on CPU).",
    )
    _add_commands(parser)
    return parser


def _cmd_help(args: argparse.Namespace) -> int:
    args._voice_parser.print_help(sys.stderr)
    return 2


def _cmd_fetch(args: argparse.Namespace) -> int:
    from ovid2.voice.models import ModelFetchError, fetch_models, models_dir

    root = models_dir(args.models_dir)
    names = args.stt_models or [DEFAULT_STT_MODEL]
    _out(f"voice models -> {root}")
    try:
        fetch_models(root, names, force=args.force, say=lambda m: _out(f"  {m}"))
    except (ModelFetchError, OSError, urllib.error.URLError) as exc:
        _err(f"fetch-models failed: {exc}")
        return 1
    _out("done")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from ovid2.voice.models import models_dir
    from ovid2.voice.server import Limits, RemoteBindRefusedError, serve

    limits = Limits(
        max_audio_bytes=args.max_audio_bytes,
        max_audio_seconds=args.max_audio_seconds,
        max_text_chars=args.max_text_chars,
    )
    try:
        serve(
            bind=args.bind,
            allow_remote=args.allow_remote,
            models_root=models_dir(args.models_dir),
            stt_model=args.stt_model,
            stt_threads=args.stt_threads,
            tts_threads=args.tts_threads,
            limits=limits,
            default_voice=args.voice,
        )
    except (RemoteBindRefusedError, ValueError, FileNotFoundError) as exc:
        _err(f"voice serve: {exc}")
        return 2
    return 0


def _word_overlap(expected: str, heard: str) -> float:
    def words(s: str) -> list[str]:
        return "".join(c.lower() if c.isalnum() else " " for c in s).split()

    want, got = words(expected), set(words(heard))
    return round(sum(w in got for w in want) / len(want), 3) if want else 0.0


def _http(url: str, data: bytes | None = None, ctype: str | None = None) -> tuple[bytes, float]:
    request = Request(url, data=data, method="POST" if data is not None else "GET")  # noqa: S310 — scheme checked by caller
    if ctype:
        request.add_header("Content-Type", ctype)
    started = time.perf_counter()
    with urlopen(request, timeout=60) as resp:  # noqa: S310 — http(s) only, checked by caller
        body: bytes = resp.read()
    return body, time.perf_counter() - started


def _probe_http(base: str, voice: str) -> dict[str, Any]:
    if urlsplit(base).scheme not in {"http", "https"}:
        raise ValueError(f"--url must be http(s), got {base!r}")
    base = base.rstrip("/")
    health_raw, _ = _http(f"{base}/healthz")
    health = json.loads(health_raw)
    tts_body = json.dumps({"text": PROBE_SENTENCE, "voice": voice}).encode()
    wav, tts_s = _http(f"{base}/tts", tts_body, "application/json")
    stt_raw, stt_s = _http(f"{base}/stt", wav, "audio/wav")
    heard = json.loads(stt_raw)
    return {
        "mode": "http",
        "url": base,
        "stt_model": health.get("stt_model"),
        "tts_model": health.get("tts_model"),
        "voices": len(health.get("voices", [])),
        "tts_s": round(tts_s, 3),
        "wav_bytes": len(wav),
        "stt_s": round(stt_s, 3),
        "audio_s": heard.get("duration_s"),
        "word_match": _word_overlap(PROBE_SENTENCE, heard.get("text", "")),
    }


def _probe_local(args: argparse.Namespace) -> dict[str, Any]:
    from ovid2.voice.models import models_dir
    from ovid2.voice.server import load_engines

    started = time.perf_counter()
    stt, tts = load_engines(models_dir(args.models_dir), stt_model=args.stt_model)
    load_s = time.perf_counter() - started
    started = time.perf_counter()
    speech = tts.synthesize(PROBE_SENTENCE, args.voice)
    tts_s = time.perf_counter() - started
    started = time.perf_counter()
    heard = stt.transcribe(speech.wav)
    stt_s = time.perf_counter() - started
    return {
        "mode": "in-process",
        "stt_model": stt.name,
        "tts_model": tts.name,
        "load_s": round(load_s, 3),
        "tts_s": round(tts_s, 3),
        "wav_bytes": len(speech.wav),
        "stt_s": round(stt_s, 3),
        "audio_s": heard.duration_s,
        "word_match": _word_overlap(PROBE_SENTENCE, heard.text),
    }


def _cmd_probe(args: argparse.Namespace) -> int:
    try:
        report = _probe_local(args) if args.in_process else _probe_http(args.url, args.voice)
    except (OSError, ValueError, KeyError) as exc:
        _err(f"voice probe failed: {type(exc).__name__}: {exc}")
        return 1
    report["ok"] = report["word_match"] >= 0.8
    _out(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point of ``python -m ovid2.voice``.

    Args:
        argv: Arguments (default: ``sys.argv[1:]``).

    Returns:
        Process exit code.
    """
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s %(message)s"
        )
    for noisy in ("httpx", "httpx2", "huggingface_hub", "urllib3", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    args = build_parser().parse_args(argv)
    return int(args._entry(args))


if __name__ == "__main__":
    raise SystemExit(main())
