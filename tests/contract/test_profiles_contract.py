"""Contract: settings profiles stay generated, catalogued and tier-neutral.

* The checked-in ``settings_profile.v1.json`` equals what
  ``ovid2 profile schema --write`` generates from ``GlobalSettings`` and the
  runtime catalogue — neither editor's form is ever maintained by hand.
* Every runtime field maps to an ``OVID2_*`` variable that the code reads and
  the manual documents; ``OVID2_DEPLOYMENT`` is never one of them (a profile
  must not be able to switch an installation to dev mode).
* Importing :mod:`ovid2.profiles` loads no web, pipeline, engine or SDK
  module, so every tier may import it.

ADR: the adr-settings-profiles design note.
"""

from __future__ import annotations

import json
import subprocess
import sys
from importlib import resources
from pathlib import Path

import pytest

from ovid2.profiles.runtime_catalogue import RUNTIME_FIELDS
from ovid2.profiles.schema import SCHEMA_FILE, render_schema
from tests.contract.test_tier_import_closure import WEB_FORBIDDEN

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "ovid2"

_PROBE = r"""
import json, sys
import ovid2.profiles
from ovid2.profiles import apply, capture, checks, diff, envfile, schema, store, yamlio
schema.load_schema()
print(json.dumps(sorted(sys.modules)))
"""

#: ``ovid2`` roots the profiles package must not load at import time.
_FORBIDDEN_OVID2: tuple[str, ...] = (
    "ovid2.web",
    "ovid2.core",
    "ovid2.installer",
    "ovid2.cli",
    "ovid2.drivers",
    "ovid2.connections",
    "ovid2.llm",
    "ovid2.mcp",
)


def _matches(name: str, roots: tuple[str, ...]) -> bool:
    return any(name == r or name.startswith(r + ".") for r in roots)


@pytest.mark.contract
def test_profile_schema_file_is_generated() -> None:
    ref = resources.files("ovid2.resources.schemas") / SCHEMA_FILE
    assert ref.read_text(encoding="utf-8") == render_schema(), (
        f"{SCHEMA_FILE} is stale. Run: ovid2 profile schema --write"
    )


@pytest.mark.contract
def test_runtime_fields_are_real_documented_variables() -> None:
    envs = [f.env for f in RUNTIME_FIELDS]
    assert len(envs) == len(set(envs)), "a variable is mapped twice"
    assert "OVID2_DEPLOYMENT" not in envs
    manual = (SRC / "resources" / "manual" / "10-reference" / "environment.md").read_text(
        encoding="utf-8"
    )
    code = "\n".join(
        p.read_text(encoding="utf-8") for p in SRC.rglob("*.py") if "profiles" not in p.parts
    )
    undocumented = [e for e in envs if f"`{e}`" not in manual]
    unread = [e for e in envs if e not in code]
    assert not undocumented, f"not in the manual's environment reference: {undocumented}"
    assert not unread, f"no code outside ovid2.profiles reads: {unread}"
    for spec in RUNTIME_FIELDS:
        assert spec.help and spec.restart, spec.path
        assert bool(spec.choices) == (spec.type == "choice"), spec.path


@pytest.mark.contract
def test_profiles_import_closure_is_tier_neutral() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _PROBE],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    modules: list[str] = json.loads(completed.stdout.strip().splitlines()[-1])
    heavy = sorted(m for m in modules if _matches(m, tuple(WEB_FORBIDDEN)))
    tiered = sorted(m for m in modules if _matches(m, _FORBIDDEN_OVID2))
    assert not heavy, f"ovid2.profiles loads heavy modules: {heavy[:8]}"
    assert not tiered, f"ovid2.profiles loads tier modules at import time: {tiered[:8]}"
