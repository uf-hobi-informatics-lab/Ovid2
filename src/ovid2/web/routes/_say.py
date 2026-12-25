"""Where a sent form goes, and what the page there says (UI rule U4).

Every page tells what the last action did in one place: below its title row
(``page.notices`` in ``templates/_page.html``). The words travel in the
address: ``?flash=`` when it worked, ``?error=`` when it did not.
``static/menus.js`` takes them out of the address bar again, so a reload or a
bookmark does not repeat them.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import RedirectResponse


def go_to(url: str, *, flash: str = "", error: object = "") -> RedirectResponse:
    """Return a 303 redirect to a page that says how the action went.

    Args:
        url: The page to open; it may have a query of its own.
        flash: What was done (*Saved.*).
        error: Why it was not done; an exception is said in its own words.

    Returns:
        The redirect. With neither ``flash`` nor ``error`` the page there
        speaks for itself.
    """
    key, text = ("error", str(error)) if error else ("flash", flash)
    if text:
        url += f"{'&' if '?' in url else '?'}{key}={quote(text)}"
    return RedirectResponse(url=url, status_code=303)


def not_here(kind: str, name: str) -> HTTPException:
    """Return the 404 of an item that does not exist, to be raised.

    Args:
        kind: What it would be, as the pages call it (*storage account*).
        name: The name that was asked for.
    """
    return HTTPException(status_code=404, detail=f"There is no {kind} called '{name}'.")
