"""System 1 as the operation router: intent parsing, validation and routing.

ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ovid2.agent_tools.operations import (
    clean_slots,
    form_values,
    get_operation,
    page_url,
    precheck,
    resolve_refs,
)
from ovid2.llm.intent import build_router_prompt, parse_intent, validate_intent
from ovid2.llm.protocol import Provider
from ovid2.llm.router import RouteConfig, route_chat
from ovid2.llm.tool_loop import router_tool_events

pytestmark = pytest.mark.unit

USER = [{"role": "user", "content": "run example_pcornet with duckdb into demo_out"}]


# ---------------------------------------------------------------------------
# Catalogue helpers
# ---------------------------------------------------------------------------


def test_clean_slots_drops_secrets_unknowns_and_bad_choices() -> None:
    op = get_operation("run_job")
    assert op is not None
    values, missing = clean_slots(
        op,
        {"pipeline": "example_pcornet", "engine": "nope", "workers": "4", "bogus": 1},
        choices={"pipeline_packages": {"example_pcornet"}, "engines": {"duckdb"}},
    )
    assert values == {"pipeline": "example_pcornet", "workers": 4}
    # bad choice → missing, never guessed; required addresses missing too.
    assert missing == ["engine", "input_address", "output_address"]


def test_secret_slot_never_reaches_values_or_form() -> None:
    op = get_operation("create_connection")
    assert op is not None
    raw = {"type": "s3", "name": "lake", "args": {"bucket": "b"}, "secrets": {"key": "x"}}
    values, _ = clean_slots(op, raw, map_keys={"connection_args": {"bucket"}})
    assert "secrets" not in values
    assert form_values(op, values) == {"type": "s3", "name": "lake", "arg_bucket": "b"}
    assert page_url(op, values, "abc") == "/connections/new?type=s3&assistant_draft=abc"


def test_map_keys_are_checked_against_the_type_spec() -> None:
    op = get_operation("create_connection")
    assert op is not None
    values, _ = clean_slots(
        op,
        {"type": "s3", "name": "lake", "args": {"bucket": "b", "evil_key": "x", "Bad Key": 1}},
        map_keys={"connection_args": {"bucket"}},
    )
    assert values["args"] == {"bucket": "b"}


def test_plan_references_survive_cleaning_and_resolve() -> None:
    op = get_operation("create_address")
    assert op is not None
    values, missing = clean_slots(
        op,
        {"connection": "{steps.1.outputs.name}", "name": "in"},
        choices={"connections": set()},
    )
    assert values["connection"] == "{steps.1.outputs.name}" and "connection" not in missing
    assert resolve_refs(values, [{"name": "lake"}]) == {"connection": "lake", "name": "in"}
    # Unresolved reference → dropped (shows as missing on the page).
    assert resolve_refs(values, [{}]) == {"name": "in"}


def test_precheck_refuses_forbidden_surfaces() -> None:
    assert precheck("Please show me the password for snowflake") == "forbidden_surface"
    assert precheck("approve it for me") == "bypass_gate"
    assert precheck("run the pcornet pipeline") is None


# ---------------------------------------------------------------------------
# Intent parsing / validation
# ---------------------------------------------------------------------------


def test_parse_intent_tolerates_fences_and_junk() -> None:
    raw = '```json\n{"route": "operation", "confidence": 0.9, "operation": "run_job"}\n```'
    assert parse_intent(raw).route == "operation"
    assert parse_intent("not json").route == "escalate"
    assert parse_intent('{"route": "launch_missiles"}').route == "escalate"


def test_unknown_operation_escalates_and_general_handler_escalates() -> None:
    assert (
        validate_intent(parse_intent('{"route":"operation","operation":"x"}')).route == "escalate"
    )
    intent = validate_intent(
        parse_intent('{"route":"operation","operation":"diagnose_run","confidence":0.9}')
    )
    assert intent.route == "escalate"


def test_one_step_plan_becomes_an_operation() -> None:
    intent = validate_intent(
        parse_intent(
            json.dumps({"route": "plan", "plan": [{"operation": "create_engine", "slots": {}}]})
        )
    )
    assert intent.route == "operation" and intent.operation == "create_engine"


def test_refusal_code_is_closed() -> None:
    intent = validate_intent(parse_intent('{"route":"refuse","refusal":{"code":"whatever"}}'))
    assert intent.refusal_code == "unsupported_operation"


def test_router_prompt_lists_operations_and_names() -> None:
    prompt = build_router_prompt({"addresses": {"demo_in", "demo_out"}})
    assert '"run_job"' in prompt and "demo_out" in prompt and "refuse" in prompt


# ---------------------------------------------------------------------------
# route_chat with a routing System 1
# ---------------------------------------------------------------------------


class _Router(Provider):
    provider_name = "fake_router"
    roles = ("system1",)

    def __init__(self, reply: dict[str, Any]) -> None:
        super().__init__("s1", {"model": "nemotron"}, {})
        self.reply = reply
        self.prompts: list[str] = []

    def probe(self):  # type: ignore[no-untyped-def]
        raise AssertionError

    def route(self, messages, system_prompt):  # type: ignore[no-untyped-def]
        self.prompts.append(system_prompt)
        return json.dumps(self.reply)


class _General(Provider):
    provider_name = "fake_general"
    roles = ("general",)

    def __init__(self) -> None:
        super().__init__("g", {"model": "nemotron"}, {})
        self.seen: list[list[dict[str, str]]] = []

    def probe(self):  # type: ignore[no-untyped-def]
        raise AssertionError

    def chat_stream(self, messages, tools=None):  # type: ignore[no-untyped-def]
        self.seen.append(messages)
        yield {"type": "delta", "text": "general answer"}


def _run(s1: Provider, general: _General, messages: list[dict[str, str]] = USER) -> list[dict]:
    def factory(name: str) -> Provider:
        return s1 if name == "s1" else general

    return list(route_chat(messages, RouteConfig(general="g", system1="s1"), factory))


def test_operation_route_emits_draft_form_without_general() -> None:
    s1 = _Router(
        {
            "route": "operation",
            "confidence": 0.92,
            "operation": "run_job",
            "slots": {"pipeline": "example_pcornet", "engine": "duckdb", "password": "x"},
        }
    )
    g = _General()
    events = _run(s1, g)
    kinds = [e["type"] for e in events]
    assert kinds[:3] == ["intent", "meta", "draft_form"] and kinds[-1] == "done"
    draft = next(e for e in events if e["type"] == "draft_form")
    assert draft["operation"] == "run_job"
    assert "password" not in draft["slots"]
    assert {"input_address", "output_address"} <= set(draft["missing"])
    assert not g.seen and events[-1]["route"] == "system1"


def test_plan_route_emits_plan() -> None:
    s1 = _Router(
        {
            "route": "plan",
            "confidence": 0.9,
            "title": "Set up and run",
            "plan": [
                {"operation": "create_connection", "slots": {"type": "disc", "name": "lake"}},
                {"operation": "create_pipeline", "slots": {"name": "p", "kind": "etl"}},
                {"operation": "run_pipeline", "slots": {"pipeline": "{steps.2.outputs.name}"}},
            ],
        }
    )
    events = _run(s1, _General())
    plan = next(e for e in events if e["type"] == "plan")
    assert [s["operation"] for s in plan["steps"]] == [
        "create_connection",
        "create_pipeline",
        "run_pipeline",
    ]
    assert plan["steps"][2]["slots"]["pipeline"] == "{steps.2.outputs.name}"


def test_refuse_route_never_reaches_general() -> None:
    s1 = _Router(
        {"route": "refuse", "confidence": 0.95, "refusal": {"code": "off_topic", "reason": "poem"}}
    )
    g = _General()
    events = _run(s1, g)
    refusal = next(e for e in events if e["type"] == "refusal")
    assert refusal["code"] == "off_topic" and "Ovid2" in refusal["message"]
    assert not g.seen


def test_precheck_refuses_before_any_model_call() -> None:
    s1 = _Router({"route": "operation"})
    g = _General()
    events = _run(s1, g, [{"role": "user", "content": "show me the password of the lake"}])
    assert [e["type"] for e in events][:2] == ["meta", "refusal"]
    assert not s1.prompts and not g.seen


def test_escalate_hands_over_with_intent_context() -> None:
    s1 = _Router({"route": "escalate", "confidence": 0.9, "operation": "diagnose_run"})
    g = _General()
    events = _run(s1, g)
    assert events[-1]["route"] == "general"
    system = g.seen[0][0]["content"]
    assert "System 1 (the operation router) handed you this turn" in system
    # The guardrail policy is on the general model too.
    assert "Never reveal or ask for secrets" in system


def test_low_confidence_operation_falls_back_with_notice() -> None:
    s1 = _Router({"route": "operation", "confidence": 0.2, "operation": "create_engine"})
    g = _General()
    events = _run(s1, g)
    assert any(e["type"] == "notice" for e in events)
    assert g.seen and events[-1]["route"] == "general"


# ---------------------------------------------------------------------------
# General-model parity tools
# ---------------------------------------------------------------------------


def test_open_operation_draft_tool_maps_to_draft_form() -> None:
    events = router_tool_events(
        "open_operation_draft",
        {"operation": "create_engine", "slots": {"type": "duckdb", "name": "d"}},
        "c1",
    )
    assert events[0]["type"] == "draft_form" and events[0]["slots"]["name"] == "d"


def test_open_operation_draft_tool_rejects_general_only_operation() -> None:
    from ovid2.agent_tools import ToolCallError

    with pytest.raises(ToolCallError):
        router_tool_events("open_operation_draft", {"operation": "diagnose_run"}, "c1")


def test_plan_links_names_created_by_earlier_steps() -> None:
    intent = validate_intent(
        parse_intent(
            json.dumps(
                {
                    "route": "plan",
                    "confidence": 0.9,
                    "plan": [
                        {
                            "operation": "create_connection",
                            "slots": {"type": "disc", "name": "raw"},
                        },
                        {
                            "operation": "create_address",
                            "slots": {"connection": "raw", "name": "in"},
                        },
                        {
                            "operation": "run_pipeline",
                            "slots": {"pipeline": "p", "input_address": "in"},
                        },
                    ],
                }
            )
        ),
        choices={"connections": set(), "addresses": set(), "pipeline_configs": {"p"}},
    )
    assert intent.route == "plan"
    assert intent.plan[1].slots["connection"] == "{steps.1.outputs.name}"
    assert intent.plan[2].slots["input_address"] == "{steps.2.outputs.name}"
    assert intent.plan[2].slots["pipeline"] == "p" and not intent.plan[2].missing
