"""``ovid2 health`` — data-health / PCORnet EDC checks.

Points at an input source (a database or storage account where CDM tables
already live), runs the declarative data-health checks selected from
:mod:`ovid2.transformations.quality.registry`, writes a durable metric-row
``dcq_results`` table to the output storage account, and drops a compact
JSON report artifact beside the event log for the web result viewer.

Unlike ``ovid2 etl`` this is a cross-table analysis pass, so it does not
run the format→dedup→map→fix chain — it reads the CDM tables as they are.

Two modes (mirrors ``ovid2 etl``):

- **Host mode** (outside Docker): builds a ``docker run`` and optionally
  starts / tears down an isolated Spark cluster.
- **Container mode** (inside Docker): runs the checks directly against the
  engine session.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ovid2.core.addresses.base import BaseAddress
    from ovid2.drivers.base import Driver

logger = logging.getLogger(__name__)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``health`` subcommand on the top-level parser."""
    parser = subparsers.add_parser(
        "health",
        help="Run data-health / PCORnet EDC checks and produce a report.",
        description=(
            "Run the PCORnet EDC / Data Curation Query checks plus Ovid2 "
            "health panels against an input source, writing a durable "
            "results table and a navigable JSON report."
        ),
    )
    parser.set_defaults(_command="health", _entry=main)

    parser.add_argument("--input_address", help="Input source address name.")
    parser.add_argument("--output_address", help="Where to write the results table.")
    parser.add_argument(
        "--input_connection",
        default=None,
        help="Storage account (connection) name for the input, used with "
        "--input_location to select the database/schema at run time instead "
        "of a saved --input_address. Lets one reusable EDC run target any "
        "database of the CDM.",
    )
    parser.add_argument(
        "--input_location",
        default=None,
        help="Browsed/typed location for --input_connection, e.g. "
        "'DATABASE/SCHEMA' (Snowflake) or a folder path.",
    )
    parser.add_argument(
        "--output_connection",
        default=None,
        help="Storage account (connection) name for the output results table, "
        "used with --output_location instead of a saved --output_address.",
    )
    parser.add_argument(
        "--output_location",
        default=None,
        help="Browsed/typed location for --output_connection, e.g. "
        "'DATABASE/SCHEMA' (Snowflake) or a folder path.",
    )
    parser.add_argument(
        "--pipeline",
        default="pcornet_edc",
        help="Pipeline label. Defaults to the generic 'pcornet_edc' EDC "
        "label (CDM pcornet_7_0) so a single reusable run can target any "
        "PCORnet database; pass a partner name only if you need its CDM/"
        "default-database behaviour.",
    )
    parser.add_argument(
        "--batch_id",
        required=True,
        help="Batch id — the complete Data Space path of the input location (<connection>/<path>); a run label, never appended to an address.",
    )
    parser.add_argument(
        "--parts",
        nargs="+",
        default=["all"],
        help="Check parts to run (part1..part4, mapping, freshness, integrity, "
        "completeness, semantic) or 'all'.",
    )
    parser.add_argument(
        "--packages",
        nargs="+",
        default=None,
        help="EDC/DC report-cycle packages to run (e.g. 20r1). Runs the union "
        "of the packages' member checks. Overrides --parts; ignored when "
        "--checks is given.",
    )
    parser.add_argument(
        "--checks",
        nargs="+",
        default=None,
        help="Explicit check ids/names to run (e.g. 1.01 DC_3_09). Overrides "
        "--packages and --parts.",
    )
    parser.add_argument(
        "--list-packages",
        action="store_true",
        help="List the available EDC/DC report-cycle packages and exit.",
    )
    parser.add_argument(
        "--prev_input_address",
        default=None,
        help="Previous refresh to compare with: an address holding its CDM "
        "tables, or the results of its own checks run (dcq_characterization).",
    )
    parser.add_argument(
        "--as_of",
        default=None,
        metavar="YYYY-MM-DD",
        help="Query date of the run (default: today). Sets the 10-year "
        "lookback, the recent months and the age of the patients; give the "
        "date of an official EDC report to compare with it.",
    )
    parser.add_argument("--engine", default="pyspark", help="Compute engine (default: pyspark).")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help=(
            "Allow writing into an output location that already holds tables "
            "(the address is the exact write location; without this flag the "
            "run refuses to overwrite existing data)."
        ),
    )
    parser.add_argument("--workers", type=int, default=25, help="Workers for an isolated cluster.")
    parser.add_argument("--sf_database", default=None)
    parser.add_argument("--sf_account", default=None)
    parser.add_argument("--sf_schema", default=None)
    parser.add_argument("--cdm", default=None, help="CDM name (default: pipeline's CDM).")
    parser.add_argument(
        "--stderr-log",
        action="store_true",
        help="Mirror every event to stderr as a plain-text log line.",
    )


