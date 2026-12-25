"""One place for what the last action said, and pages for what does not work (rule U4)."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from ovid2.web.auth.roles import Role
from ovid2.web.routes._say import go_to, not_here
from tests.unit.web.test_auth_middleware import _cookie_for_role, _enable_auth

pytestmark = pytest.mark.unit

_BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


def _said(page: str) -> list[tuple[str, str]]:
    """Return what the page says about the last action, as (kind, words)."""
    lines = re.findall(r'<p class="flash (ok|error)[^"]*"[^>]*data-action-said>(.*?)</p>', page)
    return [(kind, html.unescape(text)) for kind, text in lines]


@pytest.mark.parametrize(
    ("url", "words", "expected"),
    [
        ("/pipelines", {"flash": "Saved."}, "/pipelines?flash=Saved."),
        ("/engines/x?tab=1", {"error": "a & b"}, "/engines/x?tab=1&error=a%20%26%20b"),
        ("/llms", {"error": ValueError("No such model.")}, "/llms?error=No%20such%20model."),
        ("/llms", {}, "/llms"),
    ],
)
def test_go_to_carries_the_words(url: str, words: dict[str, Any], expected: str) -> None:
    answer = go_to(url, **words)
    assert (answer.status_code, answer.headers["location"]) == (303, expected)


def test_not_here_names_the_item() -> None:
    refusal = not_here("storage account", "raw")
    assert (refusal.status_code, refusal.detail) == (
        404,
        "There is no storage account called 'raw'.",
    )


@pytest.mark.parametrize(
    "path",
    ["/pipelines", "/storage", "/engines", "/llms", "/secrets", "/workflows", "/users", "/cdms"],
)
def test_every_page_says_it_below_its_title(web_client: Any, path: str) -> None:
    page = web_client.get(f"{path}?flash=Deleted+<b>old</b>.").text
    assert _said(page) == [("ok", "Deleted <b>old</b>.")]
    assert page.index('class="page-header"') < page.index("data-action-said")
    # The line of the scripts is always there, empty until one speaks.
    assert page.count("data-action-flash") == 1
    assert _said(web_client.get(f"{path}?error=No.").text) == [("error", "No.")]
    assert _said(web_client.get(path).text) == []


def test_deleting_says_so_on_the_list(web_client: Any) -> None:
    body = {"type": "duckdb", "args": {}}
    assert web_client.post("/api/v1/engines/small", json=body).status_code in (200, 201)
    page = web_client.post("/engines/small/delete").text
    assert _said(page) == [("ok", "Deleted small.")]


@pytest.mark.parametrize(
    ("path", "title", "words"),
    [
        ("/pipelines/nothing", "Not found", "There is no pipeline called 'nothing'."),
        ("/connections/nothing", "Not found", "There is no storage account called 'nothing'."),
        ("/no/such/page", "Not found", "There is no page at this address."),
    ],
)
def test_a_missing_page_is_a_page(web_client: Any, path: str, title: str, words: str) -> None:
    answer = web_client.get(path, headers=_BROWSER)
    assert answer.status_code == 404
    assert answer.text.count("<h1") == 1
    assert f">{title}</span>" in answer.text and f">{words}</p>" in html.unescape(answer.text)
    assert 'id="site-nav"' in answer.text
    # Scripts, agents and the command line keep their JSON.
    assert "detail" in web_client.get(path).json()
    script = {**_BROWSER, "x-requested-with": "fetch"}
    assert "detail" in web_client.get(path, headers=script).json()


def test_the_api_always_answers_with_json(web_client: Any) -> None:
    answer = web_client.get("/api/v1/pipelines/nothing", headers=_BROWSER)
    assert answer.status_code == 404 and "detail" in answer.json()


def _refused(web_client: Any, referer: str) -> Any:
    return web_client.post(
        "/pipelines/nothing/delete",
        headers={**_BROWSER, "referer": referer},
        follow_redirects=False,
    )


def test_a_refused_button_goes_back_with_the_reason(web_client: Any) -> None:
    answer = _refused(web_client, "http://testserver/pipelines?q=night&flash=Saved.")
    assert answer.status_code == 303
    target = urlsplit(answer.headers["location"])
    asked = parse_qs(target.query)
    assert target.path == "/pipelines" and asked["q"] == ["night"]
    assert "flash" not in asked and "nothing" in asked["error"][0]


def test_the_page_of_a_test_result_is_the_item(web_client: Any) -> None:
    body = {"type": "duckdb", "args": {}}
    assert web_client.post("/api/v1/engines/small", json=body).status_code in (200, 201)
    answer = _refused(web_client, "http://testserver/engines/small/test")
    assert urlsplit(answer.headers["location"]).path == "/engines/small"


@pytest.mark.parametrize("referer", ["", "https://evil.example.org/pipelines"])
def test_a_refused_button_without_a_page_of_ours(web_client: Any, referer: str) -> None:
    answer = _refused(web_client, referer)
    assert answer.status_code == 400
    assert "This did not work" in answer.text


def test_a_refused_button_never_leaves_the_panel(web_client: Any) -> None:
    answer = _refused(web_client, "http://testserver//evil.example.org")
    assert answer.headers["location"].startswith("/?error=")


def test_a_form_with_a_field_missing_goes_back(web_client: Any) -> None:
    answer = web_client.post(
        "/workspaces/switch",
        data={},
        headers={**_BROWSER, "referer": "http://testserver/pipelines"},
        follow_redirects=False,
    )
    target = urlsplit(answer.headers["location"])
    assert (answer.status_code, target.path) == (303, "/pipelines")
    assert parse_qs(target.query)["error"] == ["Missing or not valid: Workspace ID."]


def test_who_is_not_signed_in_sees_no_menu(
    web_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_auth(monkeypatch, enabled=True)
    answer = web_client.post("/pipelines/nothing/delete", headers=_BROWSER)
    assert answer.status_code in (401, 403)
    assert answer.headers["content-type"] == "application/json"


def test_a_page_the_role_does_not_allow(web_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_auth(monkeypatch, enabled=True)
    web_client.cookies.set("ovid2_session", _cookie_for_role(Role.VIEWER, "viewer"))
    answer = web_client.get("/users", headers=_BROWSER)
    assert answer.status_code == 403
    assert ">Not allowed</span>" in answer.text
    assert "Your role does not allow this." in answer.text
