#!/usr/bin/env python3
"""Build ``resources/health/reference/loinc_class.csv`` for EDC checks 1.16 and 1.20.

One row per LOINC code: its class type (1 laboratory, 2 clinical, 3 claims
attachment, 4 survey) and whether it is a panel (a code that groups other
codes). Sources:

* ``CONCEPT.csv`` and ``CONCEPT_RELATIONSHIP.csv`` of an OMOP vocabulary
  bundle that includes LOINC. A panel is a code that "Panel contains" another.
* Optionally the PCORnet LOINC code-location list (tab separated,
  ``loinc_num`` and ``classtype``), which wins where both know a code.

The result is LOINC content: it follows the LOINC licence and is not part of
the public mirror.

Usage::

    python scripts/build_loinc_class.py --omop-dir material/omop_cdm/v5.3 \
        [--locations loinc_code_location.csv] [--out <file>]
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

DEFAULT_OUT = (
    Path(__file__).resolve().parents[1] / "src/ovid2/resources/health/reference/loinc_class.csv"
)
CLASS_TYPES = {
    "Lab Test": "1",
    "Clinical Observation": "2",
    "Claims Attachment": "3",
    "Survey": "4",
}
PANEL_RELATIONSHIP = "Panel contains"


def read_rows(path: Path) -> csv.DictReader[str]:
    """Return a lower-case dictionary reader over a tab-separated file."""
    handle = path.open(encoding="utf-8", errors="replace", newline="")
    reader = csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
    reader.fieldnames = [name.lower() for name in reader.fieldnames or []]
    return reader


def build(omop_dir: Path, locations: Path | None) -> dict[str, tuple[str, str]]:
    """Return ``{code: (class type, "Y" or "")}``."""
    codes: dict[str, str] = {}
    classes: dict[str, str] = {}
    for row in read_rows(omop_dir / "CONCEPT.csv"):
        if row["vocabulary_id"] == "LOINC":
            kind = CLASS_TYPES.get(row["concept_class_id"])
            if kind is not None:
                codes[row["concept_id"]] = row["concept_code"]
                classes[row["concept_code"]] = kind
    if locations is not None:
        for row in read_rows(locations):
            if row["classtype"].strip():
                classes[row["loinc_num"].strip()] = row["classtype"].strip()
    panels = {
        codes[row["concept_id_1"]]
        for row in read_rows(omop_dir / "CONCEPT_RELATIONSHIP.csv")
        if row["relationship_id"] == PANEL_RELATIONSHIP and row["concept_id_1"] in codes
    }
    return {code: (kind, "Y" if code in panels else "") for code, kind in classes.items()}


def main() -> int:
    """Write the reference file."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--omop-dir", type=Path, required=True)
    parser.add_argument("--locations", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    rows = build(args.omop_dir, args.locations)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["LOINC_NUM", "CLASSTYPE", "PANEL"])
        writer.writerows([code, *rows[code]] for code in sorted(rows))
    panels = sum(1 for _kind, panel in rows.values() if panel)
    print(f"{args.out}: {len(rows)} codes, {panels} panels")
    return 0


if __name__ == "__main__":
    sys.exit(main())
