"""Contract: an ``ovid2 dev`` instance's state never escapes its root.

Two guarantees:

1. Every state location the web tier / executor resolves (scheduler DB,
   settings, secrets, address configs, connections, engines, LLMs,
   pipelines, logs, exports, archive, work dir) lands inside the
   instance root when the process runs with
   :func:`ovid2.cli.dev.instance_env`.
2. Every ``OVID2_*_DIR`` / ``*_FILE`` / ``*_DB`` env override that exists
   in ``src/ovid2`` is classified: either stripped from a dev instance's
   environment (``_LEAKY_ENV`` — it would point at someone else's state)
   or explicitly listed as intentionally shared read-only input. A new
   override added without a decision fails here.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from ovid2.cli import dev

#: Overrides deliberately inherited by dev instances: shared, read-mostly
#: reference data / inputs, not per-instance state.
_SHARED_OK: frozenset[str] = frozenset(
    {
        "OVID2_MATERIAL_DIR",
        "OVID2_DATA_DIR",
        "OVID2_CREDENTIALS_DIR",
        # Content-addressed Parquet copy of shared vocabulary files
        # (keyed by source size+mtime): safe — and desirable — to share.
        "OVID2_VOCAB_CACHE_DIR",
        # Pre-installed DuckDB extensions (read-only, image-baked).
        "OVID2_DUCKDB_EXTENSION_DIR",
        # Read-only ``ovid2_pipelines`` code tree (CLI / web sys.path).
        "OVID2_PIPELINE_PACKAGES_DIR",
        # legacy_ovid profile: vendored legacy code + Datavant credential
        # file name inside OVID2_CREDENTIALS_DIR (read-only shared inputs).
        "OVID2_LEGACY_VENDOR_DIR",
        "OVID2_DV_CREDENTIALS_FILE",
        # Where `ovid2 dev alias` writes wrapper commands (~/.local/bin):
        # the user's own command folder, read by host tooling only.
        "OVID2_BIN_DIR",
        # Voice sidecar's speech models (Whisper / Kokoro): large, pinned by
        # hash, read-only at serve time — one download per host is the point.
        "OVID2_VOICE_MODELS_DIR",
    }
)

_SRC = Path(__file__).resolve().parents[2] / "src" / "ovid2"


@pytest.mark.contract
def test_every_path_override_is_classified() -> None:
    pattern = re.compile(r"OVID2_[A-Z0-9_]+?(?:_DIR|_FILE|_DB)\b")
    found: set[str] = set()
    for py in _SRC.rglob("*.py"):
        found.update(pattern.findall(py.read_text(encoding="utf-8")))
    unclassified = sorted(found - set(dev._LEAKY_ENV) - _SHARED_OK)
    assert not unclassified, (
        "New OVID2_* path override(s) must be added to ovid2.cli.dev._LEAKY_ENV "
        "(per-instance state) or _SHARED_OK in this test (shared input): " + ", ".join(unclassified)
    )


@pytest.mark.contract
def test_resolved_state_paths_stay_inside_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "inst"
    env = dev.instance_env(
        root, name="a", host="127.0.0.1", port=8100, mcp_port=8101, image="ovid2:dev-t", base={}
    )
    for key in dev._LEAKY_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(root.parent)

    import ovid2.config.settings as core_settings
    from ovid2.config import connections, engines, llms
    from ovid2.config import paths as xdg
    from ovid2.display.renderers import json_file
    from ovid2.web import settings as web_settings
    from ovid2.web.services import settings_svc

    core_settings = importlib.reload(core_settings)

    resolved = {
        "config_dir": xdg.config_dir(),
        "secrets_dir": xdg.secrets_dir(),
        "configs_dir": xdg.configs_dir(),
        "cache_dir": xdg.cache_dir(),
        "state_dir": xdg.state_dir(),
        "runtime_dir": xdg.runtime_dir(),
        "scheduler_db": web_settings.web_db_path(),
        "web_logs": web_settings.web_log_dir(),
        "settings_json": settings_svc.settings_path(),
        "connections": connections.connections_dir(),
        "engines": engines.engines_dir(),
        "llms": llms.llms_dir(),
        "archive": json_file._default_archive_dir(),
        "work_dir": core_settings.WORK_DIR,
    }
    escaped = {k: str(v) for k, v in resolved.items() if not Path(v).is_relative_to(root)}
    assert not escaped, f"dev-instance state escaped {root}: {escaped}"


@pytest.mark.contract
def test_two_instances_share_nothing_they_write(tmp_path: Path) -> None:
    """Roots, XDG trees, image tags, cookies and run ids never overlap."""
    leaked = {
        "OVID2_INSTANCE_ID": "20260101-000000-abcdef",
        "OVID2_WORK_DIR": "/shared/work",
        "OVID2_DOCKER_IMAGE": "ovid2:latest",
    }
    envs = {
        name: dev.instance_env(
            tmp_path / name,
            name=name,
            host="127.0.0.1",
            port=port,
            mcp_port=port + 1,
            image=dev.default_image(name),
            base=leaked,
        )
        for name, port in (("a", 8100), ("b", 8102))
    }
    a, b = envs["a"], envs["b"]
    for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                "XDG_RUNTIME_DIR", "OVID2_WORK_DIR", "OVID2_DOCKER_IMAGE", "OVID2_WEB_BIND",
                "OVID2_MCP_BIND"):  # fmt: skip
        assert a[key] != b[key], key
    assert "OVID2_INSTANCE_ID" not in a and "OVID2_INSTANCE_ID" not in b
    assert "ovid2:latest" not in (a["OVID2_DOCKER_IMAGE"], b["OVID2_DOCKER_IMAGE"])
    assert dev.cookie_name("a") != dev.cookie_name("b")
