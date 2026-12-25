"""Contract: the assistant's agent-tool catalogue is safe and in sync (L2).

The catalogue (``resources/agent_tools/catalogue.yaml``) is the allow-list
of ``/api/v1`` operations the right-panel assistant may call. These
checks keep it honest:

1. It loads with the real loader (schema + placeholder validation).
2. Every entry names a real route + method in the pinned OpenAPI
   snapshot, and the capability it declares equals the capability the
   route actually enforces.
3. ``mutating`` ⇔ non-GET; a DELETE is listed only on a route behind the
   human-approval gate, and only as a proposal.
4. Sensitive surfaces are never exposed (secrets, settings writes,
   install, users, approvals, LLM connections, storage browse, file
   preview, filesystem listing, assistant chat itself).
5. The executor-side runtime can only ever issue GET.
6. UI actions (``ui_action: true``) have no route at all, are limited to
   a pinned set of cosmetic browser actions, and their argument
   allow-lists agree with the browser's (theme.js /
   _appearance_prepaint.html / appearance.js / llm_panel.js).
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

from ovid2.agent_tools import load_catalogue

_SNAPSHOT = Path(__file__).parent / "data" / "openapi.snapshot.json"

_FORBIDDEN_PREFIXES = (
    "/api/v1/secrets",
    "/api/v1/settings",
    "/api/v1/install",
    "/api/v1/users",
    "/api/v1/approvals",
    "/api/v1/llms",
    "/api/v1/llm/",
    "/api/v1/storage",
    "/api/v1/fs",
    # Data Space table *rows* (patient data) never reach the LLM; only
    # the metadata-only ``GET /api/v1/dataspace/table`` is allowed.
    "/api/v1/dataspace/table/",
)
_FORBIDDEN_SUFFIXES = ("/file", "/events.log", "/metrics/stream", "/artifact")


@pytest.mark.contract
def test_catalogue_loads() -> None:
    tools = load_catalogue()
    assert tools, "catalogue must not be empty"
    assert len({t.name for t in tools}) == len(tools)


@pytest.mark.contract
def test_every_tool_matches_a_real_route() -> None:
    spec = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
    paths = spec["paths"]
    missing = [
        f"{t.method} {t.path} ({t.name})"
        for t in load_catalogue()
        if not t.ui_action and t.method.lower() not in paths.get(t.path, {})
    ]
    assert not missing, "catalogue references unknown routes:\n" + "\n".join(missing)


def _flat_routes(app: Any) -> list[Any]:
    """Every concrete route, across FastAPI versions.

    FastAPI >= 0.12x keeps ``include_router`` children behind lazy
    ``_IncludedRouter`` entries in ``app.routes`` (and exposes
    ``fastapi.routing.iter_route_contexts`` to flatten them); older
    versions expand them in place.
    """
    from fastapi import routing

    iter_contexts = getattr(routing, "iter_route_contexts", None)
    if iter_contexts is None:
        return list(app.routes)
    return [ctx.route for ctx in iter_contexts(app.routes)]


@pytest.mark.contract
def test_declared_capability_matches_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from ovid2.web.app import create_app

    enforced: dict[tuple[str, str], set[str]] = {}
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
            # ``{node_id:path}`` → ``{node_id}`` (OpenAPI drops converters).
            enforced[(method, re.sub(r"\{(\w+):\w+\}", r"{\1}", route.path))] = caps
    # Guard against a vacuous pass if route discovery ever breaks again.
    assert sum(1 for caps in enforced.values() if caps) > 10, "no capability-gated routes found"
    bad = [
        f"{t.name}: declares {t.capability}, route enforces "
        f"{sorted(enforced.get((t.method, t.path), set()))}"
        for t in load_catalogue()
        if not t.ui_action and enforced.get((t.method, t.path)) != {t.capability}
    ]
    assert not bad, "\n".join(bad)


@pytest.mark.contract
def test_mutating_flag_and_no_delete() -> None:
    for tool in load_catalogue():
        if tool.ui_action:
            assert not tool.mutating and not tool.method and not tool.path, tool.name
            assert tool.description.startswith("UI:"), (
                f"{tool.name}: ui_action tools must start their description with UI:"
            )
            continue
        assert tool.method in ("GET", "POST", "PUT", "PATCH", "DELETE"), tool.name
        assert tool.mutating is (tool.method != "GET"), tool.name
        assert not tool.description.startswith("UI:"), tool.name
        if tool.method == "DELETE":
            assert not tool.opens_draft, tool.name
            assert tool.description.startswith("PROPOSE DELETE"), (
                f"{tool.name}: DELETE tools must start their description with PROPOSE DELETE"
            )
        if tool.opens_draft:
            assert tool.description.startswith("DRAFT"), (
                f"{tool.name}: opens_draft tools must start their description with DRAFT"
            )
        elif tool.mutating:
            assert tool.description.startswith("PROPOSE"), (
                f"{tool.name}: write tools must start their description with PROPOSE "
                "so the model knows they only create a confirmation card"
            )


@pytest.mark.contract
def test_delete_tools_only_on_approval_gated_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DELETE tool is a proposal *and* behind the human-approval gate.

    Its route handler must call ``_gate("<x>.delete", ...)`` (the destructive
    ops approval, ``approvals_svc.DESTRUCTIVE_ACTIONS``), so even a clicked
    card only creates a pending approval. Widening this is an ADR change
    (adr-llm-dual-system.md §4 "Writes are proposals").
    """
    import inspect

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from ovid2.web.app import create_app
    from ovid2.web.services.approvals_svc import DESTRUCTIVE_ACTIONS

    handlers: dict[tuple[str, str], Any] = {}
    for route in _flat_routes(create_app()):
        for method in getattr(route, "methods", set()) or ():
            handlers[(method, getattr(route, "path", ""))] = getattr(route, "endpoint", None)
    deletes = [t for t in load_catalogue() if t.method == "DELETE"]
    assert deletes, "expected the navigator delete proposals"
    bad: list[str] = []
    for tool in deletes:
        fn = handlers.get(("DELETE", tool.path))
        if fn is None:
            bad.append(f"{tool.name}: no DELETE {tool.path} route")
            continue
        actions = re.findall(r"_gate\(\s*\"([a-z_.]+)\"", inspect.getsource(fn))
        if not actions or not all(a in DESTRUCTIVE_ACTIONS for a in actions):
            bad.append(f"{tool.name}: {tool.path} is not behind a destructive-op approval gate")
        if set(tool.params.get("properties") or {}) - set(tool.path_params):
            bad.append(f"{tool.name}: DELETE tools take path params only")
    assert not bad, "\n".join(bad)


