# Ovid2 voice sidecar image (``ovid2-voice:latest``).
#
# Slim on purpose: it installs the ``ovid2`` wheel with ``--no-deps`` and then
# only the ``[voice]`` extra (faster-whisper, kokoro-onnx, onnxruntime, PyAV,
# soundfile, uvicorn, …), read back from the wheel's own metadata so the list
# lives in one place (pyproject.toml). ``ovid2.voice`` needs nothing else —
# no JRE, no Spark, no Snowflake. The main ``ovid2`` image is unchanged.
#
# Models are NOT baked in. Fetch them once on the host
# (``python -m ovid2.voice fetch-models``) and mount the folder read-only.
#
# Build (from repo root):
#   docker build -f docker/voice.Dockerfile -t ovid2-voice:latest .
#
# Run (published on loopback only; read-only root, so audio cannot land on disk):
#   docker run --rm --read-only --tmpfs /tmp:rw,exec,size=64m \
#     -p 127.0.0.1:8095:8095 \
#     -v "${XDG_DATA_HOME:-$HOME/.local/share}/ovid2/voice-models:/models:ro" \
#     ovid2-voice:latest
#
# ``--tmpfs /tmp`` is required with ``--read-only``: phonemizer's espeak
# backend copies the espeak-ng shared library (~1 MB) into a
# ``tempfile.mkdtemp()`` folder. ``ovid2.voice.tts`` builds that backend once
# per process, so /tmp stays flat however many sentences are spoken. The copy
# is the library, never audio or text; the tmpfs keeps even it in memory.
# ``exec`` is needed because the copy is ``dlopen``ed (tmpfs defaults to noexec).
#
# Inside the container the sidecar binds 0.0.0.0 with --allow-remote so the
# published port reaches it; keep the ``-p 127.0.0.1:…`` form so the host side
# stays loopback-only.

# Python 3.13, not the main image's 3.14: kokoro-onnx 0.5+ declares
# ``Requires-Python <3.14``, so on 3.14 pip falls back to kokoro-onnx 0.4.7 +
# phonemizer-fork 3.3.1. 3.13 gets the stack the Phase 0 timings were measured
# on (kokoro-onnx 0.6.x, phonemizer 3.6). ``ovid2.voice`` works on both.
ARG PYTHON_IMAGE=python:3.13-slim

FROM ${PYTHON_IMAGE} AS builder
COPY pyproject.toml README.md /build/
COPY src /build/src
RUN pip3 install --no-cache-dir hatchling build \
    && cd /build \
    && python3 -m build --wheel --outdir /wheels

FROM ${PYTHON_IMAGE} AS final
COPY --from=builder /wheels/*.whl /tmp/
RUN set -e; whl="$(ls /tmp/*.whl)"; \
    pip3 install --no-cache-dir --no-deps "${whl}"; \
    python3 -c "import importlib.metadata as m; print('\n'.join(r.partition(';')[0].strip() for r in m.requires('ovid2') if 'extra==\'voice\'' in r.partition(';')[2].replace(chr(34), chr(39)).replace(' ', '')))" > /tmp/voice-requirements.txt; \
    cat /tmp/voice-requirements.txt; test -s /tmp/voice-requirements.txt; \
    pip3 install --no-cache-dir -r /tmp/voice-requirements.txt; \
    rm -f /tmp/*.whl /tmp/voice-requirements.txt; \
    python3 -c "import ovid2.voice.server, faster_whisper, kokoro_onnx, av, soundfile; print('ovid2.voice ok')"

RUN useradd --system --uid 10095 --home-dir /nonexistent --shell /usr/sbin/nologin ovid2voice
USER ovid2voice

ENV OVID2_VOICE_MODELS_DIR=/models \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

EXPOSE 8095
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8095/healthz', timeout=4)"

ENTRYPOINT ["python3", "-m", "ovid2.voice"]
CMD ["serve", "--bind", "0.0.0.0:8095", "--allow-remote"]
