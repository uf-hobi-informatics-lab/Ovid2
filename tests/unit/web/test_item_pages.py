"""The pages of one item: title row, flow, facts, sections (rule U4)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture()
def clinic(web_client: Any, tmp_path: Path) -> Any:
    """A client with a storage account, a location, an engine and a pipeline."""
    for path, body in (
        ("/connections/files", {"type": "disc", "args": {"host_path": str(tmp_path)}}),
        ("/addresses/raw", {"connection": "files", "location": {"path": "raw"}}),
        ("/addresses/cdm", {"connection": "files", "location": {"path": "cdm"}}),
        (
            "/engines/loader",
            {
                "type": "databricks_spark",
                "args": {"workspace_url": "https://dbx.example.org"},
                "secrets": {"token": "VERY-SECRET"},
            },
        ),
        (
            "/llms/helper",
            {
                "provider": "openai_compatible",
                "role": "general",
                "args": {"base_url": "https://llm.example.org/v1", "model": "demo"},
                "secrets": {"api_key": "VERY-SECRET"},
            },
        ),
        (
            "/pipelines/nightly",
            {
                "pipeline": "example_pcornet",
                "input_address": "raw",
                "output_address": "cdm",
                "engine": "loader",
            },
        ),
    ):
        answer = web_client.post(f"/api/v1{path}", json=body)
        if answer.status_code in (404, 405):
            answer = web_client.put(f"/api/v1{path}", json=body)
        assert answer.status_code in (200, 201), (path, answer.text)
    return web_client


def _parts(html: str) -> list[str]:
    """Return the parts of an item page in the order they are on it."""
    found = re.findall(
        r'<div class="(page-header|pg-flow)"|<dl class="(pg-facts)"|<section class="card (pg-section)"',
        html,
    )
    order = [next(filter(None, groups)) for groups in found]
    return list(dict.fromkeys(order))


@pytest.mark.parametrize(
    ("url", "name", "parent"),
    [
        ("/connections/files", "files", "Storage"),
        ("/addresses/raw", "raw", "Locations"),
        ("/engines/loader", "loader", "Engines"),
        ("/llms/helper", "helper", "LLMs"),
        ("/pipelines/nightly", "nightly", "Pipelines"),
        ("/pipeline-packages/example_pcornet", "example_pcornet", "Packages"),
        ("/cdms/pcornet_7_0", "pcornet_7_0", "CDMs"),
        ("/packs/pcornet_7_0", "PCORnet CDM v7.0", "Domain packs"),
        ("/workspaces/default", "Default", "Workspaces"),
    ],
)
def test_an_item_page_has_its_parts_in_order(clinic: Any, url: str, name: str, parent: str) -> None:
    """Its list and its name, then the flow if it has one, facts, sections."""
    answer = clinic.get(url)
    assert answer.status_code == 200, answer.text
    html = answer.text
    title = html.split("<h1>")[1].split("</h1>")[0]
    assert f">{parent}</a>" in title
    assert f'<span class="page-name is-item">{name}</span>' in title
    flow = ["pg-flow"] if url.startswith("/pipelines/") else []
    assert _parts(html) == ["page-header", *flow, "pg-facts", "pg-section"]
    assert "VERY-SECRET" not in html


@pytest.mark.parametrize(
    ("url", "uses"),
    [
        ("/connections/files", "/addresses/raw"),
        ("/addresses/raw", "/pipelines/nightly"),
        ("/engines/loader", "/pipelines/nightly"),
        ("/pipeline-packages/example_pcornet", "/pipelines/nightly"),
    ],
)
def test_an_item_page_names_what_uses_it(clinic: Any, url: str, uses: str) -> None:
    """What would break if the item went away is one click away."""
    lines = re.findall(r'<li class="pg-line".*?</li>', clinic.get(url).text, re.S)
    assert any(f'<a href="{uses}">' in line for line in lines), lines


@pytest.mark.parametrize("url", ["/engines/loader", "/llms/helper"])
def test_an_item_page_names_a_secret_and_never_shows_it(clinic: Any, url: str) -> None:
    html = clinic.get(url).text
    assert "<dd>Set, not shown</dd>" in html
    assert "VERY-SECRET" not in html


def test_a_missing_location_says_so(web_client: Any) -> None:
    html = web_client.get("/addresses/nowhere").text
    assert "There is no location with this name." in html
    assert "/edit" not in html.split('<div class="page-header">')[1].split("</section>")[0]


def test_an_image_build_shows_how_it_ended(web_client: Any) -> None:
    """Reached from the Setup wizard; ``Refresh`` only while it runs."""
    from ovid2.web import db
    from ovid2.web.services import install_svc

    install_svc._ensure_image_builds_schema()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO web_image_builds (build_id, submitted_at, submitted_by, tag, context,"
            " dockerfile, status, started_at, ended_at, exit_code, error)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "b1",
                "2026-12-01T10:00:00Z",
                "alex",
                "demo:latest",
                "/srv/demo",
                "/srv/demo/Dockerfile",
                "failed",
                "2026-12-01T10:00:00Z",
                "2026-12-01T10:03:12Z",
                1,
                "docker build ended with exit code 1",
            ),
        )
        conn.commit()
    log = install_svc.image_build_log_path("b1")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("step 1 <done>\n", encoding="utf-8")
    html = web_client.get("/install/image/builds/b1").text
    assert _parts(html) == ["page-header", "pg-facts", "pg-section"]
    assert '<span class="page-name is-item">demo:latest</span>' in html
    assert ">Failed</span>" in html and "docker build ended with exit code 1" in html
    assert "3 min 12 s" in html and "step 1 &lt;done&gt;" in html
    assert "Refresh" not in html