# Routes that create a *non-executing* draft job. ``opens_draft`` (browser
# runs the call without a proposal click) is allowed ONLY on these — the
# human gate is the ▶ on the draft's run page. Widening this list is an
# ADR change (adr-llm-dual-system.md, "Draft jobs").
_DRAFT_ROUTES = {
    ("POST", "/api/v1/job-drafts"),
    ("POST", "/api/v1/pipelines/{name}/draft"),
    # Report Studio: a private, unshared draft report (adr-report-studio.md).
    ("POST", "/api/v1/report-drafts"),
    # Workflows: a *disabled* workflow opened on the canvas (adr-workflows.md).
    ("POST", "/api/v1/workflow-drafts"),
}


@pytest.mark.contract
def test_opens_draft_only_on_draft_routes() -> None:
    bad = [
        f"{t.name} → {t.method} {t.path}"
        for t in load_catalogue()
        if t.opens_draft and (t.method, t.path) not in _DRAFT_ROUTES
    ]
    assert not bad, "opens_draft is reserved for draft-creating routes:\n" + "\n".join(bad)


@pytest.mark.contract
def test_draft_routes_never_queue() -> None:
    """Draft routes store ``status='draft'``, which the worker never claims."""
    src = (
        Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web" / "routes" / "api_v1.py"
    ).read_text(encoding="utf-8")

    def _body(fn: str) -> str:
        m = re.search(rf"def {fn}\(.*?\n(?=@router|\Z)", src, re.S)
        assert m, f"{fn} route missing"
        return m.group(0)

    a = _body("api_create_job_draft")
    assert "jobs_svc.create_draft(" in a and "jobs_svc.submit(" not in a
    b = _body("api_draft_pipeline_config")
    assert "draft=True" in b and "jobs_svc.submit(" not in b
    c = _body("api_create_report_draft")
    assert 'status="draft"' in c and "jobs_svc." not in c and "export_report(" not in c
    d = _body("api_create_workflow_draft")
    assert "enabled=False" in d and "start_run(" not in d and "jobs_svc." not in d


@pytest.mark.contract
def test_no_sensitive_surfaces() -> None:
    bad = [
        f"{t.name} → {t.path}"
        for t in load_catalogue()
        if t.path.startswith(_FORBIDDEN_PREFIXES) or t.path.endswith(_FORBIDDEN_SUFFIXES)
    ]
    assert not bad, "sensitive routes must not be agent tools:\n" + "\n".join(bad)


