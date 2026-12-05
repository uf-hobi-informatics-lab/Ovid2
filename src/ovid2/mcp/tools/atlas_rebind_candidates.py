"""``atlas_rebind_candidates`` — compatible inputs / outputs / engines / packages."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ovid2.mcp.client import WebApiClient


class AtlasRebindCandidatesArgs(BaseModel):
    """Arguments for :data:`TOOL_NAME`."""

    config: str = Field(..., description="Saved pipeline config name.")
    role: Literal["input", "output", "engine", "package"]
    limit: int = Field(50, ge=1, le=200)


TOOL_NAME = "atlas_rebind_candidates"
TOOL_DESCRIPTION = (
    "Every address (role input / output), engine or package a saved pipeline config "
    "could be re-bound to, each with ok / reason from the navigator's compatibility "
    "check (read-only outputs, engine <-> storage, capability plan); compatible first. "
    "Save a choice with patch_pipeline_config. Read-only."
)
ARGS_MODEL = AtlasRebindCandidatesArgs


async def run(client: WebApiClient, args: AtlasRebindCandidatesArgs) -> Any:
    """Call ``GET /api/v1/atlas/rebind:candidates``."""
    return await client.get(
        "/api/v1/atlas/rebind:candidates", config=args.config, role=args.role, limit=args.limit
    )
