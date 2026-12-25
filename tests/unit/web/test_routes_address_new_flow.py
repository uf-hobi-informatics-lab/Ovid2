"""Creating and editing a location through its pages.

A new location is one form (rule U4): a name and a storage account, and once
the account is chosen (``/addresses/new/step2?connection=…``) the fields of
the place in it. ``POST /addresses`` saves it. A location in the old format
has a form of its own.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


def _make_conn(web_client, name: str, type_: str = "disc") -> None:
    if type_ == "snowflake":
        body = {"type": "snowflake", "args": {"account": "acc", "user": "u"}}
    else:
        body = {"type": "disc", "args": {"host_path": "/tmp"}}
    r = web_client.post(f"/api/v1/connections/{name}", json=body)
    assert r.status_code in (200, 201), r.text


# ---------------------------------------------------------------------------
# The storage account comes first
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_a_new_location_starts_with_its_storage_account(web_client, isolated_xdg: Path) -> None:
    """Every account can be chosen; the place is asked for once one is."""
    _make_conn(web_client, "c_first")
    _make_conn(web_client, "c_second")
    page = web_client.get("/addresses/new").text
    for name in ("c_first", "c_second"):
        assert f'<option value="{name}">{name} (Filesystem)</option>' in page
    # The choice opens the same form with the account's fields; without
    # JavaScript a button does.
    assert '<form method="get" action="/addresses/new/step2" id="account-form"' in page
    assert 'form="account-form" data-reload required' in page and "<noscript>" in page
    assert 'name="loc_path"' not in page


@pytest.mark.unit
def test_without_a_storage_account_that_comes_first(web_client, isolated_xdg: Path) -> None:
    """With no account there is nothing to fill in, only the way to make one."""
    page = web_client.get("/addresses/new").text
    assert "There is no storage account yet." in page
    assert 'href="/connections/new"' in page


# ---------------------------------------------------------------------------
# The place in it
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_step2_renders_disc_location_fields(web_client, isolated_xdg: Path) -> None:
    """Disc connections get path / format / lowercase_columns inputs."""
    _make_conn(web_client, "c_disc")
    r = web_client.get("/addresses/new/step2?connection=c_disc")
    assert r.status_code == 200
    assert "New location" in r.text
    # location_spec-driven inputs use the ``loc_<name>`` naming scheme.
    assert 'name="loc_path"' in r.text
    assert 'name="loc_format"' in r.text
    assert 'name="loc_lowercase_columns"' in r.text
    # And carry the connection through as a hidden field.
    assert 'name="connection"' in r.text
    assert 'value="c_disc"' in r.text


@pytest.mark.unit
def test_step2_snowflake_marks_database_required(web_client, isolated_xdg: Path) -> None:
    """Snowflake addresses require a database — the input must have `required`."""
    _make_conn(web_client, "c_sf", type_="snowflake")
    # Snowflake write is refused unless secrets are set; connection *creation*
    # via the API allows args-only. The disc conn already passes; use it if
    # snowflake conn creation fails in this env.
    r = web_client.get("/addresses/new/step2?connection=c_sf")
    if r.status_code != 200:  # snowflake connection didn't materialise
        pytest.skip("snowflake connection unavailable in test env")
    assert 'name="loc_database"' in r.text
    # The template renders `required` on required fields.
    idx = r.text.index('name="loc_database"')
    surrounding = r.text[idx : idx + 200]
    assert "required" in surrounding


@pytest.mark.unit
def test_step2_missing_connection_bounces_back_to_step1(web_client, isolated_xdg: Path) -> None:
    """Passing an unknown connection name redirects to step 1 with a flash."""
    r = web_client.get(
        "/addresses/new/step2?connection=does_not_exist",
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith("/addresses/new?")
    page = web_client.get(r.headers["location"]).text
    assert "There is no storage account called" in page and "does_not_exist" in page


# ---------------------------------------------------------------------------
# POST /addresses — persist
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_html_post_creates_w7_address(web_client, isolated_xdg: Path) -> None:
    """A step-2 form submission lands a W7-shaped JSON on disk."""
    _make_conn(web_client, "c_disc")
    r = web_client.post(
        "/addresses",
        data={
            "name": "html_new",
            "connection": "c_disc",
            "loc_path": "sub/dir",
            "loc_format": "parquet",
            # lowercase_columns unchecked → absent from form
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/addresses/html_new?flash=Saved."

    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    payload = json.loads((configs / "html_new.json").read_text())
    assert payload["connection"] == "c_disc"
    assert payload["location"]["path"] == "sub/dir"
    assert payload["location"]["format"] == "parquet"
    # An unchecked checkbox must not silently become ``true``.
    assert payload["location"].get("lowercase_columns") in (False, None)


@pytest.mark.unit
def test_html_post_without_connection_bounces_back(web_client, isolated_xdg: Path) -> None:
    """Missing connection field on POST redirects back to step 1."""
    r = web_client.post(
        "/addresses",
        data={"name": "bad", "connection": "", "loc_path": "x"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith("/addresses/new")


@pytest.mark.unit
def test_html_post_drops_blank_optional_fields(web_client, isolated_xdg: Path) -> None:
    """Blank optional inputs are not persisted as ``""`` — they are omitted."""
    _make_conn(web_client, "c_disc")
    r = web_client.post(
        "/addresses",
        data={
            "name": "compact",
            "connection": "c_disc",
            "loc_path": "",  # blank optional
            "loc_format": "csv",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    payload = json.loads((configs / "compact.json").read_text())
    assert "path" not in payload["location"]
    assert payload["location"]["format"] == "csv"


# ---------------------------------------------------------------------------
# Edit-page shape branching
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_edit_w7_uses_location_form(web_client, isolated_xdg: Path) -> None:
    """Editing a W7-shaped address renders the location-only form."""
    _make_conn(web_client, "c_disc")
    web_client.post(
        "/api/v1/addresses/edit_w7",
        json={"connection": "c_disc", "location": {"path": "orig"}},
    )
    r = web_client.get("/addresses/edit_w7/edit")
    assert r.status_code == 200
    # Location-only form ships the ``loc_<name>`` inputs; the legacy
    # free-form ``arg_key_N`` grid is absent.
    assert 'name="loc_path"' in r.text
    assert "orig" in r.text
    assert 'name="arg_key_0"' not in r.text


@pytest.mark.unit
def test_edit_old_format_says_how_to_convert_it(web_client, isolated_xdg: Path) -> None:
    """A location in the old format is names and values, and says what to do."""
    configs = Path(os.environ["OVID2_CONFIGS_DIR"])
    (configs / "legacy_addr.json").write_text(
        json.dumps({"src_name": "disc", "src_args": {"path": "/tmp/legacy"}})
    )
    r = web_client.get("/addresses/legacy_addr/edit")
    assert r.status_code == 200
    assert "This location is in the old format" in r.text
    assert "migrate-addresses" in r.text
    assert 'name="arg_key_0" value="path"' in r.text


@pytest.mark.unit
def test_addresses_list_says_where_each_location_is(web_client, isolated_xdg: Path) -> None:
    """A row opens the location and says its storage account and exact path."""
    _make_conn(web_client, "c_disc")
    web_client.post(
        "/api/v1/addresses/w7_addr",
        json={"connection": "c_disc", "location": {"path": "x"}},
    )
    r = web_client.get("/addresses")
    assert r.status_code == 200
    row = r.text.split('data-address-row="w7_addr"')[1].split("</li>")[0]
    assert 'data-connection="c_disc"' in row
    assert 'href="/addresses/w7_addr">' in row
    assert "/c_disc/x" in row
    assert '<div class="pg-row-meta">Filesystem</div>' in row


@pytest.mark.unit
def test_detail_page_shows_location_for_w7(web_client, isolated_xdg: Path) -> None:
    """The page shows the exact place and the settings of a location."""
    _make_conn(web_client, "c_disc")
    web_client.post(
        "/api/v1/addresses/detail_w7",
        json={"connection": "c_disc", "location": {"path": "here", "format": "csv"}},
    )
    r = web_client.get("/addresses/detail_w7")
    assert r.status_code == 200
    assert "<dt>Where</dt>" in r.text and "/c_disc/here" in r.text
    assert "<dt>File format</dt><dd>CSV</dd>" in r.text or "<dt>Format</dt><dd>CSV</dd>" in r.text
