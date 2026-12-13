"""Assistant operation router — web tier: drafts, plans, pages, chat relay.

ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ovid2.web import db as web_db
from ovid2.web.app import create_app
from ovid2.web.auth.roles import Role
from ovid2.web.models import ConnectionWrite, LlmChatRequest, SettingsLlm
from ovid2.web.services import (
    assistant_drafts_svc as drafts,
)
from ovid2.web.services import (
    assistant_plans_svc as plans,
)
from ovid2.web.services import (
    connections_svc,
    llm_chat_svc,
    llm_exec,
    settings_svc,
)

pytestmark = pytest.mark.unit

ME = "anonymous"  # auth disabled in the unit app → the bypass principal


@pytest.fixture()
def client(isolated_xdg: Path) -> Iterator[TestClient]:
    web_db.ensure_schema()
    settings_svc.invalidate_cache()
    c = TestClient(create_app())
    try:
        yield c
    finally:
        c.close()
        settings_svc.invalidate_cache()


def _disc(name: str, root: Path) -> None:
    connections_svc.write_connection(
        name,
        ConnectionWrite(type="disc", args={"host_path": str(root)}),
        actor="test",
        create_only=True,
    )


# ---------------------------------------------------------------------------
# Drafts
# ---------------------------------------------------------------------------


def test_draft_strips_secrets_and_checks_live_choices(isolated_xdg: Path) -> None:
    web_db.ensure_schema()
    out = drafts.open_draft(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        operation="create_connection",
        slots={
            "type": "disc",
            "name": "lake",
            "args": {"host_path": "/data/in", "not_a_field": "x"},
            "secrets": {"api_key": "sk-x"},
        },
    )
    assert out["url"] == f"/connections/new?type=disc&assistant_draft={out['draft_id']}"
    stored = drafts.get_draft(ME, out["draft_id"])
    assert stored.values == {"type": "disc", "name": "lake", "args": {"host_path": "/data/in"}}
    assert "sk-x" not in json.dumps(stored.values)

    # A name that is not one of the live options is never guessed.
    out = drafts.open_draft(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        operation="create_address",
        slots={"connection": "no_such_conn", "name": "x"},
    )
    assert out["url"] is None and "connection" in out["missing"]


def test_draft_refused_for_insufficient_role(isolated_xdg: Path) -> None:
    web_db.ensure_schema()
    with pytest.raises(drafts.DraftRefusedError) as exc:
        drafts.open_draft(
            user_id=ME, role=Role.VIEWER, operation="create_engine", slots={"type": "duckdb"}
        )
    assert exc.value.code == "insufficient_role"
    with pytest.raises(drafts.DraftRefusedError) as exc:
        drafts.open_draft(user_id=ME, role=Role.SYSTEM_ADMIN, operation="diagnose_run", slots={})
    assert exc.value.code == "unsupported_operation"


def test_draft_is_owner_scoped(isolated_xdg: Path) -> None:
    web_db.ensure_schema()
    out = drafts.open_draft(
        user_id="alice", role=Role.SYSTEM_ADMIN, operation="create_engine", slots={}
    )
    with pytest.raises(drafts.DraftError):
        drafts.get_draft("bob", out["draft_id"])


def test_draft_page_renders_banner_and_completes_on_submit(
    client: TestClient, isolated_xdg: Path
) -> None:
    out = drafts.open_draft(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        operation="create_connection",
        slots={"type": "disc", "name": "lake", "args": {"host_path": str(isolated_xdg)}},
        missing=["name"],
    )
    page = client.get(out["url"])
    assert page.status_code == 200
    assert 'id="assistant-draft-banner"' in page.text
    assert 'id="assistant-draft-data"' in page.text and '"arg_host_path"' in page.text
    assert "/static/assistant_draft.js" in page.text
    # Another id renders the plain page.
    assert "assistant-draft-banner" not in client.get("/connections/new?type=disc").text

    resp = client.post(
        "/connections",
        data={
            "name": "lake",
            "type": "disc",
            "arg_host_path": str(isolated_xdg),
            "assistant_draft": out["draft_id"],
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    done = drafts.get_draft(ME, out["draft_id"])
    assert done.status == "submitted" and done.outputs == {"name": "lake"}


def test_error_redirect_keeps_the_draft(client: TestClient, isolated_xdg: Path) -> None:
    out = drafts.open_draft(
        user_id=ME, role=Role.SYSTEM_ADMIN, operation="create_engine", slots={"type": "duckdb"}
    )
    resp = client.post(
        "/engines",
        data={"name": "bad name!", "type": "duckdb", "assistant_draft": out["draft_id"]},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert f"assistant_draft={out['draft_id']}" in resp.headers["location"]


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


def test_plan_advances_after_verification(isolated_xdg: Path) -> None:
    web_db.ensure_schema()
    state = plans.create_plan(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        title="",
        steps=[
            {"operation": "create_connection", "slots": {"type": "disc", "name": "lake"}},
            {
                "operation": "create_address",
                "slots": {"connection": "{steps.1.outputs.name}", "name": "lake_in"},
            },
        ],
    )
    assert state["current"] == 1 and state["open"]["operation"] == "create_connection"
    pid = state["plan_id"]

    # Not confirmed yet → nothing moves.
    assert plans.advance(ME, Role.SYSTEM_ADMIN, pid)["open"] is None

    # The user submits step 1, but the connection does not exist yet.
    drafts.complete(ME, state["open"]["draft_id"], {"name": "lake"})
    waiting = plans.advance(ME, Role.SYSTEM_ADMIN, pid)
    assert waiting["open"] is None and waiting["steps"][0]["status"] == "submitted"

    # It exists → verified; step 2 opens with the reference resolved.
    _disc("lake", isolated_xdg)
    moved = plans.advance(ME, Role.SYSTEM_ADMIN, pid)
    assert moved["steps"][0]["status"] == "done" and moved["current"] == 2
    assert "connection=lake" in moved["open"]["url"]

    skipped = plans.skip(ME, Role.SYSTEM_ADMIN, pid)
    assert skipped["status"] == "done"


def test_plan_refused_whole_when_one_step_is_not_allowed(isolated_xdg: Path) -> None:
    web_db.ensure_schema()
    with pytest.raises(drafts.DraftRefusedError) as exc:
        plans.create_plan(
            user_id=ME,
            role=Role.PIPELINE_OPERATOR,
            title="",
            steps=[{"operation": "run_job", "slots": {}}, {"operation": "change_settings"}],
        )
    assert exc.value.code == "insufficient_role" and "step 2" in exc.value.message
    assert plans.list_active(ME) == []


def test_plan_api_and_strip(client: TestClient, isolated_xdg: Path) -> None:
    state = plans.create_plan(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        title="Engine then settings",
        steps=[{"operation": "create_engine"}, {"operation": "change_settings"}],
    )
    pid = state["plan_id"]
    got = client.get(f"/api/v1/assistant/plans/{pid}")
    assert got.status_code == 200 and got.json()["total"] == 2
    assert 'id="assistant-plan"' in client.get("/settings").text
    assert client.get("/api/v1/assistant/plans/nope").status_code == 404
    cancelled = client.post(
        f"/api/v1/assistant/plans/{pid}:cancel", json={}, headers={"Accept": "application/json"}
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert 'id="assistant-plan"' not in client.get("/settings").text


def test_api_draft_complete_records_outputs(client: TestClient, isolated_xdg: Path) -> None:
    out = drafts.open_draft(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        operation="create_report",
        slots={"title": "Weekly"},
    )
    assert out["draft"] is None and "source_id" in out["missing"]
    resp = client.post(
        f"/api/v1/assistant/drafts/{out['draft_id']}:complete", json={"report_id": "r1"}
    )
    assert resp.status_code == 200 and resp.json()["status"] == "submitted"
    assert drafts.get_draft(ME, out["draft_id"]).outputs == {"report_id": "r1"}


# ---------------------------------------------------------------------------
# Chat relay: draft_form / plan events are persisted and re-validated
# ---------------------------------------------------------------------------


def _frames(raw: list[bytes]) -> list[dict[str, Any]]:
    out = []
    for chunk in raw:
        text = chunk.decode()
        for line in text.splitlines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
    return out


def test_chat_stream_persists_draft_and_writes_the_sentence(
    isolated_xdg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_db.ensure_schema()
    settings_svc.invalidate_cache()
    current = settings_svc.get_settings()
    settings_svc.save_settings(
        current.model_copy(update={"llm": SettingsLlm(enabled=True, general="g", system1="g")}),
        actor="test",
    )

    def fake_stream(request: dict[str, Any], **_kw: Any) -> Iterator[dict[str, Any]]:
        yield {"type": "meta", "route": "system1", "connection": "g", "model": "m"}
        yield {
            "type": "draft_form",
            "id": "draft_1",
            "operation": "create_engine",
            "slots": {"type": "duckdb", "name": "fast", "secrets": {"k": "v"}},
            "missing": [],
        }
        yield {"type": "draft_form", "id": "draft_2", "operation": "change_settings", "slots": {}}
        yield {"type": "done", "route": "system1", "ok": True, "elapsed_ms": 1}

    monkeypatch.setattr(llm_exec, "chat_stream", fake_stream)
    principal = llm_chat_svc.ChatPrincipal(user_id=ME, role=Role.PIPELINE_OPERATOR)
    body = LlmChatRequest(messages=[{"role": "user", "content": "add a duckdb engine"}])
    events = _frames(list(llm_chat_svc.sse_stream(body, actor="t", principal=principal)))
    # Operator may not manage config → refused by the web tier, not opened.
    refusals = [e for e in events if e.get("type") == "refusal"]
    assert refusals and refusals[0]["code"] == "insufficient_role"

    principal = llm_chat_svc.ChatPrincipal(user_id=ME, role=Role.SYSTEM_ADMIN)
    events = _frames(list(llm_chat_svc.sse_stream(body, actor="t", principal=principal)))
    opened = [e for e in events if e.get("type") == "draft_form"]
    assert opened[0]["url"].startswith("/engines/new?type=duckdb&assistant_draft=")
    assert any(e.get("type") == "delta" and "draft mode" in str(e.get("text")) for e in events)
    stored = drafts.get_draft(ME, opened[0]["draft_id"])
    assert stored.values == {"type": "duckdb", "name": "fast"}
    settings_svc.invalidate_cache()


def test_plan_keeps_location_until_the_connection_exists(isolated_xdg: Path) -> None:
    web_db.ensure_schema()
    state = plans.create_plan(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        title="",
        steps=[
            {"operation": "create_connection", "slots": {"type": "disc", "name": "raw"}},
            {
                "operation": "create_address",
                "slots": {"connection": "raw", "name": "raw_in", "location": {"path": "b1"}},
            },
        ],
    )
    drafts.complete(ME, state["open"]["draft_id"], {"name": "raw"})
    _disc("raw", isolated_xdg)
    moved = plans.advance(ME, Role.SYSTEM_ADMIN, state["plan_id"])
    stored = drafts.get_draft(ME, moved["open"]["draft_id"])
    assert stored.values["connection"] == "raw"
    assert stored.values["location"] == {"path": "b1"}


def test_plan_pauses_when_the_job_fails(
    isolated_xdg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from ovid2.web.services import jobs_svc

    web_db.ensure_schema()
    state = plans.create_plan(
        user_id=ME,
        role=Role.SYSTEM_ADMIN,
        title="",
        steps=[{"operation": "run_job", "slots": {}}, {"operation": "create_engine"}],
    )
    drafts.complete(ME, state["open"]["draft_id"], {"job_id": "j1"})
    monkeypatch.setattr(
        jobs_svc,
        "get_job",
        lambda job_id: SimpleNamespace(status=jobs_svc.STATUS_FAILED, error="boom"),
    )
    paused = plans.advance(ME, Role.SYSTEM_ADMIN, state["plan_id"])
    assert paused["status"] == "paused" and "boom" in paused["steps"][0]["error"]
    retried = plans.retry(ME, Role.SYSTEM_ADMIN, state["plan_id"])
    assert retried["status"] == "active" and retried["open"]["operation"] == "run_job"
