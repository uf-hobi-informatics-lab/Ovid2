"""``atlas_config_runs`` — run history of one saved pipeline config."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, Field

from ovid2.mcp.client import WebApiClient


class AtlasConfigRunsArgs(BaseModel):
    """Arguments for :data:`TOOL_NAME`."""

    config: str = Field(..., description="Saved pipeline config name.")
    limit: int = Field(20, ge=1, le=200)


TOOL_NAME = "atlas_config_runs"
TOOL_DESCRIPTION = (
    "Run history of one saved pipeline config, newest first: status, timings, engine "
    "and done / failed table counts per run. Read-only."
)
ARGS_MODEL = AtlasConfigRunsArgs


async def run(client: WebApiClient, args: AtlasConfigRunsArgs) -> Any:
    """Call ``GET /api/v1/atlas/runs/{config}``."""
    return await client.get("/api/v1/atlas/runs/" + quote(args.config, safe=""), limit=args.limit)
