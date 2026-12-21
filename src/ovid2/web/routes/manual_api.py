"""``/api/v1/manual`` — the Ovid2 Manual as data, for Agent Ovid.

The manual (:mod:`ovid2.manual`) is Agent Ovid's reference for Ovid2's
concepts and how-tos. These read-only routes let the assistant's GET tools
``search_manual`` and ``read_manual_page`` (``resources/agent_tools/
catalogue.yaml``) find and read a page, so answers come from the manual
rather than the model's guesses. The manual is site-neutral documentation,
open to every activated user (the same gate as ``/manual``).

Routes:

- ``GET /api/v1/manual/search?q=&limit=`` → ``{hits: [{key, title, heading,
  chapter, snippet, url}]}``, best first.
- ``GET /api/v1/manual/pages/{chapter}/{page}`` → ``{key, title, summary,
  url, body, truncated}`` (Markdown body, capped at :data:`MAX_BODY_CHARS`).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from ovid2.manual.terminal import search as manual_search
from ovid2.web.auth.deps import require_capability
from ovid2.web.auth.roles import Capability
from ovid2.web.routes.manual_html import loaded_manual

__all__ = ["MAX_BODY_CHARS", "router"]

#: Longest page body returned (the assistant reads one page at a time).
MAX_BODY_CHARS = 8000

router = APIRouter(
    prefix="/api/v1/manual",
    tags=["manual"],
    dependencies=[Depends(require_capability(Capability.VIEW_PUBLIC))],
)

_SLUG = r"^[a-z0-9][a-z0-9-]{0,80}$"


@router.get("/search")
def manual_search_route(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(6, ge=1, le=20),
) -> dict[str, Any]:
    """Search the manual: the best-matching sections for ``q``."""
    hits = manual_search(loaded_manual(), q, limit=limit)
    return {
        "hits": [
            {
                "key": h.key,
                "title": h.title,
                "heading": h.heading,
                "chapter": h.chapter,
                "snippet": h.snippet,
                "url": f"/manual/{h.key}" + (f"#{h.anchor}" if h.anchor else ""),
            }
            for h in hits
        ]
    }


@router.get("/pages/{chapter}/{page}")
def manual_page_route(
    chapter: str = Path(..., pattern=_SLUG),
    page: str = Path(..., pattern=_SLUG),
) -> dict[str, Any]:
    """Read one manual page (Markdown body, capped)."""
    found = loaded_manual().page(f"{chapter}/{page}")
    if found is None:
        raise HTTPException(status_code=404, detail="No such manual page.")
    body = found.body
    return {
        "key": found.key,
        "title": found.title,
        "summary": found.summary,
        "url": f"/manual/{found.key}",
        "body": body[:MAX_BODY_CHARS],
        "truncated": len(body) > MAX_BODY_CHARS,
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("This module is imported by ovid2.web.app.")
