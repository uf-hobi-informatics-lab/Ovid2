"""Agent Ovid may press every view control — and never Save, Run or Delete.

``static/assistant_controls.js`` offers a control to the assistant only
when its markup says ``data-assistant-control="<name>"``; ``="off"`` keeps
it out. This pins that:

* every button, summary, and unnamed (view) checkbox / radio / select in a
  template declares the marker, on or off — a new control cannot silently
  miss the feature, nor silently become pressable;
* marker names are literal kebab-case; a repeated name carries
  ``data-assistant-item`` on every copy;
* a submit button is never "on";
* a control whose attributes or label say save / run / delete / cancel /
  approve / export … is "off" (only a person presses those);
* forbidden surfaces (secrets, users, install, approvals, members, sign-in,
  overwrite confirmation) have no "on" control;
* ``data-assistant-control-kind="probe"`` (reads, writes nothing) sits only
  on the Test / Refresh / Count buttons in :data:`PROBE_ATTRS`, the same
  list as ``assistant_controls.js``;
* buttons built by JavaScript are counted by the shrink-only ratchet
  ``unmarked_js_controls``.

ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md
(Amendment 2026-12-20b).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from tests.contract._ratchet import check_ratchet

_WEB = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web"
_TEMPLATES = _WEB / "templates"
_STATIC = _WEB / "static"
_REPO = Path(__file__).resolve().parents[2]

_TAG = re.compile(r"<(button|summary|select|input)\b((?:[^>{]|\{\{.*?\}\}|\{%.*?%\}|\{)*?)>", re.S)
_ATTR = re.compile(r'\b(data-[a-z0-9-]+)(?:="([^"]*)")?')
_NAME = re.compile(r"^(off|[a-z][a-z0-9-]{1,63})$")
_COMMENT = re.compile(r"\{#.*?#\}|<!--.*?-->", re.S)
_JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)

#: Attributes a "probe" control may carry (it reads and writes nothing).
#: Mirrors PROBE_ATTRS in static/assistant_controls.js.
PROBE_ATTRS = re.compile(
    r"^data-(test-[a-z-]+|ds-refresh-list|ds-refresh-table|ds-count|ds-sample-reload)$"
)

#: Words that make a control a person's to press: in a data-* attribute
#: name (as a dash-separated part) or as the first word of its label.
_HUMAN_ONLY = frozenset(
    {
        "save",
        "run",
        "rerun",
        "delete",
        "remove",
        "cancel",
        "approve",
        "reject",
        "submit",
        "export",
        "publish",
        "rename",
        "pause",
        "resume",
        "stop",
        "drop",
        "restore",
        "rollback",
        "overwrite",
        "upload",
        "import",
        "install",
        "apply",
        "commit",
        "promote",
        "revoke",
        "rotate",
        "logout",
        "send",
    }
)

#: Pages where no control is ever offered to the assistant.
_FORBIDDEN = (
    "secret_edit.html",
    "secrets.html",
    "users.html",
    "install.html",
    "approvals.html",
    "approval_detail.html",
    "login.html",
    "workspaces.html",
    "workspace_new.html",
    "workspace_detail.html",
    "overwrite_confirm.html",
)

#: Controls that must be on, so the requests that motivated this feature
#: keep working ("collapse all the workflows", Data Space browsing).
_MUST_BE_ON = {
    "navigator.html": ("fold-all", "clear", "past-runs", "overlay", "layer"),
    "dataspace.html": ("expand-all", "collapse-all", "sort", "group-by"),
}


def _templates() -> list[Path]:
    return sorted(_TEMPLATES.rglob("*.html"))


def _controls(path: Path) -> list[tuple[str, str, str, int]]:
    """``(kind, tag, label, line)`` for every control tag in a template."""
    text = _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), path.read_text(encoding="utf-8"))
    out = []
    for m in _TAG.finditer(text):
        kind, tag = m.group(1), m.group(0)
        if kind == "input" and not re.search(r'type="(checkbox|radio)"', tag):
            continue
        if kind in ("input", "select") and re.search(r"\bname=", tag):
            continue  # a form field: fill_form's, not a control
        if (
            kind == "button"
            and "data-assistant-control" not in tag
            and re.search(r'type="submit"', tag)
        ):
            continue  # a submit button stays a person's (and is checked below if marked)
        end = text.find("</" + kind, m.end()) if kind in ("button", "summary") else -1
        label = text[m.end() : end] if end != -1 else ""
        label = " ".join(re.sub(r"<[^>]*>", " ", _JINJA.sub(" ", label)).split())
        out.append((kind, tag, label, text.count("\n", 0, m.start()) + 1))
    return out


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1): m.group(2) or "" for m in _ATTR.finditer(_JINJA.sub("", tag))}


def _marker(tag: str) -> str | None:
    m = re.search(r'data-assistant-control="([^"]*)"', tag)
    return m.group(1) if m else None


def _human_only(tag: str, label: str) -> bool:
    for name in _attrs(tag):
        if (
            name.startswith("data-assistant")
            or name.startswith("data-show")
            or name.startswith("data-hide")
        ):
            continue
        if set(name.split("-")[1:]) & _HUMAN_ONLY:
            return True
    first = re.findall(r"[A-Za-z]+", label)
    return bool(first) and first[0].lower() in _HUMAN_ONLY


@pytest.mark.contract
def test_every_template_control_declares_the_marker() -> None:
    missing = [
        f"{p.relative_to(_TEMPLATES)}:{line} <{kind}> {label[:40]!r}"
        for p in _templates()
        for kind, tag, label, line in _controls(p)
        if _marker(tag) is None
    ]
    assert not missing, (
        "every button / summary / view checkbox / view select declares "
        'data-assistant-control="<name>" or ="off":\n' + "\n".join(missing)
    )


@pytest.mark.contract
def test_marker_names_are_literal_and_unique() -> None:
    bad, dup = [], []
    for p in _templates():
        names: Counter[str] = Counter()
        unitemised: Counter[str] = Counter()
        for _kind, tag, _label, line in _controls(p):
            name = _marker(tag)
            if name is None:
                continue
            if not _NAME.match(name):
                bad.append(f"{p.name}:{line} {name!r}")
                continue
            if name == "off":
                continue
            names[name] += 1
            if "data-assistant-item=" not in tag:
                unitemised[name] += 1
        dup += [f"{p.name}: {n}" for n, c in names.items() if c > 1 and unitemised[n]]
    assert not bad, (
        f"marker names are literal kebab-case (use data-assistant-item for repeats): {bad}"
    )
    assert not dup, f"a repeated control name needs data-assistant-item on every copy: {dup}"


@pytest.mark.contract
def test_person_only_controls_are_off() -> None:
    wrong = []
    for p in _templates():
        for _kind, tag, label, line in _controls(p):
            name = _marker(tag)
            if name in (None, "off"):
                continue
            if re.search(r'type="submit"', tag):
                wrong.append(f"{p.name}:{line} submit button {name!r}")
            elif _human_only(tag, label) and 'data-assistant-control-kind="probe"' not in tag:
                wrong.append(f"{p.name}:{line} {name!r} ({label[:30]!r})")
    assert not wrong, (
        "Save / Run / Delete / Cancel / Approve / Export … are a person's to press; mark them "
        'data-assistant-control="off":\n' + "\n".join(wrong)
    )


@pytest.mark.contract
@pytest.mark.parametrize("name", _FORBIDDEN)
def test_forbidden_pages_offer_no_control(name: str) -> None:
    path = _TEMPLATES / name
    if not path.is_file():
        pytest.skip(f"{name} not in this tree")
    on = [
        f"{line}: {_marker(tag)}"
        for _kind, tag, _label, line in _controls(path)
        if _marker(tag) not in (None, "off")
    ]
    assert not on, f"{name} is a forbidden surface; its controls are all off: {on}"


@pytest.mark.contract
def test_probe_controls_only_read() -> None:
    bad = []
    for p in _templates():
        for _kind, tag, _label, line in _controls(p):
            if 'data-assistant-control-kind="probe"' not in tag:
                continue
            if not any(PROBE_ATTRS.match(a) for a in _attrs(tag)):
                bad.append(f"{p.name}:{line}")
    assert not bad, f"a probe is a Test / Refresh / Count button ({PROBE_ATTRS.pattern}): {bad}"
    js = (_STATIC / "assistant_controls.js").read_text(encoding="utf-8")
    m = re.search(r"var PROBE_ATTRS = /(.+?)/;", js)
    assert m and m.group(1) == PROBE_ATTRS.pattern, "PROBE_ATTRS differs from assistant_controls.js"


@pytest.mark.contract
@pytest.mark.parametrize("template", sorted(_MUST_BE_ON))
def test_motivating_controls_are_on(template: str) -> None:
    names = {_marker(tag) for _k, tag, _l, _n in _controls(_TEMPLATES / template)}
    missing = [n for n in _MUST_BE_ON[template] if n not in names]
    assert not missing, f"{template} must offer {missing}"


# JavaScript-built buttons: a button literal / createElement("button") /
# el("button") / <summary without a marker nearby. Counted per file as
# constructions minus markers; shrink-only.
_JS_BUTTON = re.compile(
    r"""<button\b|<summary\b|createElement\(\s*["']button["']\s*\)|\bel\(\s*["']button["']"""
)
_JS_MARK = re.compile(r"data-assistant-control|assistantControl")
_JS_SKIP = {"assistant_controls.js", "assistant_form.js"}


def _unmarked_js() -> dict[str, int]:
    out: dict[str, int] = {}
    for p in sorted(_STATIC.rglob("*.js")):
        if p.name in _JS_SKIP or "vendor" in p.parts:
            continue
        text = p.read_text(encoding="utf-8")
        n = len(_JS_BUTTON.findall(text)) - len(_JS_MARK.findall(text))
        if n > 0:
            out[str(p.relative_to(_REPO))] = n
    return out


@pytest.mark.contract
def test_js_built_controls_ratchet() -> None:
    check_ratchet("unmarked_js_controls", _unmarked_js())


@pytest.mark.contract
def test_navigator_and_dataspace_scripts_mark_every_control() -> None:
    files = {
        k: v
        for k, v in _unmarked_js().items()
        if "/atlas/" in k or k.endswith("dataspace_explorer.js")
    }
    assert not files, f"the navigator and Data Space mark every control they build: {files}"


@pytest.mark.contract
def test_off_is_never_a_pressable_name() -> None:
    """``off`` passes the name pattern, so the browser must reject it by name."""
    js = (_STATIC / "assistant_controls.js").read_text(encoding="utf-8")
    assert 'name === "off" || !NAME.test(name)' in js
    assert 'args.control === "off"' in js
