"""Settings profiles: the one implementation of the store writers.

:class:`SvcWriters` is how :func:`ovid2.profiles.apply.apply` reaches the live
stores. Every write goes through the store's own service (validation, atomic
write, audit row), so applying a profile adds no second write path. The CLI
and the installer import this module lazily; it needs the ``[web]`` extra.

No secret is read here: resources carry ``secret_ref`` names only, and the
set of known secrets files is a list of names.
"""

from __future__ import annotations

import json
from typing import Any

from ovid2.packs import discovery as _packs
from ovid2.profiles import apply as profile_apply
from ovid2.profiles import capture as profile_capture
from ovid2.profiles import checks, envfile, store, yamlio
from ovid2.profiles.model import ApplyResult, Issue, ProfileError
from ovid2.profiles.runtime_catalogue import flatten, nest
from ovid2.profiles.schema import load_schema, validate_doc
from ovid2.web import db as web_db
from ovid2.web.models import (
    AddressWrite,
    ConnectionWrite,
    EngineWrite,
    GlobalSettings,
    LlmWrite,
)
from ovid2.web.services import (
    addresses_svc,
    connections_svc,
    engines_svc,
    llms_svc,
    secrets_svc,
    settings_svc,
)


def known_secret_names() -> set[str]:
    """Return the names of the secrets files of the active workspace."""
    return {s.name for s in secrets_svc.list_secrets()}


class SvcWriters:
    """Apply-time writers backed by the web services."""

    def __init__(self) -> None:
        web_db.ensure_schema()

    def check_resource(self, kind: str, name: str, body: dict[str, Any]) -> list[Issue]:
        """Check one resource against its type's field catalogue, without writing."""
        args = dict(body.get("args") or {})
        try:
            if kind == "connections":
                connections_svc.validate_payload(str(body.get("type")), args)
            elif kind == "engines":
                engines_svc.validate_payload(str(body.get("type")), args)
            elif kind == "llms":
                llms_svc.validate_payload(str(body.get("provider")), args)
            elif kind == "addresses":
                AddressWrite.model_validate(body)
        except ValueError as exc:
            return [Issue(f"{kind}.{name}", str(exc))]
        return []

    def write_resource(self, kind: str, name: str, body: dict[str, Any], *, actor: str) -> None:
        """Create or update one resource through its owning service."""
        ref = body.get("secret_ref")
        args = dict(body.get("args") or {})
        if kind == "connections":
            connections_svc.write_connection(
                name,
                ConnectionWrite(type=str(body.get("type")), args=args, secret_ref=ref),
                actor=actor,
            )
        elif kind == "engines":
            engines_svc.write_engine(
                name,
                EngineWrite(type=str(body.get("type")), args=args, secret_ref=ref),
                actor=actor,
            )
        elif kind == "llms":
            llms_svc.write_llm(
                name,
                LlmWrite(
                    provider=str(body.get("provider")),
                    role=str(body.get("role") or "general"),
                    args=args,
                    secret_ref=ref,
                ),
                actor=actor,
            )
        elif kind == "addresses":
            addresses_svc.write_address(name, AddressWrite.model_validate(body), actor=actor)
        else:
            raise ProfileError(f"Unknown resource kind '{kind}'.")

    def write_packs(self, enabled: list[str], *, actor: str) -> None:
        """Replace the enabled-pack list."""
        path = _packs.write_enabled(enabled)
        self.audit("packs.enabled_set", {"enabled": enabled, "path": str(path)}, actor=actor)

    def write_settings(self, settings: dict[str, Any], *, actor: str) -> None:
        """Replace ``settings.json`` (validated, atomic, audited)."""
        settings_svc.save_settings(GlobalSettings.model_validate(settings), actor=actor)

    def write_runtime(self, runtime: dict[str, Any], *, actor: str) -> None:
        """Merge the runtime fields into the managed block of the environment file."""
        flat = flatten(envfile.read_runtime())
        flat.update({k: v for k, v in flatten(runtime).items() if v is not None})
        path = envfile.write_runtime(nest(flat))
        self.audit("runtime.env_written", {"path": str(path), "fields": sorted(flat)}, actor=actor)

    def audit(self, action: str, detail: dict[str, Any], *, actor: str) -> None:
        """Append one audit row."""
        web_db.audit(
            actor=actor,
            action=action,
            target=str(detail.get("profile") or detail.get("path") or ""),
            before_hash=detail.get("before_hash"),
            after_hash=detail.get("after_hash"),
            detail_json=json.dumps(detail, sort_keys=True, default=str),
        )


# ---------------------------------------------------------------------------
# Web surface (``/api/v1/settings/profiles``)
# ---------------------------------------------------------------------------


class ProfileNotFound(ProfileError):
    """No stored profile has that name."""


def _issues(found: list[Issue]) -> list[dict[str, str]]:
    return [{"path": i.path, "message": i.message, "severity": i.severity} for i in found]


def _read(name: str) -> store.ProfileFile:
    store.validate_name(name)
    if name not in store.list_profiles():
        raise ProfileNotFound(f"There is no profile called '{name}'.")
    return store.read_profile(name)


