"""Contract: every packaged characterization spec is valid and self-consistent.

The spec is data that decides what the EDC checks count, so a misspelt field
must fail here and not halfway through a run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from ovid2.cdm.registry import get_cdm
from ovid2.transformations.quality.characterization import (
    cohort_tables,
    load_spec,
    spec_names,
    support_tables,
)

_SCHEMA = (
    Path(__file__).resolve().parents[2]
    / "src/ovid2/resources/schemas/health_characterization.v1.json"
)


@pytest.fixture(params=spec_names())
def spec(request: pytest.FixtureRequest) -> dict[str, Any]:
    """Every packaged spec."""
    return load_spec(str(request.param))


def test_spec_matches_the_schema(spec: dict[str, Any]) -> None:
    """The spec has only the fields the schema knows."""
    schema = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    errors = [
        f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
        for e in jsonschema.Draft202012Validator(schema).iter_errors(spec)
    ]
    assert not errors, "\n".join(errors)


def test_tables_and_keys_exist_in_the_cdm(spec: dict[str, Any]) -> None:
    """Tables, their key and split columns are ones the data model has."""
    cdm = get_cdm(str(spec["cdm"]))
    known = {name.upper() for name in cdm.composite_keys}
    named = {*spec["tables"], *support_tables(spec), *cohort_tables(spec)}
    assert not named - known
    for table, block in spec["tables"].items():
        fields = {name.upper() for name in cdm.load_table_columns(table.lower())}
        used = {*block["key"]["columns"], *block.get("values", {}), *block.get("lookback", [])}
        assert not used - fields, f"{table}: {sorted(used - fields)}"
