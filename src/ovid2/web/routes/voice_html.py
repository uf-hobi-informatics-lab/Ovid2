"""Voice mode in Agent Ovid: speech in, speech out, cards (adr-voice-genui.md).

There is no voice page: the Agent Ovid panel (``static/llm_voice.js``) turns
voice mode on and off. Speech goes to the local voice service through
:mod:`ovid2.web.services.voice_svc`; the chat itself is the ordinary
``POST /api/v1/llm/chat/stream`` with ``ui_context.voice_mode = true``; every
component the model picks is checked and rendered by
:mod:`ovid2.web.services.genui_svc`. Run / Apply buttons call existing
``/api/v1`` routes, on the human's click only.

Routes:

- ``GET  /voice/status``     ``{ok, message, voices, voice, limits}`` (is the
  service up, which voices may be picked).
- ``POST /voice/transcribe`` multipart ``audio`` (+ ``partial=1`` for the live
  words while the user talks) → ``{text, duration_s}``.
- ``POST /voice/speak``      JSON ``{text, voice?}`` → ``audio/wav``.
- ``POST /voice/component``  JSON ``{component, props}`` → ``{html, stage}``
  (the panel's own renders: a card after Run, a live card's poll, a card in
  a reopened session).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ovid2.web.auth.csrf import require_csrf
from ovid2.web.auth.deps import AuthContext, require_capability
from ovid2.web.auth.roles import Capability
from ovid2.web.services import genui_svc, settings_svc, voice_svc

router = APIRouter(tags=["voice"], include_in_schema=False)

_USE_LLM = require_capability(Capability.USE_LLM)


class SpeakRequest(BaseModel):
    """Body of ``POST /voice/speak``."""

    text: str = Field(..., min_length=1, max_length=voice_svc.MAX_SPEAK_CHARS)
    voice: str | None = Field(None, max_length=40, pattern=r"^[a-z0-9_]{1,40}$")
    speed: float | None = Field(None, ge=0.5, le=2.0)


class ComponentRequest(BaseModel):
    """Body of ``POST /voice/component`` (the panel's own render)."""

    component: str = Field(..., min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")
    props: dict[str, Any] = Field(default_factory=dict)


def _actor(ctx: AuthContext) -> str:
    if ctx.anonymous_bypass:
        return "web"
    return ctx.email or ctx.user_id


def _voice_on() -> None:
    if not settings_svc.get_settings().voice.enabled:
        raise HTTPException(status_code=404, detail="Voice mode is off.")


def _error(exc: voice_svc.VoiceError) -> JSONResponse:
    return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)


@router.get("/voice/status")
def voice_status(ctx: AuthContext = Depends(_USE_LLM)) -> JSONResponse:
    """Tell the panel whether voice mode can run, and which voices it may offer."""
    _voice_on()
    current = settings_svc.get_settings()
    problems: list[str] = []
    if not current.llm.enabled or not current.llm.general:
        problems.append("The assistant is off or has no general model (LLMs → Routing).")
    elif not current.llm.tools_enabled:
        problems.append("Assistant tools are off (LLMs → Routing), so no cards can be shown.")
    service = voice_svc.status()
    return JSONResponse(
        {
            "ok": bool(service["ok"]),
            "message": service["message"],
            "problems": problems,
            "voice": current.voice.voice,
            "voices": [{"id": v, "label": label} for v, label in voice_svc.OVID_VOICES],
            "speed": current.voice.speed,
            "speeds": list(voice_svc.OVID_SPEEDS),
            "max_audio_seconds": current.voice.max_audio_seconds,
            "max_speak_chars": voice_svc.MAX_SPEAK_CHARS,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/voice/transcribe", dependencies=[Depends(require_csrf)])
async def voice_transcribe(
    audio: UploadFile = File(...),
    partial: str = Form(""),
    ctx: AuthContext = Depends(_USE_LLM),
) -> JSONResponse:
    """Turn one recorded question into text (audio is never stored)."""
    _voice_on()
    cap = voice_svc.audio_byte_cap(settings_svc.get_settings().voice.max_audio_seconds)
    data = await audio.read(cap + 1)
    try:
        out = voice_svc.transcribe(
            data, audio.content_type or "", actor=_actor(ctx), partial=partial == "1"
        )
    except voice_svc.VoiceError as exc:
        return _error(exc)
    return JSONResponse(out)


@router.post("/voice/speak", dependencies=[Depends(require_csrf)])
def voice_speak(body: SpeakRequest, ctx: AuthContext = Depends(_USE_LLM)) -> Response:
    """Read one sentence of the answer aloud (WAV, never stored)."""
    _voice_on()
    try:
        wav = voice_svc.speak(body.text, actor=_actor(ctx), voice_id=body.voice, speed=body.speed)
    except voice_svc.VoiceError as exc:
        return _error(exc)
    return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/voice/component", dependencies=[Depends(require_csrf)])
def voice_component(body: ComponentRequest, ctx: AuthContext = Depends(_USE_LLM)) -> JSONResponse:
    """Re-check and re-render one component for the panel (same gate as the model's)."""
    _voice_on()
    out = genui_svc.render_event(
        {"type": "ui_component", "id": "page", "component": body.component, "props": body.props},
        ctx.role,
    )
    if out.get("type") != "ui_component":
        return JSONResponse({"error": "rejected", "message": out.get("message")}, status_code=422)
    return JSONResponse({"html": out["html"], "stage": out["stage"], "props": out["props"]})


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by ovid2.web.app.")
