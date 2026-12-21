"""Settings for the ``voice_demo`` sample pipeline.

The input files are already PCORnet-shaped, so the formatters are
``source_passthrough`` specs and the run skips the map stage.
"""

cdm = "pcornet_7_0"

DEFAULT_PIPELINE_DB_NAME = "VOICE_DEMO"

# Rows that share a complete composite key but differ outside it are held
# out to <table>_key_conflicts (the demo data has none).
DEDUP_ON_CONFLICT = "hold_out"
