"""What a person sees when something does not work (UI rule U4).

Scripts, agents and the command line get JSON from every route, as before. A
browser that asked for a page gets one of the panel's pages instead:

- a button that was refused brings the person back to the page it is on, with
  the reason in the message line (:func:`ovid2.web.routes._say.go_to`);
- an address with nothing behind it, or one the role does not allow, shows
  ``templates/error.html`` with the same status code.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.routing import Match

from ovid2.web.auth import deps
from ovid2.web.auth.middleware import is_pending_or_disabled
from ovid2.web.routes._say import go_to
from ovid2.web.templating import templates
from ovid2.web.words import label

#: Addresses of scripts and files, and the pages in front of the sign-in.
_NOT_PAGES: tuple[str, ...] = (
    "/api/",
    "/partials/",
    "/static/",
    "/branding/",
    "/auth/",
    "/login",
    "/logout",
)

#: Title of the page, by status code.
_TITLES: dict[int, str] = {403: "Not allowed", 404: "Not found", 405: "Not found"}

#: Refusals that carry no words of their own, in plain words.
_PLAIN: dict[str, str] = {
    "Not Found": "There is no page at this address.",
    "Method Not Allowed": "There is no page at this address.",
    "Forbidden": "Your role does not allow this. An administrator can give you another one.",
    "Unauthorized": "Sign in first.",
    "Invalid or missing CSRF token.": "The page was open for too long. Press the button again.",
    "workspace_not_found": "There is no such workspace, or you are not one of its members.",
}


def _wants_page(request: Request) -> bool:
    """Return whether a signed-in person is waiting for a page.

    A script that sends a request says so (``X-Requested-With`` or HTMX's
    header) or does not ask for HTML. Somebody who is not signed in, or whose
    account is not active, never gets a page with the menu.
    """
    headers = request.headers
    if (
        "text/html" not in headers.get("accept", "")
        or "x-requested-with" in headers
        or "hx-request" in headers
        or request.url.path.startswith(_NOT_PAGES)
    ):
        return False
    try:
        person = deps.current_user(request)
    except HTTPException:
        return False
    return person is not None and not is_pending_or_disabled(person)


def _is_page(request: Request, path: str) -> bool:
    """Return whether ``path`` can be opened in this panel."""
    scope = {"type": "http", "path": path, "method": "GET", "root_path": "", "headers": []}
    return any(route.matches(scope)[0] is Match.FULL for route in request.app.router.routes)


def _page_before(request: Request) -> str | None:
    """Return the page of this panel that the button is on.

    The result of a test is drawn at the address of the button
    (``/engines/x/test``); its page is the one above (``/engines/x``).
    """
    before = urlsplit(request.headers.get("referer", ""))
    if before.netloc != request.headers.get("host"):
        return None
    path = before.path
    while "/" in path[1:] and not _is_page(request, path):
        path = path.rsplit("/", 1)[0]
    if path.startswith("//") or not _is_page(request, path):
        return None
    query = [
        (key, value)
        for key, value in parse_qsl(before.query, keep_blank_values=True)
        if key not in ("flash", "error")
    ]
    return f"{path}?{urlencode(query)}" if query else path


def _answer(request: Request, status_code: int, text: str) -> Response:
    """Return the page that tells a person why their click did not work."""
    text = _PLAIN.get(text, text)
    back = _page_before(request) if request.method == "POST" else None
    if back:
        return go_to(back, error=text)
    return templates.TemplateResponse(
        request,
        "error.html",
        {"title": _TITLES.get(status_code, "This did not work"), "text": text},
        status_code=status_code,
    )


async def _on_refusal(request: Request, exc: Exception) -> Response:
    """Answer an ``HTTPException``: a page for a person, JSON for the rest."""
    assert isinstance(exc, StarletteHTTPException)
    if isinstance(exc.detail, str) and _wants_page(request):
        return _answer(request, exc.status_code, exc.detail)
    return await http_exception_handler(request, exc)


async def _on_bad_form(request: Request, exc: Exception) -> Response:
    """Answer a form with a field that is missing or not valid."""
    assert isinstance(exc, RequestValidationError)
    if _wants_page(request):
        names = dict.fromkeys(label(e["loc"][-1]) for e in exc.errors() if e.get("loc"))
        return _answer(request, 422, f"Missing or not valid: {', '.join(names)}.")
    return await request_validation_exception_handler(request, exc)


def install(app: FastAPI) -> None:
    """Let ``app`` answer a browser with pages when something does not work."""
    app.add_exception_handler(StarletteHTTPException, _on_refusal)
    app.add_exception_handler(RequestValidationError, _on_bad_form)
