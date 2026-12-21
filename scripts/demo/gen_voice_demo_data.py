"""Generate the fixed synthetic data of the voice demo (seeded, deterministic).

Writes four PCORnet-shaped CSV files into
``src/ovid2/resources/samples/voice_demo/data/``:

* ``demographic.csv``: 60 patients.
* ``encounter.csv``: 240 encounters. Exactly :data:`FUTURE_ENCOUNTERS` of
  them carry an ``ADMIT_DATE`` in 2099 (a typo'd year). Their discharge date
  stays in the past, so ``future_date_to_null`` on ``ADMIT_DATE`` alone
  clears ``health.future_date``.
* ``diagnosis.csv``: 480 diagnoses, two per encounter, dated with the true
  (pre-typo) admit date, so DIAGNOSIS never trips the future-date check.
* ``harvest.csv``: the single HARVEST row whose ``REFRESH_ENCOUNTER_DATE``
  is the boundary ``future_date_to_null`` compares against.

Every value is synthetic: no real people, sites or identifiers. Running the
script twice produces byte-identical files (``--check`` verifies that the
committed files match).

Usage::

    .venv/bin/python scripts/demo/gen_voice_demo_data.py          # write
    .venv/bin/python scripts/demo/gen_voice_demo_data.py --check  # verify
"""

from __future__ import annotations

import argparse
import csv
import io
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20261220
PATIENTS = 60
ENCOUNTERS = 240
DX_PER_ENCOUNTER = 2
FUTURE_ENCOUNTERS = 12
FUTURE_YEAR = 2099
#: Last date of real activity, also the HARVEST refresh dates.
REFRESH_DATE = date(2026, 6, 30)
FIRST_ADMIT = date(2024, 1, 1)

OUT_DIR = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "ovid2"
    / "resources"
    / "samples"
    / "voice_demo"
    / "data"
)

_ENC_TYPES = ("AV", "AV", "AV", "ED", "IP", "TH")
_SEX = ("F", "M")
_HISPANIC = ("N", "N", "N", "Y")
_RACE = ("05", "05", "03", "02", "06")
_DX_CODES = (
    "I10", "E11.9", "J06.9", "M54.5", "E78.5", "K21.9",
    "F41.9", "R51.9", "N39.0", "J45.909", "Z00.00", "I25.10",
)  # fmt: skip


def _csv(header: list[str], rows: list[list[str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue()


def build() -> dict[str, str]:
    """Return ``{file name: CSV text}`` for every demo table."""
    rng = random.Random(SEED)  # noqa: S311 — reproducible synthetic data, not security

    demographic: list[list[str]] = []
    patids: list[str] = []
    for i in range(1, PATIENTS + 1):
        patid = f"VD{i:04d}"
        patids.append(patid)
        birth = date(1940, 1, 1) + timedelta(days=rng.randrange(0, 365 * 65))
        demographic.append(
            [patid, birth.isoformat(), rng.choice(_SEX), rng.choice(_HISPANIC), rng.choice(_RACE)]
        )

    span = (REFRESH_DATE - FIRST_ADMIT).days
    future_idx = set(rng.sample(range(ENCOUNTERS), FUTURE_ENCOUNTERS))
    encounter: list[list[str]] = []
    diagnosis: list[list[str]] = []
    dx_id = 0
    for i in range(ENCOUNTERS):
        encid = f"VE{i + 1:05d}"
        patid = patids[rng.randrange(PATIENTS)]
        enc_type = rng.choice(_ENC_TYPES)
        admit = FIRST_ADMIT + timedelta(days=rng.randrange(0, span - 7))
        stay = rng.randrange(1, 7) if enc_type == "IP" else 0
        discharge = admit + timedelta(days=stay)
        shown_admit = admit.replace(year=FUTURE_YEAR) if i in future_idx else admit
        encounter.append([encid, patid, shown_admit.isoformat(), discharge.isoformat(), enc_type])
        for pos, code in enumerate(rng.sample(_DX_CODES, DX_PER_ENCOUNTER)):
            dx_id += 1
            diagnosis.append(
                [
                    f"VX{dx_id:06d}", patid, encid, enc_type, code, "10",
                    admit.isoformat(), "FI", "OD", "P" if pos == 0 else "S",
                ]
            )  # fmt: skip

    refresh = REFRESH_DATE.isoformat()
    harvest = [["DEMO", "Demo Network", "DEMO01", "Voice Demo Clinic", "7.0",
                refresh, refresh, refresh]]  # fmt: skip

    return {
        "demographic.csv": _csv(["patid", "birth_date", "sex", "hispanic", "race"], demographic),
        "encounter.csv": _csv(
            ["encounterid", "patid", "admit_date", "discharge_date", "enc_type"], encounter
        ),
        "diagnosis.csv": _csv(
            [
                "diagnosisid",
                "patid",
                "encounterid",
                "enc_type",
                "dx",
                "dx_type",
                "dx_date",
                "dx_source",
                "dx_origin",
                "pdx",
            ],
            diagnosis,
        ),
        "harvest.csv": _csv(
            [
                "networkid",
                "network_name",
                "datamartid",
                "datamart_name",
                "cdm_version",
                "refresh_demographic_date",
                "refresh_encounter_date",
                "refresh_diagnosis_date",
            ],
            harvest,
        ),
    }


def main(argv: list[str] | None = None) -> int:
    """Write (or ``--check``) the demo CSV files; return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="Fail if the files differ.")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    files = build()
    stale = [
        name
        for name, text in files.items()
        if not (args.out_dir / name).is_file()
        or (args.out_dir / name).read_text(encoding="utf-8") != text
    ]
    if args.check:
        if stale:
            print(f"stale voice-demo data: {', '.join(stale)} (re-run without --check)")
            return 1
        print("voice-demo data is up to date")
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (args.out_dir / name).write_text(text, encoding="utf-8")
        print(f"wrote {args.out_dir / name} ({text.count(chr(10)) - 1} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
