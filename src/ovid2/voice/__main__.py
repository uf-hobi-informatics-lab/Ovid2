"""``python -m ovid2.voice`` — the voice sidecar's entry point (see :mod:`ovid2.voice.cli`)."""

from __future__ import annotations

from ovid2.voice.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
