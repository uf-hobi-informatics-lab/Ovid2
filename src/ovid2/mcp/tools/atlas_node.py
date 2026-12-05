"""``atlas_node`` — details of one navigator node."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, Field

from ovid2.mcp.client import WebApiClient


class AtlasNodeArgs(BaseModel):
    """Arguments for :data:`TOOL_NAME`."""

    node_id: str = Field(
        ...,
        description="Node id, e.g. config:DC_CHECKS, address:CHAR_DEMO, engine:duck.",
        pattern=r"^(config|address|engine|package|account|workflow):[A-Za-z0-9_.:/-]{1,128}$",
    )


TOOL_NAME = "atlas_node"
TOOL_DESCRIPTION = (
    "Details of one navigator node: a run config with its recent jobs, an address / "
    "account / engine / workflow definition (secret-free) or a package's lineage. "
    "Read-only."
)
ARGS_MODEL = AtlasNodeArgs


async def run(client: WebApiClient, args: AtlasNodeArgs) -> Any:
    """Call ``GET /api/v1/atlas/nodes/{node_id}``."""
    return await client.get("/api/v1/atlas/nodes/" + quote(args.node_id, safe=":/"))
