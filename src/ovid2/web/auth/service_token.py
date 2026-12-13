"""Service-principal bearer-token verifier for the MCP / agent tier.

The MCP server (``src/ovid2/mcp/``) is the untrusted planner in the
harness / API / executor trust model. It cannot hold a session cookie,
so when it needs to authenticate to the ovid2 API it presents a fixed
service-principal bearer token. This module maps a presented token onto
a :class:`~ovid2.web.auth.roles.Role`.

The token→role map is stored as a HASH map under
``$XDG_CONFIG_HOME/ovid2/secrets.d/auth_service_tokens.json`` (mode
``0o600``) with the shape ``{"<sha256hex>": "<role>"}`` or — to bind a
token to workspaces (adr-workspaces.md) —
``{"<sha256hex>": {"role": "<role>", "workspaces": ["default", "lab"]}}``.
A plain role string means ``workspaces: ["default"]``. Only the
SHA-256 hex digest of each token is persisted — the plaintext token is
never stored, logged, or returned.

Security invariants:

- The plaintext token is never logged or persisted; only its SHA-256
  digest is compared against the on-disk map.
- A token whose stored role string is missing or unparseable falls back
  to the configurable ``settings.auth.service_principal_role`` (default
  :data:`~ovid2.web.auth.roles.Role.PIPELINE_OPERATOR`) — never
  ``system_admin``.
- Lookup is by digest, so the presented plaintext never lands in an
  error message.

**Short-lived tokens.** ``ovid2 selftest`` needs to submit one run through the
API as an operator. :func:`add_token` mints a token that expires on its own
and stores its digest in a *separate* secret (:data:`EPHEMERAL_SECRET_NAME`),
so the operator-managed map above is never rewritten by automation;
:func:`remove_token` deletes it. An expired entry is ignored.
"""

from __future__ import annotations

import hashlib
import logging
import secrets as _stdlib_secrets
import time

from ovid2.config import secrets as _secrets
from ovid2.web.auth.roles import Role
from ovid2.web.services import settings_svc

logger = logging.getLogger(__name__)

__all__ = [
    "EPHEMERAL_SECRET_NAME",
    "SECRET_NAME",
    "add_token",
    "is_configured",
    "remove_token",
    "token_workspaces",
    "verify_token",
]

#: Logical secret name (stem of the JSON blob under ``secrets.d/``).
SECRET_NAME: str = "auth_service_tokens"  # noqa: S105 — file stem, not a token

#: Secret holding short-lived tokens: ``{"<sha256hex>": "<role>|<expires>|<workspace>"}``.
EPHEMERAL_SECRET_NAME: str = "auth_ephemeral_tokens"  # noqa: S105 — file stem, not a token

#: Longest life an ephemeral token may be given.
MAX_EPHEMERAL_TTL_SECONDS: int = 3600

#: Hard floor for the fallback role. A service-principal token must never
#: silently escalate to ``system_admin`` even if the settings default is
#: mis-configured to that value.
_MAX_FALLBACK_ROLE: Role = Role.PIPELINE_OPERATOR


def _load_entries() -> dict[str, dict[str, object]]:
    """Return ``{sha256hex: {"role": str, "workspaces": [slug, …]}}`` (normalised)."""
    try:
        payload = _secrets.load_secret(SECRET_NAME)
    except _secrets.SecretNotFoundError:
        return _load_ephemeral()
    out: dict[str, dict[str, object]] = {}
    for key, value in payload.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, str):
            out[key] = {"role": value, "workspaces": ["default"]}
        elif isinstance(value, dict):
            raw_ws = value.get("workspaces")
            ws = (
                [str(w) for w in raw_ws if isinstance(w, str)]
                if isinstance(raw_ws, list)
                else ["default"]
            )
            out[key] = {"role": str(value.get("role") or ""), "workspaces": ws}
    out.update(_load_ephemeral())
    return out


def _load_ephemeral_raw() -> dict[str, str]:
    try:
        payload = _secrets.load_secret(EPHEMERAL_SECRET_NAME)
    except _secrets.SecretNotFoundError:
        return {}
    return {k: v for k, v in payload.items() if isinstance(k, str) and isinstance(v, str)}


def _unpack(packed: str) -> tuple[str, float, str]:
    """Split a stored ``role|expires|workspace`` value (expiry 0 when malformed)."""
    role, _, rest = packed.partition("|")
    expires, _, workspace = rest.partition("|")
    try:
        return role, float(expires), workspace or "default"
    except ValueError:
        return role, 0.0, workspace or "default"


def _load_ephemeral() -> dict[str, dict[str, object]]:
    """Return the unexpired short-lived tokens in the normalised entry shape."""
    now = time.time()
    out: dict[str, dict[str, object]] = {}
    for digest, packed in _load_ephemeral_raw().items():
        role, expires, workspace = _unpack(packed)
        if expires > now and role != Role.SYSTEM_ADMIN.value:
            out[digest] = {"role": role, "workspaces": [workspace]}
    return out