@pytest.mark.contract
def test_executor_never_issues_non_get(src_root: Path) -> None:
    """``ovid2.llm`` never calls an HTTP mutation on the Ovid2 API client."""
    py = src_root / "llm" / "api_client.py"
    tree = ast.parse(py.read_text(encoding="utf-8"))
    verbs = {"post", "put", "patch", "delete"}
    calls = [
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in verbs
    ]
    assert not calls, f"api_client must be GET-only, found {calls}"
    loop = (src_root / "llm" / "tool_loop.py").read_text(encoding="utf-8")
    assert re.search(r"client\.request\(\s*\"GET\"", loop), "tool_loop must request GET only"


@pytest.mark.contract
def test_agent_tools_package_is_tier_neutral(src_root: Path) -> None:
    """``ovid2.agent_tools`` imports nothing from web / mcp / llm / executor tiers."""
    banned = (
        "ovid2.web",
        "ovid2.mcp",
        "ovid2.llm",
        "ovid2.core",
        "ovid2.drivers",
        "ovid2.connections",
        "ovid2.config.secrets",
    )
    offenders = []
    for py in (src_root / "agent_tools").rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            mods = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else []
            )
            offenders += [
                f"{py.name}: {m}"
                for m in mods
                if any(m == b or m.startswith(b + ".") for b in banned)
            ]
    assert not offenders, "\n".join(offenders)


# ---------------------------------------------------------------------------
# UI actions (browser-only, cosmetic). Widening this set is an ADR change
# (adr-llm-dual-system.md, "UI actions"): each new name needs a matching,
# re-validating handler in llm_panel.js and must stay cosmetic + undoable.
# ---------------------------------------------------------------------------

_UI_ACTIONS = {
    "set_appearance",
    "save_appearance",
    "apply_saved_appearance",
    # Report Studio working-copy edits (adr-report-studio.md): validated by
    # the server-side layout validator, undoable, never saved by the agent.
    "edit_report_layout",
    # Workflow canvas hand-off (adr-llm-dual-system.md "UI actions"): opens
    # /workflows/new with an unsaved, browser-revalidated working copy.
    "open_workflow_canvas",
    # Pipeline navigator selection / highlight (adr-atlas.md "Steward"):
    # ids re-checked against the loaded graph, no fetch, undoable.
    "focus_navigator",
    # Navigation (adr-llm-dual-system.md "UI actions", 2026-12-20): opens a
    # page built only from a link in the user's own left menu; undo = back.
    "open_page",
    # The editable form on the current page (assistant_form.js): fills
    # fields with highlight + Undo, never submits (adr-assistant-operation-router.md).
    "fill_form",
    # Page controls (assistant_controls.js, Amendment 2026-12-20b): presses
    # only controls marked data-assistant-control (view controls and Test
    # probes), re-checked live, with Undo; never Save / Run / Delete.
    "press_control",
    # Voice mode only (adr-voice-genui.md Amendment 2026-12-22): ends the voice
    # conversation (mic off, Talk off) after the user says they are done; the
    # browser re-checks voice mode is on. Undo = press Talk (a human click).
    "end_voice",
}
# Operation-router tools (adr-assistant-operation-router.md): catalogue UI
# entries with no method / path that the executor turns into ``draft_form``
# / ``plan`` events. The *web tier* re-validates them against the operation
# catalogue and the user's own role before anything opens — they never
# reach applyUiAction, so they are not in the browser's UI_ACTIONS list.
_ROUTER_UI_TOOLS = {"open_operation_draft", "propose_plan"}
# Generative UI (adr-voice-genui.md): arrives as a ``ui_component`` event the
# web tier checks and renders; offered on the voice page only.
_GENUI_TOOLS = {"render_component"}
# A UI action is ``use_llm`` unless its effect only makes sense for a user
# who can finish it (the workflow canvas hand-off needs ``manage_config``).
_UI_ACTION_CAPABILITY = {"open_workflow_canvas": "manage_config"}
_STATIC = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web" / "static"
_TEMPLATES = _STATIC.parent / "templates"


def _js_list(src: str, var: str) -> list[str]:
    m = re.search(rf"var {var} = \[(.*?)\];", src, re.S)
    assert m, f"{var} not found"
    return re.findall(r'"([^"]+)"', re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S))


