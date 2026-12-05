"""``atlas_live`` — what is running in the workspace right now."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from ovid2.mcp.client import WebApiClient


class AtlasLiveArgs(BaseModel):
    """No arguments."""


TOOL_NAME = "atlas_live"
TOOL_DESCRIPTION = (
    "What is running in the workspace now: every queued / running / just-finished job "
    "with its run config, pause state, per-table status and timings and the stage each "
    "running table is in. Use pause_job / cancel_job / cancel_workflow_run to stop one. "
    "Read-only."
)
ARGS_MODEL = AtlasLiveArgs


async def run(client: WebApiClient, args: AtlasLiveArgs) -> Any:
    """Call ``GET /api/v1/atlas/live``."""
    return await client.get("/api/v1/atlas/live")
