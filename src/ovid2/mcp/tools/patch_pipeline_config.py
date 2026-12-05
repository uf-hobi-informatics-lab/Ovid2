"""``patch_pipeline_config`` — change only some fields of a saved pipeline config."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, Field

from ovid2.mcp.client import WebApiClient


class PatchTrigger(BaseModel):
    """Trigger cadence (same shape as the pipeline's ``trigger``)."""

    type: str = Field(..., description="manual | cron | interval | watch")
    cron: str | None = None
    interval_minutes: int | None = Field(None, ge=1)
    watch_min_wait_minutes: int | None = Field(None, ge=0)


class PatchPipelineConfigArgs(BaseModel):
    """Arguments for :data:`TOOL_NAME` — only the fields given change."""

    name: str = Field(..., description="Saved pipeline config name.")
    input_address: str | None = None
    output_address: str | None = None
    engine: str | None = None
    pipeline: str | None = Field(None, description="Pipeline package.")
    tables: list[str] | None = None
    description: str | None = Field(None, max_length=500)
    enabled: bool | None = None
    trigger: PatchTrigger | None = None


TOOL_NAME = "patch_pipeline_config"
TOOL_DESCRIPTION = (
    "Partially update a saved pipeline config: re-bind input_address / output_address / "
    "engine / pipeline, or change tables, description, enabled or trigger; other fields "
    "stay. The server re-checks a changed binding and refuses an incompatible one (400). "
    "Pick targets with atlas_rebind_candidates first."
)
ARGS_MODEL = PatchPipelineConfigArgs


async def run(client: WebApiClient, args: PatchPipelineConfigArgs) -> Any:
    """Call ``PATCH /api/v1/pipelines/{name}``."""
    body = args.model_dump(exclude={"name"}, exclude_none=True)
    return await client.patch("/api/v1/pipelines/" + quote(args.name, safe=""), json_body=body)
