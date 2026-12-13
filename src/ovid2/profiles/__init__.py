"""Settings profiles — one YAML document for a whole installation.

A *profile* is a declarative snapshot of everything an operator configures:
global settings (``settings.json``), runtime environment (binds, paths, image
— the ``OVID2_*`` variables read at import time), enabled domain packs, and the
per-workspace engines, connections, addresses and LLM connections. It never
holds a secret value, only ``secret_ref`` names.

Profiles are **applied snapshots, not the store**: the live stores keep their
own loaders and validating, auditing writers. A profile is *captured from*
them (:func:`ovid2.profiles.capture.capture`) and *applied onto* them
(:func:`ovid2.profiles.apply.apply`) through a :class:`ProfileWriters`
implementation supplied by the caller's tier.

This package is tier-neutral: it imports only the standard library, ``yaml``,
``jsonschema``, ``ovid2.config`` and ``ovid2.workspaces`` at module level, so
the web tier, the CLI and the installer can all import it
(``tests/contract/test_profiles_tier_neutral.py``). ADR:
the adr-settings-profiles design note.
"""

from __future__ import annotations

from ovid2.profiles.model import ApplyResult, Change, Issue, ProfileError

__all__ = ["ApplyResult", "Change", "Issue", "ProfileError"]