def list_profiles() -> dict[str, Any]:
    """Return the stored profiles and which one is active."""
    active = store.get_active()
    items = []
    for name in store.list_profiles():
        doc = store.read_profile(name).doc or {}
        items.append(
            {
                "name": name,
                "description": str(doc.get("description") or ""),
                "automatic": name.startswith("auto-"),
                "active": active is not None and active.name == name,
            }
        )
    return {
        "profiles": items,
        "active": active.name if active else None,
        "applied_at": active.applied_at if active else None,
        "applied_by": active.applied_by if active else None,
        "modified_since_applied": profile_apply.drifted(),
    }


def validate_text(text: str) -> dict[str, Any]:
    """Check YAML text as a profile: syntax, schema, then the semantic rules."""
    doc, found = yamlio.parse(text)
    if doc is not None and not found:
        found = validate_doc(doc)
    if doc is not None and not found:
        found = profile_apply.preview(
            doc,
            known_secret_names=known_secret_names(),
            resource_check=SvcWriters().check_resource,
        ).issues
    return {"valid": not checks.blocking(found), "issues": _issues(found), "doc": doc}


def get_profile(name: str) -> dict[str, Any]:
    """Return one stored profile as text and as a parsed document."""
    file = _read(name)
    return {"name": name, "yaml": file.text, **validate_text(file.text)}


def current() -> dict[str, Any]:
    """Return the live installation as a profile document (never stored)."""
    doc = profile_capture.capture()
    return {"doc": doc, "yaml": yamlio.dump(doc)}


def save_profile(
    name: str, *, text: str | None, doc: dict[str, Any] | None, actor: str
) -> dict[str, Any]:
    """Store a profile from YAML text, or from a document edited as a form.

    A form save patches the stored text so its comments survive when possible.

    Raises:
        ProfileError: When neither form is given, or the text is not a YAML mapping.
    """
    store.validate_name(name)
    comments_lost = False
    if text is None:
        if doc is None:
            raise ProfileError("Send the profile as `yaml` or as `doc`.")
        previous = store.read_profile(name).text if name in store.list_profiles() else ""
        text, comments_lost = yamlio.patch(previous, doc) if previous else (yamlio.dump(doc), False)
    parsed, found = yamlio.parse(text)
    if parsed is None:
        raise ProfileError(found[0].message if found else "Not a YAML mapping.")
    store.write_profile(name, text)
    SvcWriters().audit("profile.saved", {"profile": name}, actor=actor)
    return {**get_profile(name), "comments_lost": comments_lost}


def capture_as(name: str, *, description: str, actor: str) -> dict[str, Any]:
    """Store the live installation as profile ``name``."""
    store.validate_name(name)
    doc = profile_capture.capture()
    doc["name"] = name
    if description:
        doc["description"] = description
    store.write_profile(name, yamlio.dump(doc))
    SvcWriters().audit("profile.captured", {"profile": name}, actor=actor)
    return get_profile(name)


def _web_doc(doc: dict[str, Any]) -> dict[str, Any]:
    """Return ``doc`` without ``runtime``: the web tier never writes environment files."""
    return {key: value for key, value in doc.items() if key != "runtime"}


def _changes(found: list[Any]) -> list[dict[str, Any]]:
    return [c.as_dict() for c in found]


def preview(name: str) -> dict[str, Any]:
    """Return what applying ``name`` from the panel would change."""
    doc = _read(name).doc
    full = profile_apply.preview(
        doc, known_secret_names=known_secret_names(), resource_check=SvcWriters().check_resource
    )
    runtime = [c for c in full.changes if c.section == "runtime"]
    web = (
        profile_apply.preview(
            _web_doc(doc),
            known_secret_names=known_secret_names(),
            resource_check=SvcWriters().check_resource,
        )
        if isinstance(doc, dict)
        else full
    )
    return {
        "name": name,
        "sha": web.sha,
        "changes": _changes(web.changes),
        "runtime_pending": _changes(runtime),
        "issues": _issues(full.issues),
        "blocked": bool(full.blocking),
        "requires_auth_confirm": full.requires_auth_confirm,
    }


def turns_auth_off(name: str) -> bool:
    """Return whether applying ``name`` would switch sign-in off."""
    return bool(preview(name)["requires_auth_confirm"])


def apply_profile(name: str, *, sha: str | None, confirm_auth_off: bool, actor: str) -> ApplyResult:
    """Apply ``name`` from the panel (everything except ``runtime``)."""
    doc = _read(name).doc
    return profile_apply.apply(
        name,
        _web_doc(doc) if isinstance(doc, dict) else doc,
        writers=SvcWriters(),
        known_secret_names=known_secret_names(),
        actor=actor,
        confirm_auth_off=confirm_auth_off,
        expected_preview_sha=sha,
    )


def delete_profile(name: str, *, actor: str) -> None:
    """Delete a stored profile (the active one is refused)."""
    _read(name)
    store.delete_profile(name)
    SvcWriters().audit("profile.deleted", {"profile": name}, actor=actor)


def schema() -> dict[str, Any]:
    """Return the profile JSON schema the editors are drawn from."""
    return load_schema()
