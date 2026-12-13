"""Settings for the ``trial_demo`` sample pipeline.

Registers a two-table data model in code, so the sample runs on a bare
installation without adding a CDM to the shipped catalogue.
"""

from __future__ import annotations

from ovid2.cdm.handle import CdmHandle
from ovid2.cdm.registry import register

cdm = "trial_demo_cdm"

_TRIAL_CDM = CdmHandle(
    name=cdm,
    version="1.0",
    composite_keys={"patient": ("PATIENT_ID",), "visit": ("VISIT_ID",)},
    reference_tables=frozenset(),
    id_columns={},
    flavour_of_null=frozenset({"", None}),
    shared_views=(),
)

try:
    register(_TRIAL_CDM)
except ValueError:  # already registered on re-import
    pass
