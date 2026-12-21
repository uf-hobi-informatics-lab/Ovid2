"""Where the speech models live, and the one-time download (``fetch-models``).

Layout under :func:`models_dir`::

    voice-models/
    ├── whisper/<name>/        # faster-whisper CTranslate2 model (model.bin, …)
    └── kokoro/
        ├── kokoro-v1.0.onnx   # Kokoro-82M, fp32 (int8 is not faster on CPU)
        └── voices-v1.0.bin

Every download is pinned: Whisper by Hugging Face commit, Kokoro by SHA-256.
Files land as ``*.part`` first and are renamed only after verification.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

__all__ = [
    "KOKORO_FILES",
    "KOKORO_MODEL_FILE",
    "KOKORO_VOICES_FILE",
    "MODELS_DIR_ENV",
    "WHISPER_MODELS",
    "ModelFetchError",
    "WhisperModelRef",
    "fetch_models",
    "kokoro_paths",
    "missing_models",
    "models_dir",
    "whisper_dir",
]

#: Explicit override (the voice image mounts the models read-only here).
MODELS_DIR_ENV: str = "OVID2_VOICE_MODELS_DIR"

_KOKORO_RELEASE: str = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
)
KOKORO_MODEL_FILE: str = "kokoro-v1.0.onnx"
KOKORO_VOICES_FILE: str = "voices-v1.0.bin"

#: ``file name -> SHA-256`` of the pinned Kokoro release assets.
KOKORO_FILES: dict[str, str] = {
    KOKORO_MODEL_FILE: "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    KOKORO_VOICES_FILE: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}

_CHUNK: int = 1 << 20


@dataclass(frozen=True)
class WhisperModelRef:
    """A pinned faster-whisper model on the Hugging Face Hub."""

    repo_id: str
    revision: str


#: The Whisper models ``fetch-models`` knows (CTranslate2 conversions).
WHISPER_MODELS: dict[str, WhisperModelRef] = {
    "small.en": WhisperModelRef(
        "Systran/faster-whisper-small.en", "d1d751a5f8271d482d14ca55d9e2deeebbae577f"
    ),
    "base.en": WhisperModelRef(
        "Systran/faster-whisper-base.en", "3d3d5dee26484f91867d81cb899cfcf72b96be6c"
    ),
}


class ModelFetchError(RuntimeError):
    """A model could not be downloaded or failed verification."""


def models_dir(override: str | Path | None = None) -> Path:
    """Return the voice-models folder.

    Precedence: ``override`` → ``$OVID2_VOICE_MODELS_DIR`` →
    ``$XDG_DATA_HOME/ovid2/voice-models`` → ``~/.local/share/ovid2/voice-models``.

    Args:
        override: Explicit folder (``--models-dir``).

    Returns:
        The folder (not created).
    """
    if override:
        return Path(override).expanduser()
    env = os.environ.get(MODELS_DIR_ENV, "").strip()
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "ovid2" / "voice-models"


def whisper_dir(root: Path, name: str) -> Path:
    """Return the folder of the faster-whisper model ``name`` under ``root``."""
    return root / "whisper" / name


def kokoro_paths(root: Path) -> tuple[Path, Path]:
    """Return ``(model.onnx, voices.bin)`` under ``root``."""
    return root / "kokoro" / KOKORO_MODEL_FILE, root / "kokoro" / KOKORO_VOICES_FILE


def missing_models(root: Path, stt_model: str) -> list[str]:
    """List the model files ``serve`` needs that are not under ``root``.

    Args:
        root: The voice-models folder.
        stt_model: Whisper model name, e.g. ``small.en``.

    Returns:
        Relative paths of missing files; empty when ready to serve.
    """
    wanted = [whisper_dir(root, stt_model) / "model.bin", *kokoro_paths(root)]
    return [str(p.relative_to(root)) for p in wanted if not p.is_file()]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, dest: Path, sha256: str, say: Callable[[str], None]) -> None:
    if urlsplit(url).scheme != "https":
        raise ModelFetchError(f"refusing non-https model URL: {url}")
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    say(f"downloading {dest.name}")
    with urlopen(url, timeout=60) as resp, part.open("wb") as out:  # noqa: S310 — https enforced above
        for chunk in iter(lambda: resp.read(_CHUNK), b""):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise ModelFetchError(f"{dest.name}: SHA-256 mismatch (got {digest.hexdigest()})")
    part.chmod(0o644)
    part.replace(dest)


def _fetch_kokoro(root: Path, force: bool, say: Callable[[str], None]) -> list[Path]:
    folder = root / "kokoro"
    folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    out: list[Path] = []
    for name, sha in KOKORO_FILES.items():
        dest = folder / name
        if dest.is_file() and not force and _sha256(dest) == sha:
            say(f"ok {dest.relative_to(root)} (already present)")
        else:
            _download(_KOKORO_RELEASE + name, dest, sha, say)
            say(f"ok {dest.relative_to(root)}")
        out.append(dest)
    return out


def _fetch_whisper(root: Path, name: str, force: bool, say: Callable[[str], None]) -> Path:
    ref = WHISPER_MODELS.get(name)
    if ref is None:
        known = ", ".join(sorted(WHISPER_MODELS))
        raise ModelFetchError(f"unknown Whisper model {name!r} (known: {known})")
    dest = whisper_dir(root, name)
    dest.parent.mkdir(mode=0o755, exist_ok=True)  # ``mkdir(parents=True)`` ignores mode
    if (dest / "model.bin").is_file() and not force:
        say(f"ok {dest.relative_to(root)} (already present)")
        return dest
    # ``fetch-models`` is the one command that may reach the Hub; the
    # library reads HF_HUB_OFFLINE at import time.
    os.environ.pop("HF_HUB_OFFLINE", None)
    from huggingface_hub import snapshot_download

    dest.mkdir(mode=0o755, parents=True, exist_ok=True)
    say(f"downloading {ref.repo_id}@{ref.revision[:12]}")
    snapshot_download(
        repo_id=ref.repo_id,
        revision=ref.revision,
        local_dir=str(dest),
        allow_patterns=["*.json", "*.bin", "*.txt"],
    )
    if not (dest / "model.bin").is_file():
        raise ModelFetchError(f"{ref.repo_id}: download finished without model.bin")
    say(f"ok {dest.relative_to(root)}")
    return dest


def fetch_models(
    root: Path,
    stt_models: Iterable[str],
    *,
    force: bool = False,
    say: Callable[[str], None] = lambda _msg: None,
) -> list[Path]:
    """Download the Whisper model(s) and Kokoro into ``root`` (idempotent).

    Args:
        root: Destination voice-models folder (created 0o755).
        stt_models: Whisper model names to fetch, e.g. ``["small.en"]``.
        force: Re-download even when the files are present.
        say: Progress callback (one short line per step).

    Returns:
        The paths that are now in place.

    Raises:
        ModelFetchError: Unknown model, bad hash or incomplete download.
    """
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    out = [_fetch_whisper(root, name, force, say) for name in stt_models]
    out.extend(_fetch_kokoro(root, force, say))
    return out


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("Use `python -m ovid2.voice fetch-models`.")