@pytest.mark.contract
def test_ui_actions_are_pinned() -> None:
    names = {t.name for t in load_catalogue() if t.ui_action}
    assert names == _UI_ACTIONS | _ROUTER_UI_TOOLS | _GENUI_TOOLS, (
        f"UI actions changed: {sorted(names)}"
    )
    for t in load_catalogue():
        if t.ui_action:
            assert t.params.get("additionalProperties") is False, t.name
            assert t.capability == _UI_ACTION_CAPABILITY.get(t.name, "use_llm"), t.name


@pytest.mark.contract
def test_ui_actions_handled_and_revalidated_in_browser() -> None:
    js = (_STATIC / "llm_panel.js").read_text(encoding="utf-8")
    assert sorted(_js_list(js, "UI_ACTIONS")) == sorted(_UI_ACTIONS)
    assert 'case "ui_action":' in js
    # Router tools arrive as draft_form / plan events, never as ui_action.
    assert 'case "draft_form":' in js and 'case "plan":' in js
    from ovid2.llm.tool_loop import ROUTER_UI_TOOLS

    assert set(ROUTER_UI_TOOLS) == _ROUTER_UI_TOOLS
    from ovid2.genui import RENDER_TOOLS
    from ovid2.llm.tool_loop import GENUI_TOOLS

    assert set(GENUI_TOOLS) == set(RENDER_TOOLS) == _GENUI_TOOLS
    # The browser re-validates before applying, and never fetches for a UI action.
    body = js[js.index("function applyUiAction") : js.index("function undoUiAction")]
    assert "checkUiArgs(" in body and "fetch(" not in body
    assert "isKnownSlug" in js and "ALLOWED_VARS" in js


@pytest.mark.contract
def test_edit_report_layout_ops_match_layout_and_browser() -> None:
    """The report-edit op vocabulary agrees across catalogue, server and browser."""
    from ovid2.agent_tools import get_tool
    from ovid2.reports.layout import OPS

    tool = get_tool("edit_report_layout")
    assert tool is not None
    enum = tool.params["properties"]["ops"]["items"]["properties"]["op"]["enum"]
    assert list(enum) == list(OPS)
    panel = (_STATIC / "llm_panel.js").read_text(encoding="utf-8")
    assert _js_list(panel, "REPORT_OPS") == list(OPS)
    studio = (_STATIC / "report_studio.js").read_text(encoding="utf-8")
    assert _js_list(studio, "OPS") == list(OPS)
    # The Studio applies agent ops through the same server validator and never saves.
    hook = studio[studio.index("window.Ovid2ReportStudio = {") :]
    assert "applyOps: function (ops) {\n      return applyOps(ops).then(" in hook
    assert "S.agentEdits = true" in hook
    body = studio[studio.index("function applyOps(") : studio.index("function rerender(")]
    assert "save: false" in body and '"PUT"' not in body
    # Autosave must not turn an assistant edit into a save: every autosave
    # entry point checks ``S.agentEdits`` (cleared only by a completed save).
    auto = studio[
        studio.index("function scheduleAutosave(") : studio.index("function flushAutosave(")
    ]
    assert auto.count("S.agentEdits") >= 2
    flush = studio[studio.index("function flushAutosave(") :]
    assert "!S.agentEdits" in flush[: flush.index("}")]


@pytest.mark.contract
def test_set_appearance_theme_enum_matches_browser() -> None:
    from ovid2.agent_tools import get_tool

    tool = get_tool("set_appearance")
    assert tool is not None
    enum = tool.params["properties"]["theme"]["enum"]
    theme_js = (_STATIC / "theme.js").read_text(encoding="utf-8")
    js_slugs = re.findall(r'\{ slug: "([a-z0-9-]+)"', theme_js)
    assert enum == js_slugs, "set_appearance theme enum must equal THEMES in theme.js"
    prepaint = (_TEMPLATES / "_appearance_prepaint.html").read_text(encoding="utf-8")
    known = _js_list(prepaint, "KNOWN")
    assert set(enum) <= set(known), "pre-paint KNOWN must list every theme"


@pytest.mark.contract
def test_set_appearance_vars_match_browser_allow_list() -> None:
    from ovid2.agent_tools import get_tool

    tool = get_tool("set_appearance")
    assert tool is not None
    model_vars = set(tool.params["properties"]["appearance"]["properties"])
    allowed = set(_js_list((_STATIC / "appearance.js").read_text(encoding="utf-8"), "ALLOWED_VARS"))
    derived = {"--accent-hover", "--accent-subtle", "--accent-fg"}
    assert model_vars == allowed - derived, (
        f"catalogue vs ALLOWED_VARS drift: {sorted(model_vars ^ (allowed - derived))}"
    )