def _list_packages() -> int:
    """Print the available EDC/DC report-cycle packages and return 0."""
    from ovid2.transformations.quality.registry import load_all_packages

    pkgs = load_all_packages()
    if not pkgs:
        print("[ovid2] health: no check packages registered.")
        return 0
    print("[ovid2] Available EDC/DC report-cycle packages (most recent first):")
    for pkg in pkgs:
        print(f"  {pkg.id:<10} {pkg.released}  {pkg.label} ({len(pkg.checks)} checks)")
    return 0


def _sf_overrides(args: argparse.Namespace) -> dict[str, str] | None:
    overrides: dict[str, str] = {}
    if args.sf_database:
        overrides["database"] = args.sf_database
    if args.sf_account:
        overrides["account"] = args.sf_account
    if args.sf_schema:
        overrides["schema"] = args.sf_schema
    return overrides or None


def _location_from_str(location: str | None) -> dict[str, str]:
    """Parse a ``--*_location`` string into a location dict.

    Accepts a warehouse ``DATABASE/SCHEMA`` (or bare ``DATABASE``) form
    as well as an arbitrary object-store ``path``. Both are stored under
    ``path`` and split downstream by the driver's ``build_address_config``
    (Snowflake splits ``database/schema``; object stores keep the path).
    """
    folder = (location or "").strip().strip("/")
    return {"path": folder} if folder else {}


def _load_endpoint(
    address_name: str | None,
    connection_name: str | None,
    location: str | None,
    *,
    sf_overrides: dict[str, str] | None,
    pipeline: str,
    cdm_name: str,
    role: str,
) -> BaseAddress:
    """Resolve one health endpoint from either a saved address or a
    run-time-selected storage account + location.

    ``connection`` + ``location`` win when supplied (run-time selection);
    otherwise the saved ``address`` name is loaded. Raises ``ValueError``
    when neither is given.
    """
    from ovid2.config.addresses import load_address_from_connection
    from ovid2.core.loaders import load_address

    if connection_name:
        return load_address_from_connection(
            connection_name,
            _location_from_str(location),
            sf_overrides=sf_overrides,
            pipeline=pipeline,
            cdm_name=cdm_name,
        )
    if address_name:
        return load_address(
            address_name, sf_overrides=sf_overrides, pipeline=pipeline, cdm_name=cdm_name
        )
    raise ValueError(
        f"health: no {role} endpoint — pass --{role}_address or "
        f"--{role}_connection (+ --{role}_location)."
    )


def _load_endpoint_driver(
    address_name: str | None,
    connection_name: str | None,
    location: str | None,
    *,
    sf_overrides: dict[str, str] | None,
    pipeline: str,
    cdm_name: str | None,
) -> Driver | None:
    """Resolve one health endpoint to a native :class:`Driver`, or ``None``.

    The driver form is what an engine's stager consumes (non-Spark engines
    read / write only through the stager), and what supplies the
    workspace-database fallback for :meth:`BaseEngine.prepare_workspace`.
    Same precedence as :func:`_load_endpoint`: ``connection`` + ``location``
    win over a saved ``address``.
    """
    from ovid2.drivers.registry import driver_from_address, driver_from_connection

    if connection_name:
        driver = driver_from_connection(connection_name, _location_from_str(location))
        if cdm_name:
            driver.location["cdm"] = cdm_name
        return driver
    if address_name:
        return driver_from_address(
            address_name, pipeline=pipeline, sf_overrides=sf_overrides, cdm_name=cdm_name
        )
    return None


