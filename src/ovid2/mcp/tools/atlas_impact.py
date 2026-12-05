"""``atlas_impact`` — blast radius of a navigator node."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ovid2.mcp.client import WebApiClient


class AtlasImpactArgs(BaseModel):
    """Arguments for :data:`TOOL_NAME`."""

    node: str = Field(..., description="Node id, or field:<package>/<table>/<FIELD>.")


TOOL_NAME = "atlas_impact"
TOOL_DESCRIPTION = (
    "Everything downstream of a navigator node (configs reading an address, addresses a "
    "config writes, later workflow steps). Call before a delete or rebind. Read-only."
)
ARGS_MODEL = AtlasImpactArgs


async def run(client: WebApiClient, args: AtlasImpactArgs) -> Any:
    """Call ``GET /api/v1/atlas/impact``."""
    return await client.get("/api/v1/atlas/impact", node=args.node)
