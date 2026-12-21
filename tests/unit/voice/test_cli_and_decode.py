"""``python -m ovid2.voice`` argument handling, the probe, and in-memory decoding."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from ovid2.voice import cli
from ovid2.voice.stt import SAMPLE_RATE, AudioDecodeError

# --------------------------------------------------------------------------- CLI


def test_parser_has_the_three_commands() -> None:
    parser = cli.build_parser()
    for argv in (["fetch-models"], ["serve"], ["probe"]):
        args = parser.parse_args(argv)
        assert callable(args._entry)
    serve = parser.parse_args(["serve"])
    assert serve.bind == "127.0.0.1:8095"
    assert serve.allow_remote is False
    assert serve.stt_model == "small.en"


def test_register_mounts_voice_on_the_main_cli() -> None:
    top = argparse.ArgumentParser()
    cli.register(top.add_subparsers(dest="command"))
    args = top.parse_args(["voice", "serve", "--bind", "127.0.0.1:9000"])
    assert args.bind == "127.0.0.1:9000"
    assert args._entry is cli._cmd_serve


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 2
    assert "fetch-models" in capsys.readouterr().err


def test_serve_refuses_remote_bind(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli.main(["serve", "--bind", "0.0.0.0:8095", "--models-dir", str(tmp_path)])
    assert rc == 2
    assert "--allow-remote" in capsys.readouterr().err


def test_serve_without_models_says_fetch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli.main(["serve", "--models-dir", str(tmp_path)])
    assert rc == 2
    assert "fetch-models" in capsys.readouterr().err


def test_probe_reports_unreachable_sidecar(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["probe", "--url", "http://127.0.0.1:1"]) == 1
    assert "voice probe failed" in capsys.readouterr().err


def test_probe_rejects_non_http_url(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["probe", "--url", "file:///etc/passwd"]) == 1
    assert "must be http" in capsys.readouterr().err


def test_probe_http_round_trip(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_http(
        url: str, data: bytes | None = None, ctype: str | None = None
    ) -> tuple[bytes, float]:
        if url.endswith("/healthz"):
            return json.dumps(
                {"stt_model": "small.en", "tts_model": "k", "voices": ["a"]}
            ).encode(), 0.01
        if url.endswith("/tts"):
            assert data is not None and json.loads(data)["voice"] == "am_echo"
            return b"RIFFwav", 0.5
        return json.dumps({"text": cli.PROBE_SENTENCE.lower(), "duration_s": 4.2}).encode(), 0.6

    monkeypatch.setattr(cli, "_http", fake_http)
    assert cli.main(["probe"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["word_match"] == 1.0
    assert report["stt_model"] == "small.en"
    assert "text" not in report


@pytest.mark.parametrize(
    ("heard", "score"),
    [("Run the nightly workflow", 0.429), ("", 0.0), (cli.PROBE_SENTENCE.upper(), 1.0)],
)
def test_word_overlap(heard: str, score: float) -> None:
    assert cli._word_overlap(cli.PROBE_SENTENCE, heard) == score


# --------------------------------------------------------------------------- decode


def test_decode_audio_resamples_to_16k_mono(wav_factory: Callable[..., bytes]) -> None:
    pytest.importorskip("av")
    from ovid2.voice.stt import decode_audio

    pcm = decode_audio(wav_factory(seconds=1.0, rate=8_000))
    assert pcm.dtype.name == "float32"
    assert pcm.ndim == 1
    assert abs(len(pcm) - SAMPLE_RATE) < SAMPLE_RATE * 0.02
    assert 0.1 < float(abs(pcm).max()) <= 1.0


@pytest.mark.parametrize("data", [b"", b"definitely not audio", b"RIFF\x00\x00"])
def test_decode_audio_rejects_garbage(data: bytes) -> None:
    pytest.importorskip("av")
    from ovid2.voice.stt import decode_audio

    with pytest.raises(AudioDecodeError):
        decode_audio(data)


def test_speech_text_drops_likely_hallucinations() -> None:
    from types import SimpleNamespace as Seg

    from ovid2.voice.stt import speech_text

    segs = [
        Seg(text=" Show me the navigator.", no_speech_prob=0.05, avg_logprob=-0.2),
        Seg(text=" Thank you.", no_speech_prob=0.9, avg_logprob=-1.4),
        Seg(text=" please", no_speech_prob=0.7, avg_logprob=-0.3),  # unsure only once: kept
    ]
    assert speech_text(segs) == "Show me the navigator. please"
    assert speech_text([Seg(text=" you", no_speech_prob=0.95, avg_logprob=-1.8)]) == ""
    assert speech_text([]) == ""