def _store_ephemeral(entries: dict[str, str], *, actor: str) -> None:
    from ovid2.web.models import SecretWrite
    from ovid2.web.services import secrets_svc

    if entries:
        secrets_svc.write_secret(EPHEMERAL_SECRET_NAME, SecretWrite(values=entries), actor=actor)
    elif secrets_svc.get_secret(EPHEMERAL_SECRET_NAME) is not None:
        secrets_svc.delete_secret(EPHEMERAL_SECRET_NAME, actor=actor)


def add_token(
    role: Role, *, actor: str, ttl_seconds: int = 900, workspace: str = "default"
) -> tuple[str, str]:
    """Mint a short-lived service token.

    Args:
        role: Role the token carries; ``system_admin`` is refused.
        actor: Who is minting it (audit).
        ttl_seconds: Life of the token, capped at
            :data:`MAX_EPHEMERAL_TTL_SECONDS`.
        workspace: The one workspace the token may act in.

    Returns:
        ``(token, digest)``. The plaintext token exists only in the caller's
        memory; pass ``digest`` to :func:`remove_token` when done.

    Raises:
        ValueError: For ``system_admin`` or a non-positive lifetime.
    """
    if role == Role.SYSTEM_ADMIN:
        raise ValueError("A service token must not carry system_admin.")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")
    token = _stdlib_secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires = int(time.time()) + min(ttl_seconds, MAX_EPHEMERAL_TTL_SECONDS)
    now = time.time()
    entries = {d: p for d, p in _load_ephemeral_raw().items() if _unpack(p)[1] > now}
    entries[digest] = f"{role.value}|{expires}|{workspace}"
    _store_ephemeral(entries, actor=actor)
    return token, digest


def remove_token(digest: str, *, actor: str) -> bool:
    """Delete a short-lived token by digest. Returns whether it existed."""
    entries = _load_ephemeral_raw()
    if digest not in entries:
        return False
    del entries[digest]
    _store_ephemeral(entries, actor=actor)
    return True


def token_workspaces(token: str) -> tuple[str, ...]:
    """Return the workspaces a service token may act in (empty when unknown)."""
    if not token:
        return ()
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    entry = _load_entries().get(digest)
    if entry is None:
        return ()
    ws = entry.get("workspaces")
    return tuple(ws) if isinstance(ws, list) else ()


def _load_map() -> dict[str, str]:
    """Return the ``{sha256hex: role_string}`` token map, or an empty dict.

    Reads through :func:`ovid2.config.secrets.load_secret` (the same
    loader the rest of the app uses) so the ``0o600`` permission check
    applies. A missing secret file is treated as "no tokens configured".

    Returns:
        The token→role map with string keys and values; empty when no
        secret file exists or the payload is malformed.
    """
    return {key: str(entry["role"]) for key, entry in _load_entries().items()}


def _fallback_role() -> Role:
    """Return the configured fallback role, clamped away from admin.

    Reads ``settings.auth.service_principal_role`` and parses it onto a
    :class:`Role`. An unknown or admin value collapses to
    :data:`_MAX_FALLBACK_ROLE` so a service token can never resolve to
    ``system_admin`` via the fallback path.
    """
    configured = settings_svc.get_settings().auth.service_principal_role
    try:
        role = Role(configured)
    except ValueError:
        logger.warning(
            "Service-principal fallback role %r is not a known role; using pipeline_operator.",
            configured,
        )
        return _MAX_FALLBACK_ROLE
    if role == Role.SYSTEM_ADMIN:
        logger.warning(
            "Service-principal fallback role must not be system_admin; using pipeline_operator."
        )
        return _MAX_FALLBACK_ROLE
    return role


def is_configured() -> bool:
    """Return ``True`` iff at least one service token is configured on disk."""
    return bool(_load_map())


def verify_token(token: str) -> Role | None:
    """Resolve a presented bearer token to its mapped :class:`Role`.

    The token is SHA-256 hex-digested and looked up in the on-disk map.
    A hit whose stored role parses cleanly returns that role; a hit whose
    stored role is missing or unparseable returns the configured fallback
    (never ``system_admin``). A miss — or an empty token — returns
    ``None``.

    The plaintext token is never logged.

    Args:
        token: The candidate bearer token presented by the client.

    Returns:
        The mapped role, or ``None`` when the token is empty or unknown.
    """
    if not token:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    token_map = _load_map()
    stored_role = token_map.get(digest)
    if stored_role is None:
        return None
    try:
        role = Role(stored_role)
    except ValueError:
        logger.warning("Service token carries unknown role string; using fallback.")
        return _fallback_role()
    if role == Role.SYSTEM_ADMIN:
        logger.warning("Service token mapped to system_admin; downgrading to fallback.")
        return _fallback_role()
    return role


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("service_token is a library module; not runnable directly.")