def main(args: argparse.Namespace) -> int:
    """Entry point invoked by :mod:`ovid2.cli.__main__`."""
    from ovid2.core.docker import is_inside_docker

    args.command = "health"

    if getattr(args, "list_packages", False):
        return _list_packages()

    # Engine/driver compatibility gate (same as ovid2 etl): refuse
    # --engine snowpark paired with incompatible peripherals before a
    # cluster spins up.
    try:
        from ovid2.drivers.engine_compat import assert_engine_type_supports_drivers

        # Only saved-address names can be pre-checked here; run-time
        # connection selections (--input_connection / --output_connection)
        # are resolved later in container mode. Filter out the empty ones.
        addresses = [
            a
            for a in (
                getattr(args, "input_address", None),
                getattr(args, "output_address", None),
                getattr(args, "prev_input_address", None),
            )
            if a
        ]
        if addresses:
            assert_engine_type_supports_drivers(
                args.engine,
                addresses,
                output_names=[a for a in [getattr(args, "output_address", None)] if a],
            )
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover — defensive
        logger.debug("engine_compat check skipped: %s", exc)

    if not is_inside_docker():
        return _run_host_mode(args)
    return _run_container_mode(args)


def _run_host_mode(args: argparse.Namespace) -> int:
    """Dispatch the run to Docker (with or without an isolated cluster)."""
    from ovid2.config.settings import SPARK_MODE
    from ovid2.connections.disc_mounts import build_disc_mounts
    from ovid2.core.docker import submit_to_docker, submit_with_cluster
    from ovid2.core.isolation import OvidInstance, cleanup_stale_instances

    cleanup_stale_instances()
    instance = OvidInstance()
    logger.info("Ovid2 health host mode: instance %s", instance.instance_id)

    # Preserve the caller's command token (``dq_checks`` reuses this runner
    # but must keep its own subcommand token so the container argv and the
    # read-only ``/data`` mount stay correct); default to ``health``.
    args.command = getattr(args, "command", None) or "health"
    args.parsed_extra_mounts = build_disc_mounts(
        [
            name
            for name in (
                getattr(args, "input_address", None),
                getattr(args, "output_address", None),
                getattr(args, "prev_input_address", None),
            )
            if name
        ],
    )

    # Non-Spark engines (DuckDB, Snowpark) need one driver container, not a
    # Spark cluster sized by *Workers* — same rule as ``ovid2 etl``.
    from ovid2.config.engines import engine_uses_workers

    if not engine_uses_workers(getattr(args, "engine", None)):
        args.no_spark_cluster = True
        return submit_to_docker(args, instance)
    if SPARK_MODE == "cluster":
        return submit_with_cluster(args, instance)
    return submit_to_docker(args, instance)


