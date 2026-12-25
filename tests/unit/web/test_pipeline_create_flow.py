"""New-pipeline create flow — simplified form + scaffold-then-create.

Exercises ``GET /pipelines/new`` (the redesigned create form) and
``POST /pipelines`` (which scaffolds an ETL package named after the
pipeline, resolves the browsed storage accounts into addresses, and
writes the config binding ``pipeline == name``). Also covers the
``watch`` trigger now exposed on the edit form and the specific-batch
manual run.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture()
def temp_pipelines_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the scaffolder at a throwaway pipelines directory.

    Also add that directory to the ``ovid2_pipelines`` namespace
    ``__path__`` so ``pipelines_meta_svc.discover_pipelines()`` (which
    ``pipelines_svc._validate_write`` consults) sees freshly-scaffolded
    packages — mirroring production, where the scaffolder writes into a
    directory already on the namespace path.
    """
    import importlib

    root = tmp_path / "pipelines_out"
    root.mkdir()
    monkeypatch.setattr("ovid2.tools.new_pipeline._pipelines_root", lambda: root)
    pkg = importlib.import_module("ovid2_pipelines")
    original = list(pkg.__path__)
    pkg.__path__.append(str(root))  # type: ignore[attr-defined]
    yield root
    pkg.__path__[:] = original  # type: ignore[attr-defined]


def _write_disc_connection(xdg: Path, name: str, host_path: str) -> None:
    conndir = xdg / "config" / "ovid2" / "connections"
    conndir.mkdir(parents=True, exist_ok=True)
    (conndir / f"{name}.json").write_text(
        json.dumps(
            {
                "type": "disc",
                "args": {
                    "host_path": host_path,
                    "container_path": "/data",
                    "mount_mode": "rw",
                },
            }
        )
    )


@pytest.mark.unit
def test_new_form_has_no_package_dropdown(web_client) -> None:  # type: ignore[no-untyped-def]
    """The create form asks for a type/template, not a list of packages."""
    r = web_client.get("/pipelines/new")
    assert r.status_code == 200
    body = r.text
    assert "New pipeline" in body
    assert '<label for="kind">Type</label>' in body
    # ETL template picker is present…
    assert 'name="template"' in body
    assert "PCORnet ETL" in body
    # …but the old "select an installed package" dropdown is gone.
    assert '<select id="pipeline"' not in body
    assert 'name="pipeline"' not in body
    # watch is the default trigger.
    assert 'value="watch" selected' in body
    # The shared location picker (rule U5).
    assert 'data-location-picker="input"' in body
    assert 'data-location-picker="output"' in body
    assert "/static/location_picker.js" in body


