"""Agent Ovid may fill every editable form — and never a forbidden one.

``static/assistant_form.js`` only reads / fills a form marked
``data-assistant-form``; ``data-assistant-form="off"`` keeps it out. This
pins that:

* every POST form that edits something (its class is one of
  ``_EDITING_CLASSES``) declares the marker, on or off — so a new edit page
  cannot silently miss the feature;
* the pages the assistant must reach are marked on;
* forbidden surfaces (secrets, users, install, approvals, workspace members,
  sign-in, overwrite confirmation) are never marked on.

ADR: .opencode/knowledge/delta/adr-assistant-operation-router.md.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "ovid2" / "web" / "templates"
_FORM_TAG = re.compile(r"<form\b[^>]*>", re.S)
_EDITING_CLASSES = (
    "edit-form",
    "submit-form",
    "builder-form",
    "sc-form",
    "form-grid",
    "login-form",
    "overwrite-confirm-form",
)
_MUST_BE_ON = (
    "pipeline_edit.html",
    "pipeline_new_config.html",
    "pipeline_new.html",
    "connection_edit.html",
    "address_edit.html",
    "address_new_form.html",
    "engine_edit.html",
    "llm_edit.html",
    "llms.html",
    "_package_spec_edit.html",  # formatter_edit.html and mapper_edit.html
    "settings.html",
    "submit.html",
)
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


def _post_forms(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [
        " ".join(m.group(0).split())
        for m in _FORM_TAG.finditer(text)
        if re.search(r'method="post"', m.group(0), re.I)
    ]


def _classes(tag: str) -> set[str]:
    m = re.search(r'class="([^"]*)"', tag)
    return set(m.group(1).split()) if m else set()


@pytest.mark.contract
def test_every_editing_form_declares_the_marker() -> None:
    missing = []
    for path in sorted(_TEMPLATES.rglob("*.html")):
        if path.name == "_form.html":  # usage example in the doc comment
            continue
        for tag in _post_forms(path):
            if _classes(tag) & set(_EDITING_CLASSES) and "data-assistant-form" not in tag:
                missing.append(f"{path.name}: {tag[:120]}")
    assert not missing, (
        'editing forms without data-assistant-form (or data-assistant-form="off"): '
        + "; ".join(missing)
    )


@pytest.mark.contract
def test_reachable_pages_are_on() -> None:
    for name in _MUST_BE_ON:
        tags = _post_forms(_TEMPLATES / name)
        assert any(re.search(r"data-assistant-form(?!=)", t) for t in tags), (
            f"{name}: its form must be marked data-assistant-form"
        )


@pytest.mark.contract
def test_forbidden_surfaces_are_never_on() -> None:
    for name in _FORBIDDEN:
        path = _TEMPLATES / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"data-assistant-form(=\"([^\"]*)\")?", text):
            assert m.group(2) == "off", (
                f'{name}: a forbidden surface must be data-assistant-form="off"'
            )


@pytest.mark.contract
def test_page_form_script_skips_secrets_and_off_forms() -> None:
    src = (_TEMPLATES.parent / "static" / "assistant_form.js").read_text(encoding="utf-8")
    for needle in (
        '"password"',
        "/^sec_/",
        '"csrf_token"',
        'getAttribute("data-assistant-form") === "off"',
    ):
        assert needle in src, f"assistant_form.js lost its guard {needle}"
    base = (_TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert base.index("/static/assistant_form.js") < base.index("/static/assistant_draft.js")
