"""HTML pages for LLM connections + assistant routing (L1).

Left-menu entry **Configure → LLMs**:

- ``GET  /llms``                — list + routing card (general / System 1)
- ``GET  /llms/new?provider=``  — new-connection form (fields from the spec)
- ``POST /llms``                — create
- ``GET  /llms/{name}``         — detail (masked key) + test
- ``GET  /llms/{name}/edit``    — edit form
- ``POST /llms/{name}``         — update
- ``POST /llms/{name}/test``    — brokered probe, re-render detail
- ``POST /llms/{name}/delete``  — delete (refused while routed to)
- ``POST /llms/routing``        — save ``settings.llm``

Every route requires ``manage_config``; every POST checks CSRF.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ovid2.config import llms as _llms
from ovid2.web.auth.csrf import require_csrf
from ovid2.web.auth.deps import require_capability
from ovid2.web.auth.roles import Capability
from ovid2.web.models import LlmWrite, SettingsLlm
from ovid2.web.routes._say import go_to, not_here
from ovid2.web.services import assistant_drafts_svc, llms_svc, rename_svc, settings_svc
from ovid2.web.templating import templates

router = APIRouter(
    include_in_schema=False,
    dependencies=[Depends(require_capability(Capability.MANAGE_CONFIG))],
)


def _split_form(form: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    args: dict[str, str] = {}
    secrets: dict[str, str] = {}
    for key, value in form.items():
        if key.startswith("arg_") and value.strip() != "":
            args[key[4:]] = value.strip() if "\n" not in value else value
        elif key.startswith("sec_") and value.strip() != "":
            secrets[key[4:]] = value.strip()
    return args, secrets


@router.get("/llms", response_class=HTMLResponse)
def llms_page(request: Request, error: str | None = None, flash: str | None = None) -> HTMLResponse:
    """List LLM connections and the routing card."""
    llms = llms_svc.list_llms()
    return templates.TemplateResponse(
        request,
        "llms.html",
        {
            "llms": llms,
            # A slot lists every connection whose *provider* can fill it, so
            # one OpenAI-compatible connection (e.g. Nemotron) may serve as
            # both System 1 (operation router) and the general LLM.
            "general_choices": [x for x in llms if "general" in _llms.provider_roles(x.provider)],
            "system1_choices": [x for x in llms if "system1" in _llms.provider_roles(x.provider)],
            "routing": settings_svc.get_settings().llm,
            "error": error,
            "flash": flash,
        },
    )


@router.post("/llms/routing", response_class=HTMLResponse)
async def llms_routing_post(
    request: Request, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Persist ``settings.llm`` from the routing card."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    current = settings_svc.get_settings()
    known = {x.name for x in llms_svc.list_llms()}
    try:
        general = form.get("general", "").strip() or None
        system1 = form.get("system1", "").strip() or None
        for label, value in (("general", general), ("system1", system1)):
            if value and value not in known:
                raise ValueError(f"{label} references unknown LLM connection '{value}'.")
        providers = {x.name: x.provider for x in llms_svc.list_llms()}
        for label, value in (("general", general), ("system1", system1)):
            if value and label not in _llms.provider_roles(providers.get(value, "")):
                raise ValueError(f"Connection '{value}' cannot fill the {label} role.")
        llm = SettingsLlm(
            enabled=bool(form.get("enabled")),
            general=general,
            system1=system1,
            confidence_threshold=float(form.get("confidence_threshold") or 0.7),
            fallback_to_general=bool(form.get("fallback_to_general")),
            max_concurrent_chats=int(form.get("max_concurrent_chats") or 4),
            chat_timeout_seconds=int(form.get("chat_timeout_seconds") or 180),
            tools_enabled=bool(form.get("tools_enabled")),
            max_tool_iterations=int(
                form.get("max_tool_iterations") or current.llm.max_tool_iterations
            ),
            tool_result_max_chars=int(
                form.get("tool_result_max_chars") or current.llm.tool_result_max_chars
            ),
        )
        if llm.enabled and not (llm.general or llm.system1):
            raise ValueError("Pick at least a general LLM before enabling the assistant.")
        settings_svc.save_settings(current.model_copy(update={"llm": llm}), actor="web")
    except (ValueError, settings_svc.SettingsError) as exc:
        return go_to("/llms", error=exc)
    return go_to("/llms", flash="Saved.")


@router.get("/llms/new", response_class=HTMLResponse)
def llm_new_page(
    request: Request, provider: str = "openai_compatible", role: str = "", error: str | None = None
) -> HTMLResponse:
    """Render the new-connection form."""
    providers = _llms.list_providers()
    if provider not in providers:
        provider = "openai_compatible"
    spec = _llms.llm_field_spec(provider)
    if role not in spec["roles"]:
        role = spec["roles"][0]
    defaults = {
        f["name"]: f["default"] for f in spec["args"] if f.get("required") and f.get("default")
    }
    return templates.TemplateResponse(
        request,
        "llm_edit.html",
        {
            "mode": "new",
            "name": "",
            "provider": provider,
            "role": role,
            "providers": providers,
            "spec": spec,
            "args": defaults,
            "secrets": {},
            "error": error,
        },
    )


@router.post("/llms", response_class=HTMLResponse)
async def llm_create_post(
    request: Request, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Create an LLM connection from the form."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    name = form.get("name", "").strip()
    provider = form.get("provider", "openai_compatible")
    role = form.get("role", "general")
    args, secrets = _split_form(form)
    try:
        llms_svc.write_llm(
            name,
            LlmWrite(provider=provider, role=role, args=args, secrets=secrets, secret_ref=None),
            actor="web",
            create_only=True,
        )
    except (llms_svc.LlmError, ValueError) as exc:
        url = f"/llms/new?provider={quote(provider)}&role={quote(role)}"
        draft_id = form.get(assistant_drafts_svc.FORM_FIELD, "")
        if draft_id.isalnum() and len(draft_id) <= 64:
            url += f"&{assistant_drafts_svc.FORM_FIELD}={draft_id}"
        return go_to(url, error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/llms/{quote(name)}", flash="Saved.")


@router.get("/llms/{name}/edit", response_class=HTMLResponse)
def llm_edit_page(request: Request, name: str, error: str | None = None) -> HTMLResponse:
    """Render the edit form."""
    detail = llms_svc.get_llm(name)
    if detail is None:
        raise not_here("LLM", name)
    return templates.TemplateResponse(
        request,
        "llm_edit.html",
        {
            "mode": "edit",
            "name": name,
            "provider": detail.provider,
            "role": detail.role,
            "providers": _llms.list_providers(),
            "spec": _llms.llm_field_spec(detail.provider),
            "args": detail.args,
            "secrets": detail.secrets,
            "error": error,
        },
    )


@router.post("/llms/{name}/test", response_class=HTMLResponse)
def llm_test_post(request: Request, name: str, _csrf: None = Depends(require_csrf)) -> HTMLResponse:
    """Probe and re-render the detail page."""
    detail = llms_svc.get_llm(name)
    if detail is None:
        raise not_here("LLM", name)
    report = llms_svc.test_llm(name)
    return templates.TemplateResponse(
        request,
        "llm_detail.html",
        {
            "llm": detail,
            "fields": _llms.llm_field_spec(detail.provider)["args"],
            "test_result": report,
            "routing": settings_svc.get_settings().llm,
        },
    )


@router.post("/llms/{name}/delete", response_class=HTMLResponse)
def llm_delete_post(
    request: Request, name: str, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Delete an LLM connection."""
    try:
        llms_svc.delete_llm(name, actor="web")
    except llms_svc.LlmError as exc:
        return go_to(f"/llms/{quote(name)}", error=exc)
    return go_to("/llms", flash=f"Deleted {name}.")


