"""Reset the voice + generative-UI demo to its known, broken starting state.

The demo loads a fixed synthetic clinic, runs the ``voice-demo`` workflow
(ETL ``voice_demo`` on DuckDB, then a ``health`` step), sees
``health.future_date`` fail on ENCOUNTER (exactly :data:`FUTURE_ROWS` rows
with an ``ADMIT_DATE`` in 2099), adds :data:`FIX` to the encounter fix chain
and re-runs green. :func:`reset` puts every piece back so each rehearsal
starts the same way. It is idempotent: running it twice leaves the same
state as running it once.

What it does, in the active workspace (or ``workspace=``):

1. Copies the ``voice_demo`` pipeline package from the sample bundle
   (``ovid2/resources/samples/voice_demo``) into the workspace's package
   root (the shared ``ovid2_pipelines`` tree for ``default``), then restores
   the shipped ``fixer_configs.yaml`` (without ``future_date_to_null``)
   through :func:`ovid2.web.services.builder_svc.save_fixers`.
2. Installs the YAML-only folder pack ``voice_demo`` and enables it. Its
   health package :data:`HEALTH_PACKAGE` holds the demo's checks: a saved
   health config selects checks only through packages.
3. Refreshes the input CSV files and empties the output folders under the
   demo's storage root (default :func:`default_root`).
4. Writes the disc connection :data:`CONNECTION`, the addresses
   :data:`INPUT_ADDRESS` / :data:`OUTPUT_ADDRESS` /
   :data:`HEALTH_OUTPUT_ADDRESS`, the run configs
   :data:`ETL_CONFIG` / :data:`HEALTH_CONFIG` and the workflow
   :data:`WORKFLOW`, each through its owning web service.

A package directory, pack directory or storage root is only ever replaced
when it carries this demo's marker file, so a user's own ``voice_demo``
package is never overwritten.

Run it as ``python -m ovid2.demo.voice_reset`` (``--help`` for options).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import asdict, dataclass, field
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from ovid2 import workspaces
from ovid2.config import paths

__all__ = [
    "CDM",
    "CONNECTION",
    "ENGINE",
    "ETL_CONFIG",
    "FIX",
    "FUTURE_ROWS",
    "HEALTH_CHECKS",
    "HEALTH_CONFIG",
    "HEALTH_OUTPUT_ADDRESS",
    "HEALTH_PACKAGE",
    "INPUT_ADDRESS",
    "OUTPUT_ADDRESS",
    "PACK",
    "PIPELINE",
    "TABLES",
    "WORKFLOW",
    "ResetError",
    "ResetResult",
    "default_root",
    "main",
    "reset",
]

PIPELINE = "voice_demo"
CDM = "pcornet_7_0"
PACK = "voice_demo"
HEALTH_PACKAGE = "voice_demo.rehearsal"
#: Checks of :data:`HEALTH_PACKAGE`; only ``health.future_date`` fails at first.
HEALTH_CHECKS: tuple[str, ...] = (
    "health.future_date",
    "health.pk_uniqueness",
    "health.orphan_fk",
    "health.valueset_conformance",
)
TABLES: tuple[str, ...] = ("demographic", "harvest", "encounter", "diagnosis")
#: ENCOUNTER rows whose ``ADMIT_DATE`` is in 2099 in the shipped data.
FUTURE_ROWS = 12
#: The fix the presenter adds to the ``encounter`` chain. ``src2`` names the
#: HARVEST refresh date the fixer compares against.
FIX: dict[str, str] = {
    "fix": "future_date_to_null",
    "src1": "ADMIT_DATE",
    "src2": "REFRESH_ENCOUNTER_DATE",
}

CONNECTION = "voice-demo"
INPUT_ADDRESS = "voice-demo-in"
OUTPUT_ADDRESS = "voice-demo-out"
#: The health step's own output (a workflow refuses two steps writing one output).
HEALTH_OUTPUT_ADDRESS = "voice-demo-health"
ETL_CONFIG = "voice-demo-etl"
HEALTH_CONFIG = "voice-demo-health"
WORKFLOW = "voice-demo"
ENGINE = "duckdb"
TRANSFORMATIONS: tuple[str, ...] = ("format", "deduplicate", "fix")

_ACTOR = "voice-demo-reset"
_SINGULAR = {"connections": "connection", "addresses": "address"}
_BUNDLE = "ovid2.resources.samples.voice_demo"
#: Marker file naming a directory this module owns and may replace.
_MARKER = ".ovid2-voice-demo"


class ResetError(RuntimeError):
    """Raised when the demo cannot be reset (name taken, bad workspace, …)."""


@dataclass(frozen=True)
class ResetResult:
    """What :func:`reset` put in place.

    Attributes:
        workspace: Workspace the demo lives in.
        package_dir: Directory of the installed ``voice_demo`` package.
        pack_dir: Directory of the installed folder pack.
        root: Demo storage root (holds ``in/`` and ``out/``).
        input_dir: Folder behind :data:`INPUT_ADDRESS`.
        output_dir: Folder behind :data:`OUTPUT_ADDRESS` (empty after reset).
        health_dir: Folder behind :data:`HEALTH_OUTPUT_ADDRESS` (empty after reset).
        workflow: Workflow name to run.
        changed: Human-readable list of what this call changed.
    """

    workspace: str
    package_dir: Path
    pack_dir: Path
    root: Path
    input_dir: Path
    output_dir: Path
    health_dir: Path
    workflow: str = WORKFLOW
    changed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable view."""
        out = asdict(self)
        return {k: (str(v) if isinstance(v, Path) else v) for k, v in out.items()}


