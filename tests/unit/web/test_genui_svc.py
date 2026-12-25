"""Generative-UI gate: the model points, the server checks and fills facts.

Covers :mod:`ovid2.genui` (shape) and :mod:`ovid2.web.services.genui_svc`
(role, live names, evidence, facts, render) plus the voice-page tool set in
``llm_chat_svc.build_request``. ADR: adr-voice-genui.md.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from ovid2.genui import GenuiError, component_ids, prompt_block, validate_props
from ovid2.web.auth.roles import Role
from ovid2.web.services import genui_svc

# ---------------------------------------------------------------------------
# Shape (tier-neutral)
# ---------------------------------------------------------------------------


def test_catalogue_lists_the_five_components() -> None:
    assert set(component_ids()) == {
        "dataset_card",
        "run_form",
        "run_card",
        "check_table",
        "fix_form",
    }
    assert "fix_form(instance_id, package, table, fixer, column)" in prompt_block()


@pytest.mark.parametrize(
    ("component", "props", "code"),
    [
        ("chart", {}, "unknown_component"),
        ("dataset_card", {}, "invalid_props"),
        ("dataset_card", {"address": "a", "html": "<b>x</b>"}, "invalid_props"),
        ("dataset_card", {"address": "bad name!"}, "invalid_props"),
        ("run_form", {"workflow": "w", "pipeline_config": "p"}, "invalid_props"),
        ("run_form", {}, "invalid_props"),
        ("run_card", {"job_id": "j", "workflow_run_id": "r"}, "invalid_props"),
        ("check_table", {"instance_id": "i", "severity_min": "panic"}, "invalid_props"),
        ("dataset_card", ["address"], "invalid_props"),
    ],
)
def test_validate_props_rejects(component: str, props: Any, code: str) -> None:
    with pytest.raises(GenuiError) as exc:
        validate_props(component, props)
    assert exc.value.code == code


def test_validate_props_accepts_and_copies() -> None:
    props = {"workflow": "voice-demo", "input_address": "voice-demo-in"}
    comp, clean = validate_props("run_form", props)
    assert comp.id == "run_form" and clean == props and clean is not props


# ---------------------------------------------------------------------------
# Role + live names
# ---------------------------------------------------------------------------


def test_role_without_capability_is_refused() -> None:
    with pytest.raises(GenuiError) as exc:
        genui_svc.check("fix_form", _fix_props(), Role.VIEWER)
    assert exc.value.code == "not_allowed"


def test_unknown_reference_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(genui_svc, "_names", lambda source: {"other"})
    with pytest.raises(GenuiError) as exc:
        genui_svc.check("dataset_card", {"address": "voice-demo-in"}, Role.PIPELINE_OPERATOR)
    assert exc.value.code == "unknown_reference"


def test_unlistable_source_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(genui_svc, "_names", lambda source: None)
    with pytest.raises(GenuiError):
        genui_svc.check("dataset_card", {"address": "voice-demo-in"}, Role.PIPELINE_OPERATOR)


# ---------------------------------------------------------------------------
# fix_form evidence + YAML
# ---------------------------------------------------------------------------


def _fix_props(**over: str) -> dict[str, str]:
    props = {
        "instance_id": "20261220-101010-abcdef",
        "package": "voice_demo",
        "table": "encounter",
        "fixer": "future_date_to_null",
        "column": "ADMIT_DATE",
    }
    props.update(over)
    return props


def _repair_ctx() -> dict[str, Any]:
    return {
        "instance_id": "20261220-101010-abcdef",
        "pipeline": "voice_demo",
        "cdm": "",
        "summary": {"failures": 1, "by_severity": {"warning": 1}, "with_remediation": 1},
        "failures": [
            {
                "check_id": "health.future_date",
                "name": "FUTURE_DATE",
                "severity": "warning",
                "metrics": [
                    {
                        "source_table": "ENCOUNTER",
                        "metric": "FUTURE_DATE_ROWS",
                        "value_num": 12,
                        "threshold_num": 0,
                        "columns": {"ADMIT_DATE": 12},
                    }
                ],
                "remediation": {
                    "hint": "Null them with future_date_to_null.",
                    "fixers": ["future_date_to_null"],
                    "transforms": [],
                    "docs": "",
                },
            }
        ],
    }


@pytest.fixture()
def fix_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    from ovid2.web.services import builder_svc, health_report_svc

    state: dict[str, Any] = {
        "raw": "v: 1\nfixer_chains:\n  encounter:\n  - fix: delete_when_null\n    src1: ADMIT_DATE\n"
        "multi_table_fixes: []\n"
    }
    monkeypatch.setattr(
        health_report_svc, "repair_context", lambda iid, include_row_values: _repair_ctx()
    )
    monkeypatch.setattr(
        builder_svc, "get_fixers", lambda p: {"pipeline": p, "raw_text": state["raw"]}
    )
    monkeypatch.setattr(
        genui_svc, "_names", lambda source: {"voice_demo", "future_date_to_null", "invalid_to_null"}
    )
    yield state


def test_fix_form_builds_new_chain_and_existing_put(fix_env: dict[str, Any]) -> None:
    _comp, facts = genui_svc.check("fix_form", _fix_props(), Role.SYSTEM_ADMIN)
    assert facts["before"] == ["delete_when_null(ADMIT_DATE)"]
    assert facts["after"][-1] == "future_date_to_null(ADMIT_DATE, REFRESH_ENCOUNTER_DATE)"
    action = facts["action"]
    assert action["method"] == "PUT"
    assert action["path"] == "/api/v1/pipeline-packages/voice_demo/fixers"
    doc = yaml.safe_load(action["body"]["raw_text"])
    assert doc["fixer_chains"]["encounter"][-1] == {
        "fix": "future_date_to_null",
        "src1": "ADMIT_DATE",
        "src2": "REFRESH_ENCOUNTER_DATE",
    }
    from ovid2.web.services.builder_svc import validate_fixers

    assert validate_fixers(doc)["ok"]


def test_fix_form_already_present_has_no_action(fix_env: dict[str, Any]) -> None:
    fix_env["raw"] = (
        "v: 1\nfixer_chains:\n  encounter:\n  - fix: future_date_to_null\n    src1: ADMIT_DATE\n"
    )
    _comp, facts = genui_svc.check("fix_form", _fix_props(), Role.SYSTEM_ADMIN)
    assert facts["present"] is True and facts["action"] is None


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"fixer": "invalid_to_null"}, "not_allowed"),  # not recommended by the check
        ({"table": "diagnosis"}, "not_allowed"),  # not the table with evidence
        ({"column": "DISCHARGE_DATE"}, "not_allowed"),  # not the flagged column
    ],
)
def test_fix_form_needs_evidence(fix_env: dict[str, Any], over: dict[str, str], code: str) -> None:
    with pytest.raises(GenuiError) as exc:
        genui_svc.check("fix_form", _fix_props(**over), Role.SYSTEM_ADMIN)
    assert exc.value.code == code


def test_single_column_fixer_rule() -> None:
    assert genui_svc._single_column_fixer("future_date_to_null")
    assert not genui_svc._single_column_fixer("encounterid_orphans")  # needs a table
    assert not genui_svc._single_column_fixer("no_such_fixer")


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

_FACTS: dict[str, dict[str, Any]] = {
    "dataset_card": {
        "address": "voice-demo-in",
        "connection": "demo_disc",
        "path": "voice_demo/in",
        "tables": [{"name": "encounter", "kind": "file", "size_bytes": 10, "row_count": None}],
        "note": "",
    },
    "run_form": {
        "kind": "workflow",
        "name": "voice-demo",
        "steps": ["voice_demo_etl", "voice_demo_health"],
        "input_address": "",
        "action": {"method": "POST", "path": "/api/v1/workflows/voice-demo/run", "body": {}},
    },
    "run_card": {
        "title": "voice-demo",
        "status": "running",
        "tone": "",
        "href": "/workflows/voice-demo",
        "steps": [{"label": "etl", "status": "running", "href": "", "failures": None}],
        "health": [],
        "live": True,
        "ids": {"workflow_runs": ["r1"], "jobs": ["j1"], "health_instances": []},
        "props": {"workflow_run_id": "r1"},
    },
    "check_table": {
        "instance_id": "i1",
        "pipeline": "voice_demo",
        "failures": 1,
        "rows": [
            {
                "check": "FUTURE_DATE",
                "check_id": "health.future_date",
                "severity": "warning",
                "table": "ENCOUNTER",
                "metric": "FUTURE_DATE_ROWS",
                "value": 12,
                "threshold": 0,
                "fix": "future_date_to_null",
                "hint": "Null them.",
            }
        ],
        "href": "/runs/i1/report",
        "ids": {"workflow_runs": [], "jobs": [], "health_instances": ["i1"]},
    },
    "fix_form": {
        "package": "voice_demo",
        "table": "encounter",
        "fixer": "future_date_to_null",
        "column": "ADMIT_DATE",
        "hint": "Null them.",
        "before": [],
        "after": ["future_date_to_null(ADMIT_DATE)"],
        "added": "future_date_to_null(ADMIT_DATE)",
        "present": False,
        "action": {"method": "PUT", "path": "/api/v1/pipeline-packages/voice_demo/fixers"},
    },
}


@pytest.mark.parametrize("component", sorted(_FACTS))
def test_every_component_renders_existing_markup(component: str) -> None:
    from ovid2.genui import get_component

    comp = get_component(component)
    assert comp is not None
    html = genui_svc.render(comp, _FACTS[component])
    assert f'data-genui="{component}"' in html
    assert 'class="card card--lite pg-card"' in html
    assert "<script" not in html.lower()


def test_render_escapes_server_facts() -> None:
    from ovid2.genui import get_component

    comp = get_component("dataset_card")
    assert comp is not None
    facts = dict(_FACTS["dataset_card"], connection="<img src=x onerror=alert(1)>")
    html = genui_svc.render(comp, facts)
    assert "<img src=x" not in html


def test_render_event_turns_rejection_into_notice() -> None:
    out = genui_svc.render_event(
        {"type": "ui_component", "id": "c1", "component": "chart", "props": {}},
        Role.SYSTEM_ADMIN,
    )
    assert out["type"] == "notice" and "html" not in out


def test_render_event_adds_html_and_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        genui_svc, "_FACTS", {**genui_svc._FACTS, "run_card": lambda p: _FACTS["run_card"]}
    )
    out = genui_svc.render_event(
        {
            "type": "ui_component",
            "id": "c1",
            "component": "run_card",
            "props": {"workflow_run_id": "r1"},
        },
        Role.VIEWER,
    )
    assert out["type"] == "ui_component"
    assert out["stage"]["workflow_runs"] == ["r1"]
    assert 'data-genui-live="1"' in out["html"]


# ---------------------------------------------------------------------------
# Voice-page tool set (build_request)
# ---------------------------------------------------------------------------


@pytest.fixture()
def chat_settings(isolated_xdg: Path) -> Iterator[Any]:
    from ovid2.web import db as web_db
    from ovid2.web.services import settings_svc

    web_db.ensure_schema()
    settings_svc.invalidate_cache()
    yield settings_svc
    settings_svc.invalidate_cache()


def _save(settings_svc: Any, *, voice: bool) -> None:
    from ovid2.web.models import SettingsLlm, SettingsVoice

    current = settings_svc.get_settings()
    settings_svc.save_settings(
        current.model_copy(
            update={
                "llm": SettingsLlm(enabled=True, general="g", system1="s1", tools_enabled=True),
                "voice": SettingsVoice(enabled=voice),
            }
        ),
        actor="test",
    )


def _body(voice_mode: bool) -> Any:
    from ovid2.web.models import LlmChatRequest

    ctx = (
        {"voice_mode": True, "voice": {"workflow_runs": ["r1"]}}
        if voice_mode
        else {"theme": "matrix"}
    )
    return LlmChatRequest(messages=[{"role": "user", "content": "x"}], ui_context=ctx)


def test_voice_mode_keeps_every_tool_and_adds_render_component(chat_settings: Any) -> None:
    from ovid2.web.services import llm_chat_svc

    _save(chat_settings, voice=True)
    p = llm_chat_svc.ChatPrincipal("u", Role.SYSTEM_ADMIN, api_url="http://h:1")
    typed = set(llm_chat_svc.build_request(_body(False), p)["route"]["tools"])
    req = llm_chat_svc.build_request(_body(True), p)
    # Proposals a card's button already makes give way to the card.
    card_dups = {"run_workflow", "run_pipeline_config", "assign_transform_chain"}
    assert card_dups <= typed
    voice_only = {"render_component", "end_voice"}
    assert set(req["route"]["tools"]) == (typed - card_dups) | voice_only
    # Straight to the general model (System 1 would turn "run it" into a draft).
    assert req["route"]["system1"] is None and req["route"]["temperature"] == 0
    assert req["ui_context"]["voice_mode"] is True
    assert req["ui_context"]["voice"] == {"workflow_runs": ["r1"]}


def test_other_pages_never_get_render_component(chat_settings: Any) -> None:
    from ovid2.web.services import llm_chat_svc

    _save(chat_settings, voice=True)
    p = llm_chat_svc.ChatPrincipal("u", Role.SYSTEM_ADMIN, api_url="http://h:1")
    req = llm_chat_svc.build_request(_body(False), p)
    assert "render_component" not in req["route"]["tools"]
    # Ending a voice conversation means nothing in typed chat.
    assert "end_voice" not in req["route"]["tools"]
    assert req["route"]["system1"] == "s1" and req["route"]["temperature"] is None


def test_voice_mode_refused_when_voice_off(chat_settings: Any) -> None:
    from ovid2.web.services import llm_chat_svc

    _save(chat_settings, voice=False)
    p = llm_chat_svc.ChatPrincipal("u", Role.SYSTEM_ADMIN, api_url="http://h:1")
    with pytest.raises(llm_chat_svc.ChatDisabledError):
        llm_chat_svc.build_request(_body(True), p)


def test_repair_context_keeps_only_column_counts() -> None:
    from ovid2.packs.repair import build_repair_context

    report = {
        "instance_id": "i1",
        "checks": [
            {
                "id": "health.future_date",
                "status": "exception",
                "metrics": [
                    {
                        "source_table": "ENCOUNTER",
                        "metric": "FUTURE_DATE_ROWS",
                        "value_num": 12,
                        "exception_flag": True,
                        "value_str": "secret-value",
                        "details": {
                            "date_columns": ["ADMIT_DATE"],
                            "future_by_column": {"ADMIT_DATE": 12, "bad key; drop": 3, "X": "y"},
                            "sample": ["PATID-1"],
                        },
                    }
                ],
            }
        ],
    }
    ctx = build_repair_context(report, {}, include_row_values=False)
    metric = ctx["failures"][0]["metrics"][0]
    assert metric["columns"] == {"ADMIT_DATE": 12}
    assert "details" not in metric and "value_str" not in metric


def test_succeeded_run_with_failed_checks_reads_as_a_problem() -> None:
    assert genui_svc._health_outcome("succeeded", [{"instance_id": "i", "failures": 1}]) == (
        "1 failed check",
        "err",
    )
    assert genui_svc._health_outcome("succeeded", [{"instance_id": "i", "failures": 0}]) == (
        "succeeded",
        "ok",
    )
    assert genui_svc._health_outcome("running", [{"instance_id": "i", "failures": 2}])[1] == ""


@pytest.mark.parametrize("component", ["run_card", "check_table"])
def test_json_attributes_parse_in_a_browser(component: str) -> None:
    """``tojson`` is only attribute-safe in single quotes; the page JSON-parses these."""
    import html as html_lib
    import json
    from html.parser import HTMLParser

    from ovid2.genui import get_component

    comp = get_component(component)
    assert comp is not None
    out = genui_svc.render(comp, _FACTS[component])
    attrs: dict[str, str] = {}

    class _P(HTMLParser):
        def handle_starttag(self, tag: str, a: list[tuple[str, str | None]]) -> None:
            for k, v in a:
                if k.startswith("data-genui-") and v is not None:
                    attrs[k] = v

    _P().feed(out)
    assert "data-genui-stage" in attrs
    stage = json.loads(html_lib.unescape(attrs["data-genui-stage"]))
    assert set(stage) == {"workflow_runs", "jobs", "health_instances"}
    if component == "run_card":
        assert json.loads(attrs["data-genui-props"]) == {"workflow_run_id": "r1"}