@router.get("/llms/{name}", response_class=HTMLResponse)
def llm_detail_page(
    request: Request, name: str, error: str | None = None, flash: str | None = None
) -> HTMLResponse:
    """Render one LLM connection (masked key)."""
    detail = llms_svc.get_llm(name)
    if detail is None:
        raise not_here("LLM", name)
    return templates.TemplateResponse(
        request,
        "llm_detail.html",
        {
            "llm": detail,
            "fields": _llms.llm_field_spec(detail.provider)["args"],
            "test_result": None,
            "error": error,
            "flash": flash,
            "routing": settings_svc.get_settings().llm,
        },
    )


@router.post("/llms/{name}", response_class=HTMLResponse)
async def llm_update_post(
    request: Request, name: str, _csrf: None = Depends(require_csrf)
) -> RedirectResponse:
    """Update an LLM connection from the edit form."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    new_name = form.get("name", "").strip()
    if new_name and new_name != name:
        # Rename first (references in the routing follow), then save the rest.
        try:
            rename_svc.rename("llm", name, new_name, actor="web")
        except rename_svc.RenameError as exc:
            return go_to(f"/llms/{quote(name)}/edit", error=exc)
        name = new_name
    provider = form.get("provider", "openai_compatible")
    role = form.get("role", "general")
    args, secrets = _split_form(form)
    try:
        llms_svc.write_llm(
            name,
            LlmWrite(provider=provider, role=role, args=args, secrets=secrets, secret_ref=None),
            actor="web",
        )
    except (llms_svc.LlmError, ValueError) as exc:
        return go_to(f"/llms/{quote(name)}/edit", error=exc)
    assistant_drafts_svc.complete_from_form(request, form, {"name": name})
    return go_to(f"/llms/{quote(name)}", flash="Saved.")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by the ovid2 web app.")