def default_root(workspace: str | None = None) -> Path:
    """Return the demo storage root of ``workspace`` (default: the active one)."""
    ws = workspace or workspaces.active_workspace()
    return paths.state_dir() / "voice_demo" / ws


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def _bundle() -> Traversable:
    return resources.files(_BUNDLE)


def _copy_tree(source: Traversable, target: Path, *, skip: frozenset[str] = frozenset()) -> None:
    target.mkdir(parents=True, exist_ok=True)
    target.chmod(0o755)
    for entry in source.iterdir():
        if entry.name == "__pycache__" or entry.name in skip:
            continue
        if entry.is_dir():
            _copy_tree(entry, target / entry.name)
        else:
            dest = target / entry.name
            dest.write_bytes(entry.read_bytes())
            dest.chmod(0o644)


def _tree_bytes(path: Path) -> dict[str, bytes]:
    if not path.is_dir():
        return {}
    return {
        str(p.relative_to(path)): p.read_bytes()
        for p in sorted(path.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def _bundle_bytes(source: Traversable, prefix: str = "") -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for entry in source.iterdir():
        if entry.name == "__pycache__":
            continue
        rel = f"{prefix}{entry.name}"
        if entry.is_dir():
            out.update(_bundle_bytes(entry, rel + "/"))
        else:
            out[rel] = entry.read_bytes()
    return out


def _claim(directory: Path, what: str) -> None:
    """Refuse to touch ``directory`` unless it is empty/new or carries the marker."""
    if directory.exists() and not (directory / _MARKER).is_file():
        if directory.is_dir() and not any(directory.iterdir()):
            return
        raise ResetError(
            f"{what} '{directory}' exists and was not created by the voice-demo reset; "
            "move it away (or pick another workspace) and run the reset again."
        )


def _sync_tree(
    source: Traversable, target: Path, what: str, *, skip: frozenset[str] = frozenset()
) -> bool:
    """Make ``target`` an exact copy of ``source`` (plus the marker); return whether it changed."""
    _claim(target, what)
    wanted = {k: v for k, v in _bundle_bytes(source).items() if k.split("/")[0] not in skip}
    wanted[_MARKER] = b"voice_demo\n"
    have = {k: v for k, v in _tree_bytes(target).items() if k.split("/")[0] not in skip}
    if have == wanted:
        return False
    staging = target.with_name(f".{target.name}.voice-demo-new")
    if staging.exists():
        shutil.rmtree(staging)
    _copy_tree(source, staging, skip=skip)
    (staging / _MARKER).write_bytes(wanted[_MARKER])
    for name in skip:  # keep files the caller restores through a service
        old = target / name
        if old.is_file():
            shutil.copy2(old, staging / name)
    if target.exists():
        shutil.rmtree(target)
    staging.rename(target)
    return True


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def _package_root() -> Path:
    """Return the ``ovid2_pipelines`` directory of the active workspace (on ``sys.path``)."""
    from ovid2.config import pipeline_packages

    ws_root = workspaces.packages_dir()
    if ws_root is not None:
        (ws_root / "ovid2_pipelines").mkdir(parents=True, exist_ok=True)
        pipeline_packages.ensure_workspace_packages_on_path(ws_root)
        return ws_root / "ovid2_pipelines"
    pipeline_packages.ensure_pipeline_packages_on_path()
    shared = pipeline_packages.find_pipeline_packages_dir()
    if shared is None:
        raise ResetError(
            "No shared pipeline-package directory (set OVID2_PIPELINE_PACKAGES_DIR) "
            "and the default workspace has no package root of its own."
        )
    return shared / "ovid2_pipelines"


def _install_package(changed: list[str]) -> Path:
    import importlib

    from ovid2.config import pipeline_packages
    from ovid2.config.fixer_configs import FIXER_YAML
    from ovid2.web.services import builder_svc

    root = _package_root()
    target = root / PIPELINE
    for other in pipeline_packages.all_workspace_package_dirs():
        candidate = other / "ovid2_pipelines" / PIPELINE
        if candidate.exists() and candidate.resolve() != target.resolve():
            raise ResetError(
                f"Pipeline package '{PIPELINE}' already belongs to another workspace "
                f"({candidate}); package names are unique across workspaces."
            )
    source = _bundle() / "pipelines" / "ovid2_pipelines" / PIPELINE
    if _sync_tree(source, target, "Pipeline package", skip=frozenset({FIXER_YAML})):
        changed.append(f"package {PIPELINE} installed at {target}")
    importlib.invalidate_caches()

    shipped = (source / FIXER_YAML).read_text(encoding="utf-8")
    current = target / FIXER_YAML
    if not current.is_file() or current.read_text(encoding="utf-8") != shipped:
        try:
            builder_svc.save_fixers(PIPELINE, shipped, actor=_ACTOR)
        except builder_svc.BuilderError as exc:
            raise ResetError(f"Could not restore {FIXER_YAML}: {exc}") from None
        changed.append(f"{FIXER_YAML} restored (no {FIX['fix']})")
    return target


def _install_pack(changed: list[str], writers: Any) -> Path:
    from ovid2.packs import discovery
    from ovid2.profiles.capture import capture_packs

    target = discovery.folder_packs_dir() / PACK
    if _sync_tree(_bundle() / "pack", target, "Pack folder"):
        changed.append(f"pack {PACK} installed at {target}")
    enabled = capture_packs()
    if PACK not in enabled:
        writers.write_packs([*enabled, PACK], actor=_ACTOR)
        changed.append(f"pack {PACK} enabled")
    discovery.clear_cache()
    return target


def _reset_storage(root: Path, changed: list[str]) -> tuple[Path, Path, Path]:
    _claim(root, "Demo storage root")
    root.mkdir(parents=True, exist_ok=True)
    (root / _MARKER).write_bytes(b"voice_demo\n")
    # ``in/``, ``out/`` and ``health/`` are covered by the root's marker: the input folder
    # must list data files only.
    inp, out = root / "in", root / "out"
    source = _bundle() / "data"
    if _tree_bytes(inp) != _bundle_bytes(source):
        if inp.exists():
            shutil.rmtree(inp)
        _copy_tree(source, inp)
        changed.append(f"input data refreshed at {inp}")
    health = root / "health"
    for folder in (out, health):
        if folder.exists() and any(folder.iterdir()):
            shutil.rmtree(folder)
            changed.append(f"output emptied at {folder}")
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o755)
    return inp, out, health


def _write_resources(root: Path, changed: list[str], writers: Any) -> None:
    from ovid2.profiles.capture import capture_resources

    wanted: dict[str, dict[str, dict[str, Any]]] = {
        "connections": {CONNECTION: {"type": "disc", "args": {"host_path": str(root)}}},
        "addresses": {
            INPUT_ADDRESS: {"connection": CONNECTION, "location": {"path": "in"}},
            OUTPUT_ADDRESS: {"connection": CONNECTION, "location": {"path": "out"}},
            HEALTH_OUTPUT_ADDRESS: {"connection": CONNECTION, "location": {"path": "health"}},
        },
    }
    live = capture_resources()
    for kind, items in wanted.items():
        for name, body in items.items():
            current = (live.get(kind) or {}).get(name) or {}
            if any(current.get(key) != value for key, value in body.items()):
                writers.write_resource(kind, name, body, actor=_ACTOR)
                changed.append(f"{_SINGULAR[kind]} {name} written")


def _write_configs(engine: str, changed: list[str]) -> None:
    from ovid2.web.models import PipelineWrite
    from ovid2.web.services import pipelines_svc

    wanted = {
        ETL_CONFIG: PipelineWrite(
            kind="etl",
            cdm=CDM,
            pipeline=PIPELINE,
            input_address=INPUT_ADDRESS,
            output_address=OUTPUT_ADDRESS,
            tables=["all"],
            transformations=list(TRANSFORMATIONS),
            engine=engine,
            description="Voice demo: load the synthetic clinic into PCORnet tables.",
            allow_overwrite=True,
        ),
        HEALTH_CONFIG: PipelineWrite(
            kind="health",
            cdm=CDM,
            pipeline=PIPELINE,
            input_address=OUTPUT_ADDRESS,
            output_address=HEALTH_OUTPUT_ADDRESS,
            packages=[HEALTH_PACKAGE],
            transformations=[],
            engine=engine,
            description="Voice demo: data-health checks (future dates, keys, links, valuesets).",
            allow_overwrite=True,
        ),
    }
    for name, payload in wanted.items():
        current = pipelines_svc.get_pipeline(name)
        have = current.model_dump() if current is not None else {}
        if current is not None and all(
            have.get(key) == value for key, value in payload.model_dump().items()
        ):
            continue
        try:
            pipelines_svc.write_pipeline(name, payload, actor=_ACTOR)
        except pipelines_svc.PipelineError as exc:
            raise ResetError(f"Could not write run config '{name}': {exc}") from None
        changed.append(f"run config {name} written")


def _write_workflow(changed: list[str]) -> None:
    from ovid2.web.models import WorkflowEdge, WorkflowStep, WorkflowWrite
    from ovid2.web.services import workflows_svc

    payload = WorkflowWrite(
        description="Voice demo: load the clinic data, then check its health.",
        enabled=True,
        steps=[
            WorkflowStep(id="etl", pipeline=ETL_CONFIG, label="Load clinic data", rollback=False),
            WorkflowStep(
                id="health", pipeline=HEALTH_CONFIG, label="Health checks", rollback=False
            ),
        ],
        edges=[WorkflowEdge.model_validate({"from": "etl", "to": "health", "type": "data"})],
    )
    current = workflows_svc.get_workflow(WORKFLOW)
    if (
        current is not None
        and WorkflowWrite.model_validate(
            current.model_dump(by_alias=True, include=set(WorkflowWrite.model_fields))
        ).model_dump()
        == payload.model_dump()
    ):
        return
    try:
        workflows_svc.write_workflow(WORKFLOW, payload, actor=_ACTOR)
    except workflows_svc.WorkflowError as exc:
        raise ResetError(f"Could not write workflow '{WORKFLOW}': {exc}") from None
    changed.append(f"workflow {WORKFLOW} written")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def reset(
    *,
    workspace: str | None = None,
    root: Path | None = None,
    engine: str = ENGINE,
) -> ResetResult:
    """Put the voice demo back to its starting state (idempotent).

    Args:
        workspace: Workspace slug; the active workspace when ``None``. It must
            exist (``default`` always does).
        root: Demo storage root; defaults to :func:`default_root`.
        engine: Engine config / type the run configs use.

    Returns:
        What is in place, plus what this call changed (empty on a no-op).

    Raises:
        ResetError: A directory or package name is taken by something else,
            the workspace does not exist, or a service refused a write.
    """
    ws = workspace or workspaces.active_workspace()
    if ws == workspaces.NO_WORKSPACE:
        raise ResetError("No active workspace (OVID2_WORKSPACE is malformed).")
    with workspaces.use_workspace(ws):
        from ovid2.web.services import workspaces_svc
        from ovid2.web.services.profiles_svc import SvcWriters

        writers = SvcWriters()
        if not workspaces.is_default(ws) and workspaces_svc.get_workspace(ws) is None:
            raise ResetError(f"Workspace '{ws}' does not exist.")
        changed: list[str] = []
        storage = (root or default_root(ws)).resolve()
        pack_dir = _install_pack(changed, writers)
        package_dir = _install_package(changed)
        inp, out, health = _reset_storage(storage, changed)
        _write_resources(storage, changed, writers)
        _write_configs(engine, changed)
        _write_workflow(changed)
    return ResetResult(
        workspace=ws,
        package_dir=package_dir,
        pack_dir=pack_dir,
        root=storage,
        input_dir=inp,
        output_dir=out,
        health_dir=health,
        changed=changed,
    )


def _emit(text: str, *, error: bool = False) -> None:
    """Write one line of the ``python -m`` entry point's output."""
    print(text, file=sys.stderr if error else sys.stdout)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point; return a process exit code."""
    parser = argparse.ArgumentParser(
        prog="python -m ovid2.demo.voice_reset",
        description="Reset the voice demo (package, fix chain, data, addresses, workflow).",
    )
    parser.add_argument("--workspace", help="Workspace slug (default: the active workspace).")
    parser.add_argument("--root", type=Path, help="Demo storage root (default: state dir).")
    parser.add_argument("--engine", default=ENGINE, help=f"Engine (default: {ENGINE}).")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    args = parser.parse_args(argv)
    try:
        result = reset(workspace=args.workspace, root=args.root, engine=args.engine)
    except ResetError as exc:
        _emit(f"voice-demo reset failed: {exc}", error=True)
        return 1
    if args.json:
        _emit(json.dumps(result.as_dict(), indent=2))
        return 0
    _emit(f"Voice demo reset in workspace '{result.workspace}'.")
    for line in result.changed or ["nothing to change (already reset)"]:
        _emit(f"  - {line}")
    _emit(f"Run workflow '{result.workflow}'; output folder {result.output_dir} is empty.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
