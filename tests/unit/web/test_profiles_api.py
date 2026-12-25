"""``/api/v1/settings/profiles`` and the ``/settings/profiles`` page."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

_JSON = {"Content-Type": "application/json"}
_BASE = "/api/v1/settings/profiles"


@pytest.fixture()
def client(web_client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    for var in ("OVID2_PROFILES_DIR", "OVID2_LLMS_DIR", "OVID2_WEB_BIND", "OVID2_MCP_BIND"):
        monkeypatch.delenv(var, raising=False)
    return web_client


def _doc(**sections: Any) -> dict[str, Any]:
    return {"ovid2_profile": 1, **sections}


_ENGINE = {"workspaces": {"default": {"engines": {"quack": {"type": "duckdb"}}}}}


def test_capture_then_preview_is_empty(client: Any) -> None:
    captured = client.post(f"{_BASE}/base:capture", json={"description": "as found"})
    assert captured.status_code == 200, captured.text
    assert captured.json()["valid"] is True
    listing = client.get(_BASE).json()
    assert [p["name"] for p in listing["profiles"]] == ["base"]
    assert listing["active"] is None
    preview = client.post(f"{_BASE}/base:preview", json={}).json()
    assert preview["changes"] == [] and preview["blocked"] is False


def test_save_preview_apply_and_stale_preview(client: Any, isolated_xdg: Path) -> None:
    saved = client.put(f"{_BASE}/lab", json={"doc": _doc(name="lab", **_ENGINE)})
    assert saved.status_code == 200, saved.text
    assert "quack" in saved.json()["yaml"]
    preview = client.post(f"{_BASE}/lab:preview", json={}).json()
    assert [c["path"] for c in preview["changes"]] == ["workspaces.default.engines.quack"]

    stale = client.post(f"{_BASE}/lab:apply", json={"sha": "0" * 64})
    assert stale.status_code == 409
    assert not (isolated_xdg / "config" / "ovid2" / "engines" / "quack.json").exists()

    applied = client.post(f"{_BASE}/lab:apply", json={"sha": preview["sha"]})
    assert applied.status_code == 200, applied.text
    assert applied.json()["written"] == ["engine default/quack"]
    assert (isolated_xdg / "config" / "ovid2" / "engines" / "quack.json").is_file()
    listing = client.get(_BASE).json()
    assert listing["active"] == "lab" and listing["modified_since_applied"] is False
    assert any(p["automatic"] for p in listing["profiles"])  # the snapshot


def test_the_panel_never_writes_runtime_settings(client: Any, isolated_xdg: Path) -> None:
    doc = _doc(runtime={"web": {"max_parallel_jobs": 7}}, **_ENGINE)
    client.put(f"{_BASE}/rt", json={"doc": doc})
    preview = client.post(f"{_BASE}/rt:preview", json={}).json()
    assert [c["path"] for c in preview["runtime_pending"]] == ["runtime.web.max_parallel_jobs"]
    assert all(c["section"] != "runtime" for c in preview["changes"])
    applied = client.post(f"{_BASE}/rt:apply", json={"sha": preview["sha"]})
    assert applied.status_code == 200, applied.text
    assert not (isolated_xdg / "config" / "ovid2" / "web.env").exists()


def test_findings_block_an_apply(client: Any) -> None:
    typo = client.post(f"{_BASE}:validate", json={"yaml": "ovid2_profile: 1\nsetings: {}\n"})
    assert typo.json()["valid"] is False
    bad = _doc(
        workspaces={
            "default": {"connections": {"lake": {"type": "s3", "args": {}, "secret_ref": "nope"}}}
        }
    )
    client.put(f"{_BASE}/bad", json={"doc": bad})
    preview = client.post(f"{_BASE}/bad:preview", json={}).json()
    assert preview["blocked"] is True
    refused = client.post(f"{_BASE}/bad:apply", json={"sha": preview["sha"]})
    assert refused.status_code == 400
    assert refused.json()["detail"]["applied"] is False


def test_yaml_save_keeps_the_text_and_rejects_non_mappings(client: Any) -> None:
    text = "# my lab\novid2_profile: 1\nname: y\n"
    saved = client.put(f"{_BASE}/y", json={"yaml": text})
    assert saved.status_code == 200
    assert client.get(f"{_BASE}/y").json()["yaml"] == text
    assert client.put(f"{_BASE}/y", json={"yaml": "- a\n- b\n"}).status_code == 400
    assert client.put(f"{_BASE}/y", json={}).status_code == 400
    assert client.put(f"{_BASE}/bad name", json={"yaml": text}).status_code == 400


def test_delete_is_approval_gated_and_missing_is_404(client: Any) -> None:
    client.put(f"{_BASE}/gone", json={"doc": _doc()})
    gated = client.delete(f"{_BASE}/gone")
    assert gated.status_code == 202
    assert gated.json()["detail"]["action"] == "settings.profile.delete"
    assert client.get(f"{_BASE}/gone").status_code == 200  # still there
    assert client.get(f"{_BASE}/nope").status_code == 404
    assert client.post(f"{_BASE}/nope:preview", json={}).status_code == 404


def test_writes_need_a_json_content_type(client: Any) -> None:
    plain = client.post(f"{_BASE}/x:capture", content="{}", headers={"Content-Type": "text/plain"})
    assert plain.status_code in {400, 415, 422}


def test_schema_and_page(client: Any) -> None:
    schema = client.get(f"{_BASE}/schema").json()
    assert schema["properties"]["ovid2_profile"] == {"const": 1}
    current = client.get(f"{_BASE}/current").json()
    assert current["doc"]["ovid2_profile"] == 1


def test_the_list_names_the_active_profile_and_opens_one(client: Any) -> None:
    page = client.get("/settings/profiles")
    assert page.status_code == 200
    assert "No profiles yet" in page.text and 'data-dialog-open="save-current"' in page.text

    client.put(f"{_BASE}/lab", json={"doc": _doc(description="The lab server", **_ENGINE)})
    client.put(f"{_BASE}/spare", json={"doc": _doc()})
    sha = client.post(f"{_BASE}/lab:preview", json={}).json()["sha"]
    assert client.post(f"{_BASE}/lab:apply", json={"sha": sha}).status_code == 200
    page = client.get("/settings/profiles")
    assert 'href="/settings/profiles?name=lab"' in page.text and "The lab server" in page.text
    assert ">Active</span>" in page.text and "Applied today" in page.text
    # The active profile cannot be deleted; the others can.
    assert 'data-api-delete="/settings/profiles/lab"' not in page.text
    assert 'data-api-delete="/settings/profiles/spare"' in page.text


def test_the_form_of_one_profile(client: Any) -> None:
    client.put(f"{_BASE}/lab", json={"doc": _doc(**_ENGINE)})
    page = client.get("/settings/profiles?name=lab")
    assert page.status_code == 200
    assert 'data-name="lab"' in page.text and "settings_profiles.js" in page.text
    data = page.text.split('id="sp-choices">', 1)[1].split("</script>", 1)[0]
    lists = json.loads(data)
    assert ["duckdb", "DuckDB"] in lists["choices"]["engine_types"]
    assert lists["labels"]["idle_ttl_minutes"] == "Idle lifetime (minutes)"
    assert client.get("/settings/profiles?name=nope").status_code == 404
