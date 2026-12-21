"""Sample bundle of the voice + generative-UI demo.

``data/`` holds the fixed synthetic PCORnet-shaped CSV files written by
``scripts/demo/gen_voice_demo_data.py`` (no real people or sites; exactly 12
encounters carry an ``ADMIT_DATE`` in 2099). ``pipelines/`` holds the
``voice_demo`` pipeline package and ``pack/`` the YAML-only folder pack whose
health package selects the demo's checks. :mod:`ovid2.demo.voice_reset` copies
all three into place; nothing here is imported.
"""
