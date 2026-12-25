"""Phase 1 — storage-account & warehouse presentation tests.

The web panel consolidates the pre-existing Connections, Engines, and
Addresses resources into two user-facing concepts:

- **Storage accounts** (``/storage``) — backed by connection configs.
- **Engines** (``/engines``; ``/warehouses`` redirects) — backed by engine configs.

The underlying on-disk model (connections / engines / addresses JSON,
drivers, stagers) is unchanged; only presentation is consolidated.
Legacy URLs redirect to the new canonical pages.
"""

from __future__ import annotations

import pytest


@pytest.mark.unit
def test_storage_page_renders(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/storage")
    assert r.status_code == 200
    # The page is called what the menu calls it; the accounts are its first tab.
    assert '<span class="page-name">Storage</span>' in r.text
    assert 'class="page-tab" aria-current="page">Storage accounts<' in r.text
    # The create link still targets the connection CRUD.
    assert "/connections/new" in r.text


def _row(html: str, hook: str) -> str:
    """Return the list row that carries ``hook``."""
    rows = [r for r in html.split("<li ")[1:] if hook in r.split(">", 1)[0]]
    assert len(rows) == 1, hook
    return rows[0].split("</li>")[0]


@pytest.mark.unit
def test_storage_page_is_a_list_of_rows(web_client, isolated_xdg) -> None:  # type: ignore[no-untyped-def]
    """A row says the name, where the account is, what it is, and holds its actions."""
    conndir = isolated_xdg / "config" / "ovid2" / "connections"
    conndir.mkdir(parents=True, exist_ok=True)
    (conndir / "st_disc.json").write_text(
        '{"type": "disc", "args": {"host_path": "/tmp", "container_path": "/data", "mount_mode": "rw"}}',
        encoding="utf-8",
    )
    html = web_client.get("/storage").text
    assert "1 storage account<" in html
    row = _row(html, 'data-connection-row="st_disc"')
    assert 'data-ctype="disc"' in row
    assert 'href="/connections/st_disc">st_disc</a>' in row
    assert '<div class="pg-row-sub">/tmp</div>' in row
    assert '<div class="pg-row-meta">Filesystem</div>' in row
    # The hooks of the Test script (card_tests.js): the button, and the place
    # in the row that says the answer.
    assert 'data-test-cell="st_disc"' in row
    assert 'data-test-connection="st_disc"' in row
    assert 'data-test-all="connections"' in html
    assert "/static/card_tests.js" in html


@pytest.mark.unit
def test_storage_page_offers_to_browse_only_who_may_see_the_data(  # type: ignore[no-untyped-def]
    web_client, isolated_xdg
) -> None:
    conndir = isolated_xdg / "config" / "ovid2" / "connections"
    conndir.mkdir(parents=True, exist_ok=True)
    (conndir / "st_disc.json").write_text(
        '{"type": "disc", "args": {"host_path": "/tmp"}}', encoding="utf-8"
    )
    # Without sign-in the visitor is an operator, who may.
    row = _row(web_client.get("/storage").text, 'data-connection-row="st_disc"')
    assert 'href="/dataspace/st_disc"' in row


@pytest.mark.unit
def test_storage_page_empty_state(web_client, isolated_xdg) -> None:  # type: ignore[no-untyped-def]
    html = web_client.get("/storage").text
    assert "pg-empty" in html
    assert "No storage accounts yet" in html


@pytest.mark.unit
def test_engines_page_renders(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/engines")
    assert r.status_code == 200
    assert "Engines" in r.text
    assert "/engines/new" in r.text


@pytest.mark.unit
def test_engines_page_is_a_list_of_rows(web_client, isolated_xdg) -> None:  # type: ignore[no-untyped-def]
    """A row says what is set on the engine and what it is."""
    r = web_client.post(
        "/api/v1/engines/wh_box",
        json={"type": "pyspark", "args": {"spark.executor.memory": "8g"}, "secrets": {}},
    )
    assert r.status_code == 201
    html = web_client.get("/engines").text
    row = _row(html, 'data-engine-row="wh_box"')
    assert 'data-etype="pyspark"' in row
    assert 'href="/engines/wh_box">wh_box</a>' in row
    assert '<div class="pg-row-sub">Executors 8g</div>' in row
    assert '<div class="pg-row-meta">PySpark</div>' in row
    assert 'data-test-cell="wh_box"' in row
    assert 'data-test-engine="wh_box"' in row
    assert 'data-test-all="engines"' in html


@pytest.mark.unit
def test_connections_redirects_to_storage(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/connections", follow_redirects=False)
    assert r.status_code in (307, 308)
    assert r.headers["location"] == "/storage"


@pytest.mark.unit
def test_warehouses_redirects_to_engines(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/warehouses", follow_redirects=False)
    assert r.status_code in (307, 308)
    assert r.headers["location"] == "/engines"


@pytest.mark.unit
def test_addresses_is_the_storage_locations_tab(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/addresses", follow_redirects=False)
    assert r.status_code == 200
    assert 'class="page-tabs"' in r.text and "Locations" in r.text


@pytest.mark.unit
def test_pipelines_page_renders(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/pipelines")
    assert r.status_code == 200
    assert "Pipelines" in r.text
    assert "/pipelines/new" in r.text


@pytest.mark.unit
def test_routes_redirects_to_pipelines(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/routes", follow_redirects=False)
    assert r.status_code in (307, 308)
    assert r.headers["location"] == "/pipelines"


@pytest.mark.unit
def test_nav_shows_pipelines_not_routes(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/")
    assert r.status_code == 200
    body = r.text
    assert ">Pipelines<" in body
    assert ">Routes<" not in body


@pytest.mark.unit
def test_nav_drops_connections_engines_addresses(web_client) -> None:  # type: ignore[no-untyped-def]
    """The drawer nav shows the consolidated concepts, not the old three."""
    r = web_client.get("/")
    assert r.status_code == 200
    body = r.text
    assert '<span class="nav-label">Storage</span>' in body
    assert '<span class="nav-label">Engines</span>' in body
    # The old nav labels are gone.
    assert ">Connections<" not in body
    assert ">Warehouses<" not in body
    assert ">Addresses<" not in body


@pytest.mark.unit
def test_engine_new_form_relabelled(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/engines/new?type=snowpark")
    assert r.status_code == 200
    assert "New engine" in r.text
    # The type is chosen first; its fields follow on the same page.
    assert '<option value="snowpark" selected>Snowpark</option>' in r.text
    assert 'name="arg_warehouse"' in r.text


@pytest.mark.unit
def test_storage_new_form_relabelled(web_client) -> None:  # type: ignore[no-untyped-def]
    r = web_client.get("/connections/new?type=s3")
    assert r.status_code == 200
    assert "New storage account" in r.text
    assert '<option value="s3" selected>Amazon S3</option>' in r.text
    assert 'name="arg_bucket_default"' in r.text
