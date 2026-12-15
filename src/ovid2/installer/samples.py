"""The sample bundle: synthetic data plus the ``trial_demo`` pipeline.

Shipped in the wheel under ``ovid2/resources/samples/trial`` and copied next
to an installation by :func:`install_samples`. The quick-test deployment and
``ovid2 selftest`` both run it, so there is one set of names.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from ovid2.config import paths

PIPELINE = "trial_demo"
CDM = "trial_demo_cdm"
TABLES: tuple[str, ...] = ("patient", "visit")
TRANSFORMATIONS: tuple[str, ...] = ("format", "deduplicate")
#: Rows each output table holds after de-duplication.
EXPECTED_ROWS: dict[str, int] = {"patient": 40, "visit": 120}

CONNECTION = "ovid2_samples"
INPUT_ADDRESS = "ovid2_samples_in"
OUTPUT_ADDRESS = "ovid2_samples_out"

_BUNDLE = "ovid2.resources.samples.trial"


@dataclass(frozen=True)
class SampleLayout:
    """Where an installed sample bundle lives.

    Attributes:
        root: The bundle directory.
    """

    root: Path

    @property
    def data(self) -> Path:
        """Root of the sample storage account."""
        return self.root / "data"

    @property
    def input(self) -> Path:
        """Folder holding the input CSV files."""
        return self.data / "in"

    @property
    def output(self) -> Path:
        """Folder the sample run writes to."""
        return self.data / "out"

    @property
    def packages(self) -> Path:
        """Directory containing ``ovid2_pipelines/`` (goes on ``sys.path``)."""
        return self.root / "pipelines"


def default_root() -> Path:
    """Return the bundle location of the current installation."""
    return paths.state_dir() / "samples"


def _copy_tree(source: Traversable, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for entry in source.iterdir():
        if entry.name == "__pycache__":
            continue
        if entry.is_dir():
            _copy_tree(entry, target / entry.name)
        else:
            (target / entry.name).write_bytes(entry.read_bytes())


def install_samples(root: Path | None = None) -> SampleLayout:
    """Copy the bundle to ``root`` (idempotent; the input files are refreshed).

    Args:
        root: Target directory; defaults to :func:`default_root`.

    Returns:
        The installed layout.
    """
    layout = SampleLayout(root or default_root())
    bundle = resources.files(_BUNDLE)
    _copy_tree(bundle / "data", layout.input)
    _copy_tree(bundle / "pipelines", layout.packages)
    layout.output.mkdir(parents=True, exist_ok=True)
    return layout


def clear_output(layout: SampleLayout) -> None:
    """Empty the sample output folder, so a run never meets an occupied output."""
    if layout.output.is_dir():
        shutil.rmtree(layout.output)
    layout.output.mkdir(parents=True, exist_ok=True)


def sample_resources(layout: SampleLayout) -> dict[str, dict[str, Any]]:
    """Return the profile fragment (connections + addresses) of the bundle."""
    return {
        "connections": {CONNECTION: {"type": "disc", "args": {"host_path": str(layout.data)}}},
        "addresses": {
            INPUT_ADDRESS: {"connection": CONNECTION, "location": {"path": "in"}},
            OUTPUT_ADDRESS: {"connection": CONNECTION, "location": {"path": "out"}},
        },
    }


def count_output_rows(layout: SampleLayout) -> dict[str, int | None]:
    """Count the data rows of each expected output table (``None`` = missing)."""
    counts: dict[str, int | None] = {}
    for table in TABLES:
        # Exactly the table (``patient`` / ``patient.csv``), never a sibling
        # such as the dedup side table ``patient_key_conflicts``.
        found = sorted(
            p for p in layout.output.glob(f"{table}*") if p.name.split(".", 1)[0] == table
        )
        files = [f for p in found for f in ([p] if p.is_file() else sorted(p.rglob("*.csv")))]
        if not files:
            counts[table] = None
            continue
        total = 0
        for file in files:
            with file.open(encoding="utf-8", errors="replace") as handle:
                total += max(sum(1 for line in handle if line.strip()) - 1, 0)
        counts[table] = total
    return counts
