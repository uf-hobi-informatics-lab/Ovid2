"""Demo set-ups: idempotent resets that put a known demo back in place.

Each module owns one demo (``voice_reset`` for the voice + generative-UI
demo). A reset writes only through the owning services, the same way the
installer's self-test does, so audit rows and validation stay as usual.
"""