@pytest.mark.contract
def test_open_page_targets_are_left_menu_pages() -> None:
    """Every open_page target has a data-nav link in the shell's left menu."""
    from ovid2.agent_tools import get_tool

    tool = get_tool("open_page")
    assert tool is not None
    pages = tool.params["properties"]["page"]["enum"]
    base = (_STATIC.parent / "templates" / "base.html").read_text(encoding="utf-8")
    nav = set(re.findall(r'data-nav="([a-z-]+)"', base))
    assert set(pages) <= nav, sorted(set(pages) - nav)
    panel = (_STATIC / "llm_panel.js").read_text(encoding="utf-8")
    # The browser builds the URL from the menu link, never from the model.
    assert "#site-nav a.nav-item[data-nav=" in panel and "function pageUrl(" in panel


# The index template behind each open_page filter target (its list must read
# ``?q=`` through static/url_filter.js: a ``data-url-filter`` box, or the
# shared ``cards.bar`` / ``cards.filter``, which render one).
_FILTER_TEMPLATES = {
    "pipelines": "pipelines.html",
    "workflows": "workflows.html",
    "reports": "reports.html",
    "storage": "storage.html",
    "engines": "warehouses.html",
    "llms": "llms.html",
    "packages": "pipeline_packages.html",
    "health": "health.html",
}


def _js_obj_values(src: str, var: str) -> dict[str, str]:
    m = re.search(rf"var {var} = \{{(.*?)\}};", src, re.S)
    assert m, f"{var} not found"
    return dict(re.findall(r'"([^"]+)":\s*"([^"]+)"', m.group(1)))


@pytest.mark.contract
def test_open_page_filters_and_edit_views(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """open_page filter pages read ?q=; every edit view is a live GET page."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from ovid2.web.app import create_app

    panel = (_STATIC / "llm_panel.js").read_text(encoding="utf-8")
    filters = set(_js_list(panel, "PAGE_FILTERS"))
    assert filters == set(_FILTER_TEMPLATES), sorted(filters ^ set(_FILTER_TEMPLATES))
    templates = _STATIC.parent / "templates"
    for name in _FILTER_TEMPLATES.values():
        src = (templates / name).read_text(encoding="utf-8")
        assert "data-url-filter" in src or "cards.filter(" in src or "cards.bar(" in src, (
            f"{name}: no ?q= filter box"
        )
    base = (templates / "base.html").read_text(encoding="utf-8")
    assert '<script src="/static/url_filter.js" defer>' in base

    get_paths = {
        route.path
        for route in _flat_routes(create_app())
        if "GET" in (getattr(route, "methods", None) or set())
    }
    edit = _js_obj_values(panel, "PAGE_EDIT") | _js_obj_values(panel, "STORAGE_DETAIL")
    assert edit, "PAGE_EDIT is empty"
    for key, template in edit.items():
        assert "{item}" in template, key
        # Route placeholders are named per route ({name}, {workflow}, …).
        pattern = re.compile("^" + re.escape(template).replace(r"\{item\}", r"\{[a-z_]+\}") + "$")
        assert any(pattern.match(p) for p in get_paths), (
            f"open_page {key}: {template} is not a GET page"
        )
    tool = load_catalogue()
    entry = next(t for t in tool if t.name == "open_page")
    props = entry.params["properties"]
    assert props["view"]["enum"] == ["detail", "edit"]
    assert "filter" in props
    # Data Space places (path + table tab), same patterns as the browser.
    assert props["tab"]["enum"] == _js_list(panel, "DS_TABS")
    m = re.search(r"var DS_PATH = /(.+?)/;", panel)
    assert m and m.group(1).replace("\\/", "/") == props["path"]["pattern"]


@pytest.mark.contract
def test_press_control_pins_match_the_browser() -> None:
    """press_control's name / item patterns are the ones the browser re-checks."""
    entry = next(t for t in load_catalogue() if t.name == "press_control")
    props = entry.params["properties"]
    js = (_STATIC / "assistant_controls.js").read_text(encoding="utf-8")
    name = re.search(r"var NAME = /(.+?)/;", js)
    item = re.search(r"var ITEM = /(.+?)/;", js)
    assert name and name.group(1) == props["control"]["pattern"]
    assert item and item.group(1).replace("\\/", "/") == props["item"]["pattern"]
    assert props["state"]["enum"] == _js_list(js, "STATES")
    from ovid2.llm import tool_loop

    assert tool_loop._CTL_NAME.pattern == props["control"]["pattern"]
    assert tool_loop._CTL_ITEM.pattern == props["item"]["pattern"]