@pytest.mark.unit
def test_create_etl_pipeline_scaffolds_package_named_after_pipeline(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "disc_data"
    (root / "2026_01").mkdir(parents=True)
    _write_disc_connection(isolated_xdg, "local_disc", str(root))

    r = web_client.post(
        "/pipelines",
        data={
            "name": "myhosp",
            "kind": "etl",
            "template": "pcornet_etl",
            "input_connection": "local_disc",
            "input_location": "",
            "output_connection": "local_disc",
            "output_location": "out",
            "engine": "pyspark",
            "trigger_type": "watch",
            "enabled": "on",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/pipelines/myhosp?flash=Saved."

    # A package was scaffolded under the pipeline name.
    assert (temp_pipelines_root / "myhosp" / "pipeline_settings.py").is_file()

    # The config was written binding pipeline == name, watch trigger.
    cfg_path = isolated_xdg / "config" / "ovid2" / "pipelines" / "myhosp.json"
    assert cfg_path.is_file()
    doc = json.loads(cfg_path.read_text())
    assert doc["pipeline"] == "myhosp"
    assert doc["kind"] == "etl"
    assert doc["cdm"] == "pcornet_7_0"
    assert doc["trigger"]["type"] == "watch"
    # Storage resolved into address names (not raw connections).
    assert doc["input_address"]
    assert doc["output_address"]


@pytest.mark.unit
def test_create_requires_input_and_output_storage(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    r = web_client.post(
        "/pipelines",
        data={
            "name": "nostorage",
            "kind": "etl",
            "template": "pcornet_etl",
            "trigger_type": "watch",
        },
        follow_redirects=False,
    )
    # The form is re-rendered in place (not redirected) so the operator's
    # input survives; the error is surfaced on the page.
    assert r.status_code == 400
    body = r.text
    assert "Choose the input, now or at run time." in body
    # Submitted values are preserved.
    assert 'value="nostorage"' in body
    assert 'value="pcornet_etl"' in body  # chosen template stays checked


@pytest.mark.unit
def test_create_etl_requires_template(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    r = web_client.post(
        "/pipelines",
        data={"name": "notemplate", "kind": "etl", "trigger_type": "manual"},
        follow_redirects=False,
    )
    assert r.status_code == 400
    body = r.text
    assert "template" in body
    # The name the operator typed is preserved on the re-rendered form.
    assert 'value="notemplate"' in body
    # The manual trigger they picked stays selected.
    assert 'value="manual" selected' in body


@pytest.mark.unit
def test_edit_form_exposes_watch_trigger(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "disc_data2"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "d2", str(root))
    web_client.post(
        "/pipelines",
        data={
            "name": "editme",
            "kind": "etl",
            "template": "pcornet_etl",
            "input_connection": "d2",
            "output_connection": "d2",
            "output_location": "out",
            "trigger_type": "watch",
        },
        follow_redirects=False,
    )
    r = web_client.get("/pipelines/editme/edit")
    assert r.status_code == 200
    body = r.text
    assert 'value="watch"' in body
    assert 'name="watch_min_wait_minutes"' in body
    # The package cannot be changed: shown as text, posted as a hidden field.
    assert '<input type="hidden" name="pipeline" value="editme">' in body
    assert 'id="fixed-package" value="editme" readonly' in body


@pytest.mark.unit
def test_run_specific_batch_passes_batch_id(
    web_client,
    isolated_xdg: Path,
    tmp_path: Path,
    temp_pipelines_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "disc_data3"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "d3", str(root))
    web_client.post(
        "/pipelines",
        data={
            "name": "runbatch",
            "kind": "etl",
            "template": "pcornet_etl",
            "input_connection": "d3",
            "output_connection": "d3",
            "output_location": "out",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )

    captured: dict[str, object] = {}

    from ovid2.web.services import pipelines_svc

    class _Resp:
        job_id = "job-x"
        instance_id = "inst-x"

    def _fake_run_now(
        name: str,
        *,
        actor: str = "web",
        batch_id=None,
        input_address=None,
        output_address=None,
        tables=None,
        confirm_overwrite=False,
    ):  # type: ignore[no-untyped-def]
        captured["name"] = name
        captured["batch_id"] = batch_id
        return _Resp()

    monkeypatch.setattr(pipelines_svc, "run_now", _fake_run_now)

    r = web_client.post(
        "/pipelines/runbatch/run",
        data={"batch_id": "2026_02"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert captured["name"] == "runbatch"
    assert captured["batch_id"] == "2026_02"


@pytest.mark.unit
def test_create_health_pipeline_without_package(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """A health pipeline is package-free: no scaffold, no installed package.

    End-to-end reproduction of the reported failure — creating an
    EDC/health-report pipeline named ``EDC_repot`` used to bounce back
    to ``/pipelines/new?error=Pipeline 'EDC_repot' is not installed
    under ovid2_pipelines.``. It must now 303 to the pipeline page.
    """
    root = tmp_path / "disc_health"
    (root / "2026_01").mkdir(parents=True)
    _write_disc_connection(isolated_xdg, "hd", str(root))

    r = web_client.post(
        "/pipelines",
        data={
            "name": "EDC_repot",
            "kind": "health",
            "input_connection": "hd",
            "input_location": "",
            "output_connection": "hd",
            "output_location": "out",
            "engine": "pyspark",
            "trigger_type": "watch",
            "enabled": "on",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/pipelines/EDC_repot?flash=Saved.", r.headers["location"]

    # No package was scaffolded for a package-free kind.
    assert not (temp_pipelines_root / "EDC_repot").exists()

    # The config was written binding pipeline == name, kind == health.
    cfg_path = isolated_xdg / "config" / "ovid2" / "pipelines" / "EDC_repot.json"
    assert cfg_path.is_file()
    doc = json.loads(cfg_path.read_text())
    assert doc["pipeline"] == "EDC_repot"
    assert doc["kind"] == "health"


@pytest.mark.unit
def test_create_error_preserves_all_entered_values(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """A validation failure re-renders the form with every field intact.

    Regression for the reported UX complaint: adding a pipeline that
    errors used to redirect to a blank ``/pipelines/new`` and lose
    everything the operator typed. It must now re-render (HTTP 400) with
    name / kind / cdm / engine / trigger AND the browsed storage
    accounts + folders re-seeded so nothing is retyped.
    """
    root = tmp_path / "disc_preserve"
    (root / "2026_01").mkdir(parents=True)
    _write_disc_connection(isolated_xdg, "keepme", str(root))

    # Missing template for an ETL kind is a validation error — but the
    # operator also filled in storage, engine, and a cron trigger.
    r = web_client.post(
        "/pipelines",
        data={
            "name": "keepall",
            "kind": "etl",
            "cdm": "",
            "input_connection": "keepme",
            "input_location": "in/batches",
            "output_connection": "keepme",
            "output_location": "out",
            "engine": "snowpark",
            "trigger_type": "cron",
            "cron": "0 3 * * *",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    body = r.text
    # Plain fields.
    assert 'value="keepall"' in body
    assert 'value="snowpark"' in body
    # Trigger type + its sub-field.
    assert 'value="cron" selected' in body
    assert 'value="0 3 * * *"' in body
    # Storage: hidden fields seeded so browse.js can restore the chip.
    assert 'name="input_connection" value="keepme"' in body
    assert 'name="input_location" value="in/batches"' in body
    assert 'name="output_connection" value="keepme"' in body
    assert 'name="output_location" value="out"' in body
    # …and the picker root carries the data-initial-* hints for browse.js.
    assert 'data-initial-connection="keepme"' in body
    assert 'data-initial-location="in/batches"' in body


@pytest.mark.unit
def test_dq_checks_pipeline_runs_edc_cycle_package(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """dq_checks is a package-free EDC report-cycle pipeline.

    Its 'type' is the report cycle (e.g. ``20r1``) chosen on the form,
    persisted as ``packages``. ``pipeline`` binds to the config ``name``
    (a label) — no installed pipeline package is required.
    """
    root = tmp_path / "disc_dq"
    (root / "2026_01").mkdir(parents=True)
    _write_disc_connection(isolated_xdg, "dqd", str(root))

    r = web_client.post(
        "/pipelines",
        data={
            "name": "edc_acme",
            "kind": "dq_checks",
            "packages": "20r1",
            "input_connection": "dqd",
            "input_location": "",
            "output_connection": "dqd",
            "output_location": "out",
            "engine": "pyspark",
            "trigger_type": "watch",
            "enabled": "on",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/pipelines/edc_acme?flash=Saved.", r.headers["location"]

    cfg_path = isolated_xdg / "config" / "ovid2" / "pipelines" / "edc_acme.json"
    assert cfg_path.is_file()
    doc = json.loads(cfg_path.read_text())
    assert doc["kind"] == "dq_checks"
    # pipeline is bound to the config name (label), not an installed pkg.
    assert doc["pipeline"] == "edc_acme"
    # The chosen report cycle is persisted on the config.
    assert doc["packages"] == ["20r1"]


@pytest.mark.unit
def test_dq_checks_rejects_unknown_cycle_package(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """An unknown report-cycle id is rejected with a clear error."""
    root = tmp_path / "disc_dq_bad"
    (root / "2026_01").mkdir(parents=True)
    _write_disc_connection(isolated_xdg, "dqbad", str(root))
    r = web_client.post(
        "/pipelines",
        data={
            "name": "edc_bad",
            "kind": "dq_checks",
            "packages": "99z9",
            "input_connection": "dqbad",
            "output_connection": "dqbad",
            "output_location": "out",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    body = r.text
    assert "99z9" in body or "report-cycle" in body
    # Submitted values survive the failed submit.
    assert 'value="edc_bad"' in body
    # The kind <select> renders registry labels with a description
    # tooltip, so the dq_checks option carries a ``title`` between the
    # value and ``selected``.
    assert 'value="dq_checks" title=' in body and "selected" in body


@pytest.mark.unit
def test_dq_checks_requires_cycle_choice(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """Omitting the report cycle for dq_checks is a clear error."""
    root = tmp_path / "disc_dq2"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "dqd2", str(root))
    r = web_client.post(
        "/pipelines",
        data={
            "name": "dc_checks_nopkg",
            "kind": "dq_checks",
            "input_connection": "dqd2",
            "output_connection": "dqd2",
            "output_location": "out",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    body = r.text
    assert "cycle" in body.lower()
    # The label and kind the operator chose survive the failed submit.
    assert 'value="dc_checks_nopkg"' in body
    assert 'value="dq_checks" title=' in body and "selected" in body


@pytest.mark.unit
def test_new_form_lists_cycle_packages_for_dq_checks(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """The create form exposes the EDC report-cycle picker + registered cycles."""
    r = web_client.get("/pipelines/new")
    assert r.status_code == 200
    body = r.text
    assert 'id="cycle-block"' in body
    assert 'name="packages"' in body
    # The baseline cycle package ships with the repo.
    assert "20r1" in body


@pytest.mark.unit
def test_analysis_still_lists_installed_packages(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """analysis still runs over an installed package (unchanged)."""
    (temp_pipelines_root / "pick_me" / "formatters").mkdir(parents=True)
    (temp_pipelines_root / "pick_me" / "__init__.py").write_text("", encoding="utf-8")
    r = web_client.get("/pipelines/new")
    assert r.status_code == 200
    body = r.text
    assert 'id="package-block"' in body
    assert 'name="package"' in body
    assert "pick_me" in body


@pytest.mark.unit
def test_pipelines_list_drops_package_column(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "disc_data4"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "d4", str(root))
    web_client.post(
        "/pipelines",
        data={
            "name": "listme",
            "kind": "etl",
            "template": "pcornet_etl",
            "input_connection": "d4",
            "output_connection": "d4",
            "output_location": "out",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    r = web_client.get("/pipelines")
    assert r.status_code == 200
    # The dedicated package column header is gone; the per-row Run
    # control (icon button that opens the folder/schema navigator modal)
    # is present.
    assert "<th>Pipeline</th>" not in r.text
    assert 'data-run-pipeline="listme"' in r.text


# ---------------------------------------------------------------------------
# Open storage — keep input/output unbound at create time, choose at run time.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_new_form_exposes_open_storage_radios(web_client) -> None:  # type: ignore[no-untyped-def]
    """Each side is chosen now or at run time."""
    r = web_client.get("/pipelines/new")
    assert r.status_code == 200
    body = r.text
    assert body.count('name="input_open"') == 2
    assert body.count('name="output_open"') == 2
    assert "Choose at run time" in body
    assert body.count('data-flow-when="input"') == 2
    assert body.count('data-flow-when="output"') == 2


@pytest.mark.unit
def test_create_with_both_sides_open_stores_empty_addresses(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """A both-open pipeline needs no storage account and stores empty addresses."""
    r = web_client.post(
        "/pipelines",
        data={
            "name": "openboth",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
            "enabled": "on",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/pipelines/openboth?flash=Saved."
    cfg = json.loads(
        (isolated_xdg / "config" / "ovid2" / "pipelines" / "openboth.json").read_text()
    )
    assert cfg["input_address"] == ""
    assert cfg["output_address"] == ""


@pytest.mark.unit
def test_create_bound_side_still_required_when_not_open(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """A side that is NOT kept open still requires a storage account."""
    r = web_client.post(
        "/pipelines",
        data={
            "name": "halfopen",
            "kind": "health",
            "input_open": "0",  # bound — but no connection supplied
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    assert "Choose the input, now or at run time." in r.text


@pytest.mark.unit
def test_open_input_rejects_watch_trigger(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """watch needs a bound input to enumerate batch folders; open input is rejected."""
    r = web_client.post(
        "/pipelines",
        data={
            "name": "watchopen",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "watch",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    assert "starts when new data arrives" in r.text and "needs an input" in r.text


@pytest.mark.unit
def test_open_pipeline_detail_shows_open_and_choose_run(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """The pipeline's page marks an open side, and Run asks for it."""
    web_client.post(
        "/pipelines",
        data={
            "name": "opendetail",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    r = web_client.get("/pipelines/opendetail")
    assert r.status_code == 200
    assert r.text.count('class="card card--lite pg-box is-open"') == 2
    assert r.text.count("Choose at run time") == 2
    assert 'data-run-pipeline="opendetail" data-run-asks="input output"' in r.text
    assert 'data-run-ask="input"' in r.text and 'data-run-ask="output"' in r.text


@pytest.mark.unit
def test_run_now_on_open_pipeline_redirects_to_submit(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """'run now' with no inline storage pick falls back to the Submit form."""
    web_client.post(
        "/pipelines",
        data={
            "name": "openrun",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    r = web_client.post(
        "/pipelines/openrun/run",
        data={"batch_id": "20260101"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith("/submit?")
    assert "pipeline=openrun" in loc
    assert "batch_id=20260101" in loc


@pytest.mark.unit
def test_an_open_pipeline_takes_what_it_has_saved_to_the_submit_form(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """Its bound side, tables, stages and workers are chosen there already."""
    from urllib.parse import parse_qs, urlsplit

    from ovid2.web.models import PipelineWrite
    from ovid2.web.services import addresses_svc, pipelines_svc

    package = temp_pipelines_root / "some_package"
    package.mkdir()
    for file in ("__init__.py", "pipeline_settings.py"):
        (package / file).write_text("", encoding="utf-8")
    _write_disc_connection(isolated_xdg, "in_store", str(isolated_xdg / "in"))
    bound = addresses_svc.resolve_or_create_address("in_store", {"path": "raw"}, actor="web")
    pipelines_svc.write_pipeline(
        "half_open",
        PipelineWrite(
            kind="etl",
            pipeline="some_package",
            input_address=bound,
            output_address="",
            engine="duckdb",
            tables=["visit", "person"],
            transformations=["format", "map"],
            workers=3,
        ),
        actor="web",
    )
    r = web_client.post("/pipelines/half_open/run", follow_redirects=False)
    assert r.status_code == 303
    asked = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert asked == {
        "pipeline": "some_package",
        "kind": "etl",
        "engine": "duckdb",
        "input_address": bound,
        "tables": "visit person",
        "transformations": "format map",
        "workers": "3",
    }


@pytest.mark.unit
def test_a_run_that_is_refused_says_why_on_the_pipelines_page(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """The browser is never left on an error page of its own."""
    data = {"name": "refused", "kind": "health", "engine": "pyspark", "trigger_type": "manual"}
    web_client.post(
        "/pipelines", data=data | {"input_open": "1", "output_open": "1"}, follow_redirects=False
    )
    r = web_client.post(
        "/pipelines/refused/run",
        data={"input_address": "gone", "output_address": "gone_too"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith("/pipelines/refused?error=")
    page = web_client.get(r.headers["location"]).text
    assert "There is no location called &#39;gone&#39;" in page and 'role="alert"' in page
    gone = web_client.post("/pipelines/no_such/run", follow_redirects=False)
    assert gone.status_code == 404 and "There is no pipeline called" in gone.text


@pytest.mark.unit
def test_a_saved_location_can_be_chosen_for_a_new_pipeline(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """The picker posts a saved location, or an account and a folder."""
    from ovid2.web.services import addresses_svc, pipelines_svc

    for store in ("in_store", "out_store"):
        _write_disc_connection(isolated_xdg, store, str(isolated_xdg / store))
    saved = addresses_svc.resolve_or_create_address("in_store", {"path": "raw"}, actor="web")
    r = web_client.post(
        "/pipelines",
        data={
            "name": "from_saved",
            "kind": "copy",
            "input_address": saved,
            "output_connection": "out_store",
            "output_location": "copies",
            "tables": "visit",
            "engine": "duckdb",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    detail = pipelines_svc.get_pipeline("from_saved")
    assert detail is not None and detail.input_address == saved
    out = addresses_svc.get_address(str(detail.output_address))
    assert out is not None and out.location == {"path": "copies"}


@pytest.mark.unit
def test_run_now_open_pipeline_with_inline_storage_runs_immediately(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """Picking storage accounts inline binds the open sides and runs — no /submit."""
    _write_disc_connection(isolated_xdg, "in_store", str(isolated_xdg / "in"))
    _write_disc_connection(isolated_xdg, "out_store", str(isolated_xdg / "out"))
    web_client.post(
        "/pipelines",
        data={
            "name": "openinline",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    r = web_client.post(
        "/pipelines/openinline/run",
        data={
            "input_connection": "in_store",
            "output_connection": "out_store",
            "batch_id": "20260101",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    loc = r.headers["location"]
    assert loc.startswith("/runs/"), loc
    assert "/submit" not in loc


@pytest.mark.unit
def test_run_now_open_pipeline_derives_batch_id_from_browsed_location(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    """No typed batch_id: the input is bound *exactly* at the browsed folder.

    The address is the exact location of the data: the browsed input
    folder becomes the input address's location verbatim (nothing is
    appended later), and no batch id is invented by the route — jobs_svc
    derives it from that address as its complete Data Space path.
    """
    _write_disc_connection(isolated_xdg, "in_store", str(isolated_xdg / "in"))
    _write_disc_connection(isolated_xdg, "out_store", str(isolated_xdg / "out"))
    web_client.post(
        "/pipelines",
        data={
            "name": "openderive",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )

    captured: dict[str, object] = {}

    from ovid2.web.services import pipelines_svc

    class _Resp:
        job_id = "job-y"
        instance_id = "inst-y"

    def _fake_run_now(
        name: str,
        *,
        actor: str = "web",
        batch_id=None,
        input_address=None,
        output_address=None,
        tables=None,
        confirm_overwrite=False,
    ):  # type: ignore[no-untyped-def]
        captured["batch_id"] = batch_id
        captured["input_address"] = input_address
        captured["output_address"] = output_address
        return _Resp()

    monkeypatch.setattr(pipelines_svc, "run_now", _fake_run_now)

    r = web_client.post(
        "/pipelines/openderive/run",
        data={
            "input_connection": "in_store",
            "input_location": "landing/2026_03",
            "output_connection": "out_store",
            "output_location": "warehouse/omop",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"].startswith("/runs/")
    # No route-side batch id: jobs_svc derives it from the input address.
    assert captured["batch_id"] is None
    from ovid2.web.services import addresses_svc, output_probe_svc

    in_addr = addresses_svc.get_address(str(captured["input_address"]))
    out_addr = addresses_svc.get_address(str(captured["output_address"]))
    assert in_addr is not None and out_addr is not None
    # Each side is bound exactly at the browsed folder.
    assert (in_addr.location or {}).get("path") == "landing/2026_03"
    assert (out_addr.location or {}).get("path") == "warehouse/omop"
    # The batch id is the input's complete Data Space path.
    assert (
        output_probe_svc.batch_id_for_address(str(captured["input_address"]))
        == "in_store/landing/2026_03"
    )


@pytest.mark.unit
def test_pipelines_page_lists_storage_accounts_for_open_rows(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """An open row renders an inline storage-account <select> on /pipelines."""
    _write_disc_connection(isolated_xdg, "in_store", str(isolated_xdg / "in"))
    web_client.post(
        "/pipelines",
        data={
            "name": "openlisted",
            "kind": "health",
            "input_open": "1",
            "output_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    r = web_client.get("/pipelines")
    assert r.status_code == 200
    body = r.text
    assert 'name="input_connection"' in body
    assert 'name="output_connection"' in body
    assert 'data-location-picker="run-input"' in body
    assert "in_store" in {
        a["name"] for a in web_client.get("/api/v1/addresses:options").json()["accounts"]
    }


@pytest.mark.unit
def test_submit_form_preselects_pipeline_and_batch(web_client) -> None:  # type: ignore[no-untyped-def]
    """The Submit GET honours ?pipeline= / ?batch_id= preselect params."""
    r = web_client.get("/submit?pipeline=openrun&batch_id=20260101&engine=snowpark")
    assert r.status_code == 200
    body = r.text
    # Offered and chosen, although it is not an installed package.
    assert '<option value="openrun" data-kinds="etl" selected>openrun</option>' in body
    assert 'id="batch-field" value="20260101"' in body
    assert '<option value="snowpark" data-type="snowpark" data-family="snowpark" selected>' in body


# ---------------------------------------------------------------------------
# Copy / move — the wizard must be able to CREATE these (regression). Their
# tables cannot use ``all``; they are either listed explicitly or kept open
# (chosen on /submit at run time).
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_new_form_exposes_copy_tables_card(web_client) -> None:  # type: ignore[no-untyped-def]
    """The builder wizard renders a copy/move Tables card + list/open radios."""
    r = web_client.get("/pipelines/new")
    assert r.status_code == 200
    body = r.text
    assert 'id="tables-block"' in body
    assert 'name="tables_open" value="0"' in body
    assert 'name="tables_open" value="1"' in body
    assert 'name="tables"' in body


@pytest.mark.unit
def test_create_copy_pipeline_with_open_tables(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """Regression: creating a copy pipeline used to 400 with the

    ``copy pipelines require an explicit tables list; ['all'] is not
    supported`` error because the wizard sent no tables and the payload
    defaulted to ``['all']``. Keeping tables open must now create the
    config with an empty tables list (chosen on /submit at run time).
    """
    r = web_client.post(
        "/pipelines",
        data={
            "name": "copyopen",
            "kind": "copy",
            "input_open": "1",
            "output_open": "1",
            "tables_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
            "enabled": "on",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/pipelines/copyopen?flash=Saved."
    cfg = json.loads(
        (isolated_xdg / "config" / "ovid2" / "pipelines" / "copyopen.json").read_text()
    )
    assert cfg["kind"] == "copy"
    assert cfg["tables"] == []


@pytest.mark.unit
def test_create_copy_pipeline_with_explicit_tables(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """Listing tables explicitly stores exactly those tables (``all`` dropped)."""
    r = web_client.post(
        "/pipelines",
        data={
            "name": "copytables",
            "kind": "copy",
            "input_open": "1",
            "output_open": "1",
            "tables_open": "0",
            "tables": "demographic encounter all diagnosis",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    cfg = json.loads(
        (isolated_xdg / "config" / "ovid2" / "pipelines" / "copytables.json").read_text()
    )
    assert cfg["kind"] == "copy"
    # The stray ``all`` token is dropped; order preserved otherwise.
    assert cfg["tables"] == ["demographic", "encounter", "diagnosis"]


@pytest.mark.unit
def test_create_move_pipeline_with_open_tables(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """move shares copy's shape rules — open tables create a valid config."""
    r = web_client.post(
        "/pipelines",
        data={
            "name": "moveopen",
            "kind": "move",
            "input_open": "1",
            "output_open": "1",
            "tables_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    cfg = json.loads(
        (isolated_xdg / "config" / "ovid2" / "pipelines" / "moveopen.json").read_text()
    )
    assert cfg["kind"] == "move"
    assert cfg["tables"] == []


@pytest.mark.unit
def test_run_modal_tables_field_makes_open_copy_runnable(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    """The Run modal's ``tables`` field lets an open copy pipeline run.

    Regression for the field report: a ``copy`` pipeline created *open* on
    tables, run from the Pipelines modal, previously 400'd with
    ``copy jobs require an explicit tables list; ['all'] is not
    supported``. With the modal now posting a ``tables`` list the run
    reaches submit and the explicit list is forwarded verbatim (the stray
    ``all`` token dropped).
    """
    _write_disc_connection(isolated_xdg, "in_store", str(isolated_xdg / "in"))
    _write_disc_connection(isolated_xdg, "out_store", str(isolated_xdg / "out"))
    web_client.post(
        "/pipelines",
        data={
            "name": "copyrun",
            "kind": "copy",
            "input_open": "1",
            "output_open": "1",
            "tables_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )

    captured: dict[str, object] = {}
    from ovid2.web.services import pipelines_svc

    class _Resp:
        job_id = "job-c"
        instance_id = "inst-c"

    def _fake_run_now(
        name: str,
        *,
        actor: str = "web",
        batch_id=None,
        input_address=None,
        output_address=None,
        tables=None,
        confirm_overwrite=False,
    ):  # type: ignore[no-untyped-def]
        captured["tables"] = tables
        return _Resp()

    monkeypatch.setattr(pipelines_svc, "run_now", _fake_run_now)

    r = web_client.post(
        "/pipelines/copyrun/run",
        data={
            "input_connection": "in_store",
            "output_connection": "out_store",
            "batch_id": "20260101",
            "tables": "DEMOGRAPHIC ENCOUNTER all",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    assert r.headers["location"].startswith("/runs/")
    # The stray ``all`` token is dropped; the explicit list reaches run_now.
    assert captured["tables"] == ["DEMOGRAPHIC", "ENCOUNTER"]


@pytest.mark.unit
def test_run_modal_shows_tables_field_for_copy_only(
    web_client, isolated_xdg: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """The Pipelines page flags copy/move rows as needing a tables list."""
    _write_disc_connection(isolated_xdg, "in_store", str(isolated_xdg / "in"))
    _write_disc_connection(isolated_xdg, "out_store", str(isolated_xdg / "out"))
    web_client.post(
        "/pipelines",
        data={
            "name": "copyflag",
            "kind": "copy",
            "input_open": "1",
            "output_open": "1",
            "tables_open": "1",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    r = web_client.get("/pipelines")
    assert r.status_code == 200
    body = r.text
    # The Run button says what is still to choose; the window has a field for it.
    assert 'data-run-pipeline="copyflag" data-run-asks="input output tables"' in body
    assert 'data-run-ask="tables"' in body


@pytest.mark.unit
def test_create_etl_with_identity_and_table_subset(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    """Wizard v2: identity overrides reach the clone; a table subset is saved."""
    from ovid2.tools.pipeline_identity import read_settings_constants

    root = tmp_path / "disc_data"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "local_disc", str(root))
    r = web_client.post(
        "/pipelines",
        data={
            "name": "idhosp",
            "kind": "etl",
            "template": "pcornet_etl",
            "identity__NETWORKID": "C77",
            "identity__DATAVANT_KEY": "idhosp_dv",
            "etl_tables_mode": "pick",
            "etl_tables": ["demographic", "encounter"],
            "input_connection": "local_disc",
            "input_location": "",
            "output_connection": "local_disc",
            "output_location": "out",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    settings = (temp_pipelines_root / "idhosp" / "pipeline_settings.py").read_text(encoding="utf-8")
    consts = read_settings_constants(settings)
    assert consts["NETWORKID"] == "C77"
    assert consts["DATAMARTID"] == "C77IDHOSP"
    assert consts["DATAVANT_KEY"] == "idhosp_dv"
    doc = json.loads((isolated_xdg / "config" / "ovid2" / "pipelines" / "idhosp.json").read_text())
    assert doc["tables"] == ["demographic", "encounter"]


@pytest.mark.unit
def test_create_etl_rejects_non_identifier_name(
    web_client, isolated_xdg: Path, tmp_path: Path, temp_pipelines_root: Path
) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "disc_data"
    root.mkdir()
    _write_disc_connection(isolated_xdg, "local_disc", str(root))
    r = web_client.post(
        "/pipelines",
        data={
            "name": "my-hosp",
            "kind": "etl",
            "template": "pcornet_etl",
            "identity__NETWORKID": "C88",
            "input_connection": "local_disc",
            "output_connection": "local_disc",
            "engine": "pyspark",
            "trigger_type": "manual",
        },
    )
    assert r.status_code == 400
    assert "identifier" in r.text
    # Typed identity survives the error re-render.
    assert '"NETWORKID": "C88"' in r.text
