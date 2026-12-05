"""``atlas_graph`` — the whole pipeline navigator of the workspace (static)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from ovid2.mcp.client import WebApiClient


class AtlasGraphArgs(BaseModel):
    """No arguments."""


TOOL_NAME = "atlas_graph"
TOOL_DESCRIPTION = (
    "The whole navigator graph: storage accounts, addresses, engines, packages, run "
    "configs and workflows as nodes plus the beams between them (reads, writes, "
    "runs_on, implements, holds, step, flows). Static metadata only. Read-only."
)
ARGS_MODEL = AtlasGraphArgs


async def run(client: WebApiClient, args: AtlasGraphArgs) -> Any:
    """Call ``GET /api/v1/atlas``."""
    return await client.get("/api/v1/atlas")
