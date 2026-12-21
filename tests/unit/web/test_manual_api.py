"""``/api/v1/manual``: Agent Ovid's read-only view of the Ovid2 Manual."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ovid2.web import db as web_db
from ovid2.web.app import create_app
from ovid2.web.routes.manual_api import MAX_BODY_CHARS
from ovid2.web.services import settings_svc


@pytest.fixture()
def client(isolated_xdg: Path) -> Iterator[TestClient]:
    web_db.ensure_schema()
    settings_svc.invalidate_cache()
    c = TestClient(create_app())
    try:
        yield c
    finally:
        c.close()
        settings_svc.invalidate_cache()


def test_search_finds_concept_pages(client: TestClient) -> None:
    r = client.get("/api/v1/manual/search", params={"q": "storage address"})
    assert r.status_code == 200, r.text
    hits = r.json()["hits"]
    assert hits and all(h["url"].startswith("/manual/") for h in hits)
    assert any(h["key"].startswith("02-concepts/") for h in hits)


def test_search_bounds_its_inputs(client: TestClient) -> None:
    assert client.get("/api/v1/manual/search", params={"q": ""}).status_code == 422
    assert client.get("/api/v1/manual/search", params={"q": "x", "limit": 99}).status_code == 422


def test_page_reads_one_page_capped(client: TestClient) -> None:
    r = client.get("/api/v1/manual/pages/02-concepts/storage")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["key"] == "02-concepts/storage" and body["title"]
    assert body["url"] == "/manual/02-concepts/storage"
    assert len(body["body"]) <= MAX_BODY_CHARS


def test_page_refuses_unknown_and_odd_keys(client: TestClient) -> None:
    assert client.get("/api/v1/manual/pages/02-concepts/nope").status_code == 404
    assert client.get("/api/v1/manual/pages/02-concepts/..%2Fsecrets").status_code in (404, 422)
    assert client.get("/api/v1/manual/pages/Bad_Chapter/x").status_code == 422
