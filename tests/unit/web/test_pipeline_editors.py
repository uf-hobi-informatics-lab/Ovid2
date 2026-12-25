"""Phase-C re-homed pipeline-package editors under /pipeline-packages/*.

The package *roster* + editors (formatters / mappers / file preview)
live under ``/pipeline-packages/*``; the ``/pipelines/*`` namespace is
reserved for runnable pipeline *configs*. There is no legacy redirect
layer — the canonical editor URLs are served directly.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import pytest
import yaml

_VALID_FORMATTER = (
    "v: 1\n"
    "formatter: demographic\n"
    "adapter: source_passthrough\n"
    'sources:\n  demographic:\n    glob: "*Demographic*"\n'
    "projections:\n  PATID: patid\n"
)

_VALID_MAPPER = "v: 1\ntable: demographic\nops: []\n"


@pytest.fixture()
def pipeline_pkg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_xdg: Path) -> str:
    """Register a minimal pipeline package (ovid2_pipelines.tp_edit)."""
    root = tmp_path / "pipelines_root"
    pkg = root / "ovid2_pipelines" / "tp_edit"
    (pkg / "formatters").mkdir(parents=True)
    (pkg / "mappers").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "pipeline_settings.py").write_text(
        "mappers_type = 'pcornet_mappers'\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(root))
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]
    yield "tp_edit"
    for mod in list(sys.modules):
        if mod == "ovid2_pipelines" or mod.startswith("ovid2_pipelines."):
            del sys.modules[mod]


# --------------------------------------------------------------------------- #
# Editor pages render under /pipeline-packages/{name}/...
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_pipeline_hub_renders(web_client: object, pipeline_pkg: str) -> None:
    r = web_client.get(f"/pipeline-packages/{pipeline_pkg}")  # type: ignore[attr-defined]
    assert r.status_code == 200
    assert f'<span class="page-name is-item">{pipeline_pkg}</span>' in r.text
    assert 'href="/pipeline-packages">Packages</a>' in r.text


@pytest.mark.unit
def test_pipeline_meta_roster_renders(web_client: object, pipeline_pkg: str) -> None:
    r = web_client.get("/pipeline-packages")  # type: ignore[attr-defined]
    assert r.status_code == 200
    assert pipeline_pkg in r.text


@pytest.mark.unit
def test_formatter_and_mapper_page_are_one_page(
    web_client: object, pipeline_pkg: str, tmp_path: Path
) -> None:
    """Same parts, same buttons: only the word differs."""
    folder = tmp_path / "pipelines_root" / "ovid2_pipelines" / pipeline_pkg
    (folder / "formatters" / "demographic.yaml").write_text(_VALID_FORMATTER, encoding="utf-8")
    (folder / "mappers" / "demographic.yaml").write_text(_VALID_MAPPER, encoding="utf-8")
    for noun, source in (("formatter", "adapter: source_passthrough"), ("mapper", "ops: []")):
        url = f"/pipeline-packages/{pipeline_pkg}/{noun}s/demographic"
        r = web_client.get(url)  # type: ignore[attr-defined]
        assert r.status_code == 200, r.text
        assert f'<span class="page-name is-item">demographic {noun}</span>' in r.text
        assert f'href="/pipeline-packages/{pipeline_pkg}">{pipeline_pkg}</a>' in r.text
        assert f'href="{url}/edit"' in r.text and f'action="{url}/delete"' in r.text
        assert source in r.text.split('<pre class="code-preview">')[1]


def _start_text(page: str) -> str:
    """Return the text the form of a new formatter or mapper starts with."""
    return html.unescape(page.split('name="raw_text"')[1].split(">", 1)[1].split("</textarea>")[0])


@pytest.mark.unit
@pytest.mark.parametrize("noun", ["formatter", "mapper"])
def test_a_new_one_starts_with_a_text_that_can_be_saved(
    web_client: object, pipeline_pkg: str, noun: str
) -> None:
    """The table comes first; its text can then be saved as it is."""
    package = f"/pipeline-packages/{pipeline_pkg}"
    url = f"{package}/{noun}s/new"
    first = web_client.get(url).text  # type: ignore[attr-defined]
    assert '<option value="demographic">demographic</option>' in first
    assert 'name="raw_text"' not in first
    page = web_client.get(f"{url}?table=demographic").text  # type: ignore[attr-defined]
    text = _start_text(page)
    assert f"{'formatter' if noun == 'formatter' else 'table'}: demographic" in text
    if noun == "formatter":
        assert "PATID: patid" in text
    sent = {"table": "demographic", "raw_text": text}
    saved = web_client.post(url, data=sent, follow_redirects=False)  # type: ignore[attr-defined]
    assert saved.headers["location"] == f"{package}/{noun}s/demographic?flash=Saved."

    # The table is not offered again, and a second one never replaces the first.
    assert 'value="demographic"' not in web_client.get(url).text  # type: ignore[attr-defined]
    again = web_client.post(url, data=sent, follow_redirects=False)  # type: ignore[attr-defined]
    assert again.headers["location"].startswith(f"{url}?table=demographic&error=")
    assert "already%20has" in again.headers["location"]


@pytest.mark.unit
def test_every_table_has_a_start_text_that_can_be_saved() -> None:
    """No column name of any data model breaks the text (``ON`` is not a yes)."""
    import jsonschema

    from ovid2.cdm import get_cdm, registered_cdms
    from ovid2.web.services import formatters_svc, mappers_svc

    for cdm in registered_cdms():
        handle = get_cdm(cdm)
        for table in handle.tables():
            if not re.fullmatch(r"[a-z][a-z0-9_]*", table):
                continue
            columns = handle.load_table_columns(table)
            made = yaml.safe_load(formatters_svc.start_text(table, columns))
            jsonschema.validate(made, formatters_svc._load_schema())
            kept = [c.upper() for c in columns if re.fullmatch(r"\w+", c)]
            assert list(made["projections"]) == kept
            jsonschema.validate(
                yaml.safe_load(mappers_svc.start_text(table)), mappers_svc._load_schema()
            )


# --------------------------------------------------------------------------- #
# Save + view + delete round-trips under /pipeline-packages/{name}/...
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_formatter_create_view_delete(web_client: object, pipeline_pkg: str) -> None:
    create = web_client.post(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/formatters/new",
        data={"table": "demographic", "raw_text": _VALID_FORMATTER},
        follow_redirects=False,
    )
    assert create.status_code == 303
    page = f"/pipeline-packages/{pipeline_pkg}/formatters/demographic"
    assert create.headers["location"] == f"{page}?flash=Saved."

    view = web_client.get(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/formatters/demographic"
    )
    assert view.status_code == 200

    delete = web_client.post(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/formatters/demographic/delete",
        follow_redirects=False,
    )
    assert delete.status_code == 303
    assert delete.headers["location"].startswith(f"/pipeline-packages/{pipeline_pkg}?flash=")


@pytest.mark.unit
def test_mapper_create_view_delete(web_client: object, pipeline_pkg: str) -> None:
    create = web_client.post(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/mappers/new",
        data={"table": "demographic", "raw_text": _VALID_MAPPER},
        follow_redirects=False,
    )
    assert create.status_code == 303
    page = f"/pipeline-packages/{pipeline_pkg}/mappers/demographic"
    assert create.headers["location"] == f"{page}?flash=Saved."
    view = web_client.get(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/mappers/demographic"
    )
    assert view.status_code == 200
    delete = web_client.post(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/mappers/demographic/delete",
        follow_redirects=False,
    )
    assert delete.status_code == 303
    assert delete.headers["location"].startswith(f"/pipeline-packages/{pipeline_pkg}?flash=")


# --------------------------------------------------------------------------- #
# Canonical /pipeline-packages/* editor URLs serve directly (there is no
# legacy back-compat redirect layer).
# --------------------------------------------------------------------------- #


@pytest.mark.unit
def test_pipeline_packages_root_renders(web_client: object, pipeline_pkg: str) -> None:
    r = web_client.get("/pipeline-packages", follow_redirects=False)  # type: ignore[attr-defined]
    assert r.status_code == 200


@pytest.mark.unit
def test_pipeline_package_detail_renders(web_client: object, pipeline_pkg: str) -> None:
    r = web_client.get(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}", follow_redirects=False
    )
    assert r.status_code == 200


@pytest.mark.unit
def test_pipeline_package_file_renders(web_client: object, pipeline_pkg: str) -> None:
    r = web_client.get(  # type: ignore[attr-defined]
        f"/pipeline-packages/{pipeline_pkg}/file?relative_path=pipeline_settings.py",
        follow_redirects=False,
    )
    assert r.status_code == 200


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
