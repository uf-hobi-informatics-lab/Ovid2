"""Contract: the assistant operation catalogue (adr-assistant-operation-router.md).

``resources/agent_tools/operations.yaml`` is the closed list of operations
the System 1 router may open in draft mode. These checks keep it honest:

* it loads, every refusal code has a message, the code list is closed;
* every ``page`` operation names a live HTML GET page and a live POST
  ``form_action`` whose enforced capability equals the operation's;
* every ``api_draft`` operation names a live POST ``/api/v1`` draft route
  with the same capability, and that route is a *non-executing* draft
  route (the same allow-list as agent-tool ``opens_draft``);
* a closed-set slot is a select (``choices_from`` / ``enum``, rule U2);
* no secret slot is ever filled (``clean_slots`` / ``form_values``);
* the browser's page / draft allow-lists in ``assistant_plan.js`` equal
  the catalogue.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from ovid2.agent_tools.operations import (
    REFUSAL_CODES,
    clean_slots,
    form_values,
    load_operations,
)

_STATIC = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web" / "static"

#: Draft routes that never execute anything (mirrors the agent-tool contract).
_DRAFT_ROUTES = {
    "/api/v1/job-drafts",
    "/api/v1/report-drafts",
    "/api/v1/workflow-drafts",
    "/api/v1/pipelines/{name}/draft",
}


def _flat_routes(app: Any) -> list[Any]:
    from tests.contract._routes import iter_api_routes

    return [r for r, _ in iter_api_routes(app)]


@pytest.fixture(scope="module")
def enforced(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], set[str]]:
    mp = pytest.MonkeyPatch()
    base = tmp_path_factory.mktemp("ops")
    mp.setenv("XDG_CONFIG_HOME", str(base / "config"))
    mp.setenv("XDG_STATE_HOME", str(base / "state"))
    try:
        from ovid2.web.app import create_app

        out: dict[tuple[str, str], set[str]] = {}
        for route in _flat_routes(create_app()):
            dependant = getattr(route, "dependant", None)
            if dependant is None:
                continue
            caps: set[str] = set()
            for dep in dependant.dependencies:
                for cell in getattr(dep.call, "__closure__", None) or ():
                    value = cell.cell_contents
                    if type(value).__name__ == "Capability":
                        caps.add(value.value)
            for method in getattr(route, "methods", set()):
                out[(method, re.sub(r"\{(\w+):\w+\}", r"{\1}", route.path))] = caps
        return out
    finally:
        mp.undo()


def _route_key(template: str) -> str:
    """Normalise placeholder names so ``/x/{workflow}`` matches ``/x/{name}``."""
    return re.sub(r"\{[a-z_][a-z0-9_]*\}", "{}", template)


def _lookup(enforced: dict[tuple[str, str], set[str]], method: str, path: str) -> set[str] | None:
    want = _route_key(path)
    for (m, p), caps in enforced.items():
        if m == method and _route_key(p) == want:
            return caps
    return None


@pytest.mark.contract
def test_catalogue_loads_with_closed_refusals() -> None:
    cat = load_operations()
    assert cat.operations
    assert set(cat.refusals) == set(REFUSAL_CODES)
    assert {code for code, _ in cat.precheck} <= set(REFUSAL_CODES)


@pytest.mark.contract
def test_page_operations_target_live_routes(enforced: dict[tuple[str, str], set[str]]) -> None:
    bad: list[str] = []
    for op in load_operations().operations:
        if op.handler != "page":
            continue
        if _lookup(enforced, "GET", op.page) is None:
            bad.append(f"{op.id}: page {op.page} is not a live GET route")
        if not op.form_action:
            bad.append(f"{op.id}: a page operation needs form_action")
            continue
        caps = _lookup(enforced, "POST", op.form_action)
        if caps is None:
            bad.append(f"{op.id}: form_action {op.form_action} is not a live POST route")
        elif caps != {op.capability}:
            bad.append(f"{op.id}: declares {op.capability}, POST enforces {sorted(caps)}")
    assert not bad, "\n".join(bad)


@pytest.mark.contract
def test_api_draft_operations_use_draft_routes(
    enforced: dict[tuple[str, str], set[str]],
) -> None:
    drafts = {_route_key(p) for p in _DRAFT_ROUTES}
    bad: list[str] = []
    for op in load_operations().operations:
        if op.handler != "api_draft":
            continue
        if _route_key(op.draft_path) not in drafts:
            bad.append(f"{op.id}: {op.draft_path} is not a non-executing draft route")
        caps = _lookup(enforced, op.draft_method, op.draft_path)
        if caps != {op.capability}:
            bad.append(f"{op.id}: declares {op.capability}, route enforces {caps}")
    assert not bad, "\n".join(bad)


@pytest.mark.contract
def test_closed_set_slots_are_selects() -> None:
    """U2: a slot whose value must match a list declares where the list comes from."""
    must_choose = {
        "pipeline",
        "kind",
        "engine",
        "input_address",
        "output_address",
        "connection",
        "type",
        "cdm",
        "template",
        "workflow",
        "provider",
        "role",
        "trigger_type",
        "input_connection",
        "output_connection",
        "defaults_engine",
        "source_id",
        "template_id",
        "action",
    }
    bad = [
        f"{op.id}.{s.name}"
        for op in load_operations().operations
        for s in op.slots
        if s.name in must_choose and not (s.choices_from or s.enum)
    ]
    assert not bad, f"closed-set slots without choices_from / enum: {bad}"


@pytest.mark.contract
def test_secret_slots_are_never_filled() -> None:
    for op in load_operations().operations:
        secret = [s for s in op.slots if s.secret]
        if not secret:
            continue
        raw = {s.name: {"api_key": "x", "password": "y"} for s in secret}
        values, _ = clean_slots(op, raw)
        assert not set(values) & {s.name for s in secret}, op.id
        assert not any(k.startswith("sec_") for k in form_values(op, raw)), op.id
    # field_map slots only ever write non-secret prefixes.
    for op in load_operations().operations:
        for s in op.slots:
            if s.is_map:
                assert s.map_prefix in ("arg_", "loc_"), (op.id, s.name)


@pytest.mark.contract
def test_browser_allow_lists_match_catalogue() -> None:
    js = (_STATIC / "assistant_plan.js").read_text(encoding="utf-8")

    def js_list(var: str) -> set[str]:
        m = re.search(rf"var {var} = \[(.*?)\];", js, re.S)
        assert m, f"{var} not found in assistant_plan.js"
        return set(re.findall(r'"([^"]+)"', m.group(1)))

    ops = load_operations().operations
    assert js_list("ASSISTANT_PAGES") == {o.page for o in ops if o.handler == "page"}
    assert js_list("ASSISTANT_DRAFT_PATHS") == {
        o.draft_path for o in ops if o.handler == "api_draft"
    }


@pytest.mark.contract
def test_router_events_are_protocol_events() -> None:
    from ovid2.llm.protocol import EVENT_TYPES

    assert {"intent", "draft_form", "plan", "refusal"} <= EVENT_TYPES
