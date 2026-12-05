"""Unit tests — the navigator MCP tools (atlas_* + patch_pipeline_config)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

ATLAS_TOOLS = {
    "atlas_graph",
    "atlas_live",
    "atlas_node",
    "atlas_config_runs",
    "atlas_impact",
    "atlas_rebind_candidates",
    "atlas_subgraph",
    "patch_pipeline_config",
}


def test_atlas_tools_discovered() -> None:
    from ovid2.mcp import tools as tools_pkg

    assert {s.name for s in tools_pkg.discover_tools()} >= ATLAS_TOOLS


def test_atlas_tools_round_trip(
    mcp_client: Any, isolated_xdg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import anyio

    from ovid2.mcp.tools import (
        atlas_config_runs,
        atlas_graph,
        atlas_impact,
        atlas_live,
        atlas_node,
        atlas_rebind_candidates,
        patch_pipeline_config,
    )
    from ovid2.web.models import PipelineTrigger, PipelineWrite
    from ovid2.web.services import pipelines_svc

    monkeypatch.setenv("OVID2_PIPELINES_DIR", str(tmp_path / "pl"))
    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    for name in ("a", "b", "c"):
        (configs / f"x_{name}.json").write_text(
            json.dumps({"src_name": "disc", "src_args": {"path": str(tmp_path / name)}}),
            encoding="utf-8",
        )
    pipelines_svc.write_pipeline(
        "one",
        PipelineWrite(
            kind="copy",
            pipeline="one",
            input_address="x_a",
            output_address="x_b",
            tables=["t"],
            engine="duckdb",
            trigger=PipelineTrigger(type="manual"),
        ),
        create_only=True,
    )

    async def _call() -> None:
        g = await atlas_graph.run(mcp_client, atlas_graph.AtlasGraphArgs())
        assert any(n["id"] == "config:one" for n in g["nodes"])
        live = await atlas_live.run(mcp_client, atlas_live.AtlasLiveArgs())
        assert live["jobs"] == []
        node = await atlas_node.run(mcp_client, atlas_node.AtlasNodeArgs(node_id="config:one"))
        assert node["config"]["output_address"] == "x_b"
        runs = await atlas_config_runs.run(
            mcp_client, atlas_config_runs.AtlasConfigRunsArgs(config="one")
        )
        assert runs["runs"] == []
        imp = await atlas_impact.run(mcp_client, atlas_impact.AtlasImpactArgs(node="address:x_a"))
        assert "config:one" in imp["nodes"]
        cand = await atlas_rebind_candidates.run(
            mcp_client,
            atlas_rebind_candidates.AtlasRebindCandidatesArgs(config="one", role="output"),
        )
        targets = {c["target"]: c for c in cand["candidates"]}
        assert targets["x_b"]["current"] is True and "x_c" in targets
        res = await patch_pipeline_config.run(
            mcp_client,
            patch_pipeline_config.PatchPipelineConfigArgs(name="one", output_address="x_c"),
        )
        assert res["action"] == "updated"
        after = pipelines_svc.get_pipeline("one")
        assert after is not None
        assert after.output_address == "x_c" and after.input_address == "x_a"
        assert after.tables == ["t"] and after.engine == "duckdb"

    anyio.run(_call)