def _run_container_mode(args: argparse.Namespace) -> int:
    """Run the health checks directly, inside the Spark container."""
    from ovid2.config.settings import WORK_DIR
    from ovid2.core.events import (
        EventBus,
        instance_finished,
        instance_started,
        set_default_bus,
    )
    from ovid2.core.isolation import OvidInstance
    from ovid2.core.loaders import load_address, load_engine
    from ovid2.display.bus import JsonlEventBus, TeeEventBus
    from ovid2.display.renderers.plain_log import PlainLogBus
    from ovid2.transformations.quality import report as report_mod
    from ovid2.transformations.quality.registry import parts as all_parts
    from ovid2.transformations.quality.runner import (
        HealthCheckRunner,
        all_candidate_tables,
        characterization_of,
        select_health_specs,
        side_candidate_tables,
    )

    pipeline = args.pipeline
    batch_id = args.batch_id

    as_of = getattr(args, "as_of", None)
    try:
        run_date = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        print(f"error: --as_of must be YYYY-MM-DD, not {as_of!r}", file=sys.stderr)
        return 2

    parts_arg = args.parts
    if parts_arg == ["all"] or parts_arg == "all":
        parts_arg = None
    specs = select_health_specs(parts_arg, args.checks, getattr(args, "packages", None))
    if not specs:
        print("[ovid2] health: no checks selected — nothing to do.", file=sys.stderr)
        return 1

    instance_id = os.environ.get("OVID2_INSTANCE_ID", "") or OvidInstance().instance_id
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    event_log = WORK_DIR / f"events-{instance_id}.jsonl"
    jsonl_bus = JsonlEventBus(event_log)
    bus: EventBus = TeeEventBus(jsonl_bus, PlainLogBus()) if args.stderr_log else jsonl_bus
    set_default_bus(bus)

    bus.emit(instance_started(instance_id=instance_id, pipeline=pipeline))

    engine = load_engine(args.engine)
    # Session is ``Any``: ``cli/`` may not import pyspark (even for typing).
    session: Any = engine.get_session()
    # Spark-family sessions use the legacy address data plane; every other
    # engine (Snowpark) reads / writes exclusively through its stager,
    # which consumes native drivers. Same checks either way — storage,
    # compute and the check algorithms stay orthogonal.
    staged = not bool(getattr(engine, "session_is_spark", True))

    sf_overrides = _sf_overrides(args)
    cdm_name = getattr(args, "cdm", None)
    if not cdm_name:
        from ovid2.cdm.registry import resolve_cdm_for_pipeline

        cdm_name = resolve_cdm_for_pipeline(pipeline).name
    from ovid2.cdm.registry import get_cdm

    cdm = get_cdm(cdm_name)

    def _endpoint(role: str) -> Any:
        address = getattr(args, f"{role}_address", None)
        connection = getattr(args, f"{role}_connection", None)
        location = getattr(args, f"{role}_location", None)
        if staged:
            driver = _load_endpoint_driver(
                address,
                connection,
                location,
                sf_overrides=sf_overrides,
                pipeline=pipeline,
                cdm_name=cdm_name,
            )
            if driver is None:
                raise ValueError(
                    f"health: no {role} endpoint — pass --{role}_address or "
                    f"--{role}_connection (+ --{role}_location)."
                )
            return driver
        return _load_endpoint(
            address,
            connection,
            location,
            sf_overrides=sf_overrides,
            pipeline=pipeline,
            cdm_name=cdm_name,
            role=role,
        )

    input_address = _endpoint("input")
    output_address = _endpoint("output")

    # Bind a writable scratch namespace for engine-managed temp objects
    # (no-op on Spark). When the engine names no database, the run's own
    # warehouse addresses (output first) are offered as fallbacks.
    from ovid2.cli._workspace import (
        workspace_databases_from_addresses,
        workspace_databases_from_drivers,
    )

    if staged:
        fallback_dbs = workspace_databases_from_drivers([output_address, input_address])
    else:
        fallback_dbs = workspace_databases_from_addresses(
            [getattr(args, "output_address", None), getattr(args, "input_address", None)],
            pipeline=pipeline,
            sf_overrides=sf_overrides,
        )
    engine.prepare_workspace(fallback_dbs)

    # Overwrite gate: the output is the exact write location. Health only
    # writes its own results tables (often next to the CDM tables it reads),
    # so only an existing one needs ``--overwrite``.
    from ovid2.drivers.overwrite import OutputNotEmptyError, assert_output_writable
    from ovid2.run_kinds import HEALTH_OUTPUT_TABLES

    try:
        _out_conn = getattr(args, "output_connection", None)
        _out_driver = None
        if _out_conn:
            from ovid2.drivers.registry import driver_from_connection

            _out_driver = driver_from_connection(
                _out_conn, _location_from_str(getattr(args, "output_location", None))
            )
        assert_output_writable(
            getattr(args, "output_address", None) or _out_conn,
            overwrite=bool(getattr(args, "overwrite", False)),
            driver=_out_driver,
            pipeline=pipeline,
            only_tables=list(HEALTH_OUTPUT_TABLES),
        )
    except OutputNotEmptyError as exc:
        print(f"[ovid2] ERROR {exc}", file=sys.stderr)
        engine.stop_session()
        bus.emit(instance_finished(instance_id=instance_id, success=False))
        jsonl_bus.close()
        return 3
    except (FileNotFoundError, ValueError) as exc:
        logger.warning("health: overwrite gate skipped (%s)", exc)

    print("[ovid2] Health run")
    print(f"[ovid2]   pipeline={pipeline} batch_id={batch_id}")
    print(f"[ovid2]   checks={[s.id for s in specs]}")
    print(f"[ovid2]   engine={args.engine} instance_id={instance_id}")
    print(f"[ovid2]   event_log={event_log}")

    def _endpoint_desc(address: str | None, conn: str | None, loc: str | None) -> str:
        if conn:
            return f"{conn}:{(loc or '').strip('/')}" if loc else conn
        return address or "(unknown)"

    input_desc = _endpoint_desc(
        getattr(args, "input_address", None),
        getattr(args, "input_connection", None),
        getattr(args, "input_location", None),
    )
    output_desc = _endpoint_desc(
        getattr(args, "output_address", None),
        getattr(args, "output_connection", None),
        getattr(args, "output_location", None),
    )

    from ovid2.core.sources import local_file_reader

    runner = HealthCheckRunner(
        session=session,
        cdm=cdm,
        pipeline=pipeline,
        batch_id=batch_id,
        instance_id=instance_id,
        event_bus=bus,
        run_date=run_date,
        engine=engine,
        reference_reader=local_file_reader(engine, pipeline=pipeline, batch_id=batch_id),
    )

    failures = 0
    try:
        whole = characterization_of([s for s in specs if s.applies_to(cdm_name)])
        candidates = all_candidate_tables(specs, cdm_name, whole)
        available = runner.register_input_tables(input_address, candidates)
        available |= runner.register_side_tables(
            input_address, side_candidate_tables(specs, cdm_name)
        )

        prior_tables: dict[str, object] = {}
        prior_facts = None
        prev_name = getattr(args, "prev_input_address", None)
        if prev_name:
            prev_address: Any
            if staged:
                from ovid2.drivers.registry import driver_from_address

                prev_address = driver_from_address(
                    prev_name, pipeline=pipeline, sf_overrides=sf_overrides, cdm_name=cdm_name
                )
            else:
                prev_address = load_address(
                    prev_name, sf_overrides=sf_overrides, pipeline=pipeline, cdm_name=cdm_name
                )
            prior_facts = runner.read_prior_characterization(prev_address)
            prior_tables = runner.register_prior_tables(prev_address, candidates)

        outcomes = runner.run(
            specs,
            available_tables=available,
            prior_tables=prior_tables,
            prior_characterization=prior_facts,
            characterization=whole,
        )
        failures = sum(1 for o in outcomes if o.status == "error")

        # Durable results tables -> output storage account.
        def _save(frame: Any, table: str) -> str | None:
            try:
                if staged:
                    engine.get_stager().persist(frame, output_address, pipeline, batch_id, table)
                else:
                    output_address.write(frame, session, pipeline, batch_id, table)
            except Exception as exc:
                logger.exception("health: %s write failed: %s", table, exc)
                print(f"[ovid2] WARNING {table} write failed: {exc}", file=sys.stderr)
                return None
            return f"{output_desc}:{table}"

        results_table, facts_table = HEALTH_OUTPUT_TABLES
        results_uri = _save(runner.build_results_dataframe(outcomes), results_table)
        facts_df = runner.build_characterization_dataframe()
        if facts_df is not None:
            _save(facts_df, facts_table)

        # JSON report artifact -> work dir (web viewer reads this).
        report = report_mod.build_report(
            instance_id=instance_id,
            pipeline=pipeline,
            batch_id=batch_id,
            cdm=cdm_name,
            input_address=input_desc,
            output_address=output_desc,
            outcomes=outcomes,
            results_uri=results_uri,
            characterization=runner.characterization,
        )
        report_mod.write_report(report_mod.report_path(WORK_DIR, instance_id), report)

        summary = report["summary"]
        print(
            f"[ovid2] Health complete. checks={summary['checks_total']} "
            f"passed={summary['checks_passed']} exception={summary['checks_exception']} "
            f"error={summary['checks_error']} "
            f"not_applicable={summary['checks_not_applicable']} "
            f"blockers={summary['blockers']}"
        )
    except Exception as exc:
        logger.exception("health run failed: %s", exc)
        print(f"[ovid2] ERROR health run: {exc}", file=sys.stderr)
        failures += 1
    finally:
        engine.stop_session()

    bus.emit(instance_finished(instance_id=instance_id, success=failures == 0))
    jsonl_bus.close()
    _ = all_parts  # referenced for potential future --list; silences linter
    return 0 if failures == 0 else 1
