---
title: Glossary
summary: Every Ovid2 term in one place, with a link to where it is explained in depth.
audience: [user, researcher, developer, admin]
---

Terms are alphabetical. Each entry links to the page that explains it.

## A–C

Adapter
: The framework strategy a [formatter](#formatter) uses to build a table:
  `source_passthrough`, `semantic_join`, `omop_concept_join`,
  `union_of_specs` or `custom`. → [Formatter specs](../06-authoring/formatters.md)

Address
: *Where* data is read from or written to: a [connection](#connection)
  plus a location (folder path or `DATABASE/SCHEMA`). An address is the
  **exact** location — nothing is ever appended to it.
  → [Storage](../02-concepts/storage.md)

Agent Ovid
: The AI planner — the MCP server (`ovid2 mcp`) and the in-panel
  assistant. It can read through the API and propose actions, never act on
  data directly. → [Assistant & agents](../07-assistant/index.md)

Approval
: A human sign-off that a gated operation (a destructive change, an agent
  reading row values, an agent-requested overwrite) needs before it runs.
  → [Approvals](../07-assistant/approvals.md)

Batch id
: The label of one run's input: the input location's complete Data Space
  path, `<account>/<path>`. A label only — never used to build a path.
  → [Overwrite & batches](../04-running-jobs/overwrite-and-batches.md)

CDM
: Common Data Model — the target table shapes, keys and allowed values
  (`pcornet_7_0`, `omop_5_3`). → [Data models](../02-concepts/cdms.md)

Choose at run time
: A pipeline side (Input or Output) left unbound: the location is asked on
  every run (Submit, the Run dialog, or a workflow's data link).
  → [Pipelines](../03-web-panel/pipelines.md)

Column role
: What an op does to columns — reads, writes, drops rows — declared beside
  each transform, mapper op and fixer. The [navigator](#navigator) uses it
  to draw per-field lineage. → [Extending Ovid2](../09-developers/extending.md)

Composite key
: The columns that identify a row in a CDM table, used to de-duplicate
  (e.g. `PATID` for `DEMOGRAPHIC`).

Connection
: *How* to reach a storage system: type, endpoint, and a reference to its
  secret. Reused by many addresses. → [Storage](../02-concepts/storage.md)

Context rot
: An assistant's answers getting worse in a long chat as the
  conversation nears the model's [context window](#context-window):
  earlier details are lost, or it contradicts or repeats itself. Fix it
  with a new [session](#session-assistant).
  → [Sessions, history & context](../07-assistant/sessions.md#the-context-meter)

Context window
: The most tokens a language model reads per request: system prompt,
  tool catalogue, saved conversation and new message. It is set by the
  LLM connection's `context_window` (default `128000`), and shown by the
  assistant's context meter.
  → [Sessions, history & context](../07-assistant/sessions.md#the-context-meter)

Characterization
: The counts behind the EDC checks and the PCORnet EDC report, saved by an EDC
  checks run as `dcq_characterization`.
  → [Numbers behind the checks](../04-running-jobs/health-checks.md#numbers-behind-the-checks)

Contract test
: A test under `tests/contract/` that enforces a repository-wide
  invariant. → [Invariants](../09-developers/invariants.md)

## D–F

Data Space (ODS)
: Every storage account presented as a tree of folders,
  `/<account>/<path…>`. → [Data Space](../02-concepts/dataspace.md)

DC / EDC check
: A PCORnet Data Characterization check (e.g. *DC 1.01*), run by the
  `health` and `dq_checks` job kinds.
  → [Health checks](../04-running-jobs/health-checks.md)

Dictionary
: A Python mapping of source values to standard values, defined in a
  pipeline's `dictionaries.py` and used by `translate_by_dict`.

Domain pack
: A drop-in bundle (`pack.yaml`) that teaches Ovid2 a data domain — a data
  model, health checks with severities and remediation hints, packages,
  vocabularies, report templates and (pip packs only) operators and fixers.
  PCORnet CDM v7.0 is the built-in reference pack.
  → [Domain packs](../09-developers/domain-packs.md)

Draft job
: A fully specified job that waits, unqueued, until a human presses ▶.
  The assistant hands work to you this way.

Driver
: The code that talks to one storage type (`disc`, `s3`, `snowflake`, …).
  → [Drivers & engines](../10-reference/drivers-engines.md)

DuckFrame
: The lazy, PySpark-shaped DataFrame of the `duckdb` engine
  (`core/engines/_duck_frame.py`). Shared code written against the engine
  DSL runs on it unchanged, and nothing executes until the final write.
  → [Engines](../02-concepts/engines.md)

Engine
: The compute backend: `pyspark`, `databricks_spark`, `snowpark` or
  `duckdb`. Listed under **Connect → Engines** (formerly "Warehouses").
  → [Engines](../02-concepts/engines.md)

Event log
: The append-only `events-<instance_id>.jsonl` file every run writes; the
  live views read it. → [Isolation & events](../02-concepts/isolation-and-events.md)

Fixer
: A reusable data-correction step (e.g. `future_date_to_null`) a pipeline
  opts into per table. → [Fixer chains](../06-authoring/fixers.md)

Flavour of null
: The set of values a CDM treats as "no information" (`NI`, `UN`, `OT`, …).

Formatter
: A spec that builds one CDM table from raw sources.
  → [Formatter specs](../06-authoring/formatters.md)

## H–N

Health check
: A declarative data-quality check — an EDC DC query or an Ovid2-native
  panel (freshness, null rate, orphan keys, …).

Input / Output
: The two sides of a run: the exact [location](#location) it reads from and
  the one it writes to. Every page picks them with the same location picker.
  → [The web control panel](../03-web-panel/index.md)

Instance id
: `YYYYMMDD-HHMMSS-<6hex>`, minted once per run. It names the run's
  containers, network, temp dirs and event log — follow it to trace a run
  anywhere.

Job
: One execution request. It comes from a [pipeline config](#pipeline-config),
  from the Submit page, or from the API.

Kind (run kind)
: The type of job: `etl`, `analysis`, `dq_checks`, `health`, `copy`,
  `move`, or `export`. → [Run kinds](../10-reference/run-kinds.md)

Location
: The panel's word for an [address](#address): a storage account plus the
  exact folder, or `DATABASE/SCHEMA`, a run reads or writes. Saved ones are
  listed on **Storage → Locations**. → [Storage](../02-concepts/storage.md)

Mapper
: A spec listing ops (`translate_by_dict`, `hash_id`, …) that translate
  column values during the map stage. → [Mapper specs](../06-authoring/mappers.md)

MCP
: Model Context Protocol — the standard Agent Ovid uses to expose tools to
  AI clients. → [Agent Ovid (MCP)](../07-assistant/mcp.md)

Navigator
: The web page (**Build → Navigator**) that draws the whole workspace as
  one board — every workflow and saved pipeline across storage, compute and
  algorithms — where you run, pause, resume and edit pipelines, and trace
  every field down to the ordered functions applied to it, with the YAML
  behind each step. → [Navigator](../03-web-panel/navigator.md)

## P–Z

Package trash
: Where a deleted pipeline package goes:
  `$XDG_STATE_HOME/ovid2/trash/pipelines/<name>-<timestamp>/`, with the
  run configs deleted alongside it. Restore it with `mv`.
  → [Navigator](../03-web-panel/navigator.md)

Pause
: Holding a running job at the next table boundary (between checks for
  health runs) until it is resumed or cancelled.
  → [Pause and resume](../04-running-jobs/monitoring.md#pause-and-resume)

Pipeline (package)
: A Python package under `ovid2_pipelines.<name>` holding one source's
  formatters, mappers, dictionaries and fixer chains.
  → [Pipelines](../02-concepts/pipelines.md)

Pipeline config
: A saved, schedulable job template: kind, pipeline, input, output,
  options and trigger. Shown on the web *Pipelines* page.

Report cycle (package)
: A named set of EDC checks for one quarterly release (e.g. `20r1`).

Session (assistant)
: One saved conversation with the in-panel assistant: its messages, a
  generated title and token counters. Sessions are stored on the server,
  reopened from the history menu and found by keyword search.
  → [Sessions, history & context](../07-assistant/sessions.md)

Stager
: The bridge that moves data between an engine and a driver (e.g. Snowpark
  ↔ S3).

Storage account
: The panel's word for a [connection](#connection): how to reach one
  system where data lives. → [Storage & engines](../03-web-panel/storage-and-warehouses.md)

Transform
: A CDM-agnostic DataFrame op (`trim`, `dedup`, `unpivot`, …) from the
  public library. → [Transforms](../06-authoring/transforms.md)

Transform stage
: The optional ETL stage between *deduplicate* and *map* that applies the
  transform chains assigned in `<pipeline>/transforms/assignments.yaml`.
  A pipeline without assignments skips it.
  → [Transforms](../06-authoring/transforms.md#assign-it-to-a-pipeline-recommended)

Trigger
: How a pipeline config starts a job: `manual`, `cron`, `interval` or
  `watch`. → [Scheduling](../04-running-jobs/scheduling.md)

UDF
: A user-defined transform: a declarative computed column
  (`derive_column`, a checked Spark-SQL expression) or chain of library
  functions, run in the *transform* stage. Python UDFs are not supported.
  → [Transforms](../06-authoring/transforms.md#applying-a-udf-from-the-navigator)

Valueset
: The bounded list of allowed values for a CDM column (e.g. PCORnet
  `DX_TYPE`).

Voice mode
: Talking to Agent Ovid instead of typing. Press **Talk** next to the chat
  box; speech is turned into text and answers back into speech by a local
  service (`ovid2 voice serve`), and audio never leaves the host. It keeps
  going with the panel closed and ends when you say "end the conversation".
  → [Voice mode](../07-assistant/voice.md)

Worker
: `ovid2 web-worker`, the daemon that takes queued jobs and runs them.
