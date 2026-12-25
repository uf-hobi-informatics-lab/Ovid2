Developed and maintained by **OneFlorida+**

**Contacts:**
- Alexander T. Loiacono - atloiaco@ufl.edu
- Abdelali Nouina - abdelali@ufl.edu

Last Updated: 2026-12-22

# Ovid2

> **🚧 Under active development.** Ovid2 is alpha software.
> Interfaces, configuration shapes, and on-disk formats may change without
> notice. Do not point production workloads at it without reviewing the
> [status](#status) section first.

**Ovid2** is a **domain-agnostic data ETL engine**. It reads raw source data
from any supported storage, runs it on any supported compute engine, reshapes
it into a **target data model you describe declaratively** (tables, keys,
value sets, vocabularies, quality checks), and writes the result to the exact
location you choose. Nothing about a domain is hard-coded in the engine — a
domain is a plug-in.

**Healthcare is Ovid2's first and most mature domain, with production-grade
support.** It ships
[PCORnet CDM v7.0](https://pcornet.org/data-driven-common-model/) and
[OMOP CDM 5.3](https://ohdsi.github.io/CommonDataModel/), a PCORnet → OMOP
converter, cross-CDM clinical vocabularies (LOINC, SNOMED, ICD-10-CM,
ICD-9-CM, RxNorm, NDC, OMOP CONCEPT), the **PCORnet EDC data-quality checks**,
clinical fixers, and patient-identifier hashing — the same stack that runs
research-network data refreshes today.

**Trajectory: domain-agnostic.** Every new domain arrives the way PCORnet and
OMOP did — as a data-model directory, vocabularies, mapper/fixer specs and
health checks — without changing the engine, the drivers, or the compute
layer.

Its defining design goal is **isolation between the three axes of an ETL
job — storage, compute, and algorithms** — so each can change without
touching the others:

- **Storage** — a pluggable *driver* layer (disc, S3, Azure Blob, Snowflake,
  Microsoft Access, GCS, Databricks, Postgres, MSSQL).
- **Compute** — a pluggable *engine* layer (PySpark, Databricks, Snowpark, DuckDB),
  decoupled from storage by an `EngineStager` (**engine/storage
  orthogonality**), so any engine can read/write any driver.
- **Algorithms** — declarative formatters, mappers, fixer chains, and a
  general-purpose transforms library that never import a specific CDM or
  engine (**CDM/ETL independence**).

### Domain scope

| Domain-agnostic core (any data) | Healthcare domain pack (shipped, production-grade) |
| --- | --- |
| Drivers, engines, `EngineStager`, the Data Space | PCORnet CDM v7.0 and OMOP CDM 5.3 (YAML under `resources/cdms/`) |
| Formatter / mapper / fixer spec engines, transforms library | PCORnet → OMOP converter (18/18 tables) |
| CDM registry (`CdmHandle`) and semantic layer (vocabularies + bindings) | Clinical vocabularies: LOINC, SNOMED, ICD-10/9-CM, RxNorm, NDC, OMOP CONCEPT |
| Data-health check framework (operators, packages, reports) | PCORnet EDC check packages (`dcq_v7_03`, `20r1`) and clinical fixers |
| Web panel, REST API, MCP server, LLM assistant (typed or voice), scheduler, Navigator, Report Studio | `hash_id` patient-identifier hashing, PHI-aware defaults |

A new domain is a new CDM directory (`resources/cdms/<model>/`), optional
vocabularies and bindings (`resources/semantic/`), and pipeline specs — see
[Data models (CDMs)](src/ovid2/resources/manual/02-concepts/cdms.md) and
[Extending Ovid2 → Add a CDM](src/ovid2/resources/manual/09-developers/extending.md#add-a-cdm).

Around that engine sits an event-driven display layer, a pip/pipx-installable
package, XDG-compliant paths, a **web control panel + JSON API**, an
**MCP server** for AI agents, an optional **LLM assistant** you can type or
talk to (**voice mode**, with speech handled on your own host), the
**Navigator** — a live, workspace-wide board of every workflow and pipeline
across storage ⟂ compute ⟂ algorithms, where you run, pause at a table
boundary, resume and edit pipelines and trace every field to the functions
applied to it — a
**Report Studio** for designing, sharing and exporting research reports from
finished runs, and a systemd
deployment story. Everything is **lazy end-to-end**: nothing materializes
until the single terminal write at the end of a run.

**Agent Ovid** is a specialized LLM **harness** for driving Ovid2. It is the
untrusted planner (the MCP server, `src/ovid2/mcp/`, and the in-panel
assistant): it may only *read* through a typed HTTP capability API and
*propose* actions a human approves; it never touches a credential, storage
handle, or pipeline module. The trusted API authorizes, audits, and gates
every request; only the executor tier dereferences secrets. See
[Architecture at a glance](#architecture-at-a-glance).

## Status

This repository ships the complete engine, the web control panel, the MCP
server, the LLM assistant, two generic pipeline packages
(`example_pcornet` and `pcornet_to_omop`), and the PCORnet EDC check
library. Site-specific pipeline packages are maintained separately by each
deploying organization (see [Pipelines](#pipelines-adapters-mappers--fixes)).

| Area | State |
| --- | --- |
| Engine, drivers, engines, formatters, mappers, fixers, transforms | Feature-complete, alpha |
| Web control panel + JSON API + MCP server | Feature-complete, alpha |
| Web authentication (OIDC SSO + RBAC) | Implemented, **on by default** outside dev instances |
| LLM assistant (general + System 1) | Implemented, **off until you configure a model** |
| Voice mode (local Whisper + Kokoro sidecar, generative-UI cards) | Implemented, **off until you enable it** |
| Navigator (workspace board, run history, pause / resume, field-level lineage, declarative UDFs) | Implemented, alpha |
| Report Studio (reports, charts, themes, sharing, exports) | Implemented, alpha |
| Native drivers | `disc`, `s3`, `azure_blob`, `snowflake`, `access`; the rest run through a legacy adapter |
| Version | `0.1.0` (pre-1.0; no stability guarantees) |

## Table of contents

- [Quick start](#quick-start)
- [Concepts & glossary](#concepts--glossary)
- [Architecture at a glance](#architecture-at-a-glance)
- [The ETL workflow (five stages)](#the-etl-workflow-five-stages)
- [Design choices](#design-choices)
- [Subsystems](#subsystems)
- [Tech stack](#tech-stack)
- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Installation](#installation)
- [Running Ovid2](#running-ovid2)
- [Pipelines, adapters, mappers & fixes](#pipelines-adapters-mappers--fixes)
- [Data health & EDC checks](#data-health--edc-checks)
- [Web control panel & MCP](#web-control-panel--mcp)
- [LLM assistant](#llm-assistant)
- [Navigator](#navigator)
- [Report Studio](#report-studio)
- [Scheduling & the worker](#scheduling--the-worker)
- [Testing](#testing)
- [Documentation](#documentation)
- [Contributing & security](#contributing--security)
- [License](#license)

## Quick start

**No Docker?** The fastest way to see Ovid2 work is the Docker-less local
run: `ovid2 etl --local` runs the whole pipeline in-process on a `local[*]`
Spark session, disc → disc. It needs only the `[spark]` extra plus a JDK.
Follow [`docs/quickstart-local.md`](docs/quickstart-local.md).

The full, containerised path:

```bash
# 1. Install the console script (developer or operator)
pipx install .                 # or: uv tool install .

# 2. Bootstrap the XDG config tree and diagnose the environment
ovid2 init
ovid2 doctor

# 3. Build the Spark image (one-time)
ovid2 image build

# 4. Run one pipeline for one batch (each address is the exact folder
#    read / written; --overwrite to replace an occupied output)
ovid2 etl \
    --input_address  disc_input \
    --output_address disc_output \
    --pipeline example_pcornet --batch_id inbox/2024_01 \
    --tables all --transformations all

# 5. Watch it live (in another terminal)
ovid2 watch
```

Prefer a UI? `ovid2 web` serves a control panel at `http://127.0.0.1:8090`
where you can submit, monitor, and schedule runs (start `ovid2 web-worker`
alongside it to execute queued jobs).

## Concepts & glossary

Ovid2 has grown several nouns. This is the disambiguation table — skim it
once and the rest of the doc reads cleanly.

| Term | What it is |
|---|---|
| **Pipeline** | A data-source package under `pipelines/ovid2_pipelines/<name>/` — its formatter specs, dictionaries, fixer chain, and settings. |
| **Pipeline config / kind** | A persisted, schedulable job template. Its **kind** (`etl`, `analysis`, `dq_checks`, `health`, `copy`, `move`, plus the job-only `export`, `workflow_storage`, `workflow_probe`) comes from the run-kind registry (`src/ovid2/run_kinds.py`). |
| **CDM** | Common Data Model — the *target shape* (`pcornet_7_0`, `omop_5_3`). Authored as a YAML tree under `resources/cdms/`; the ETL engine never imports a CDM module (P10). |
| **Formatter (spec)** | A YAML/dict declaration of how to build one CDM table from raw sources, via a framework **adapter**. |
| **Mapper (op)** | A declarative value-translation step (`translate_by_dict`, `hash_id`, …) applied during the map stage. |
| **Fixer** | A reusable post-map repair plugin (e.g. `future_date_to_null`) opted into via a pipeline's fixer chain. |
| **Transform** | A CDM-agnostic DataFrame op (`trim`, `dedup`, `unpivot`, `random_sample`, …) composed into named, reusable chains. |
| **Health check** | A declarative data-quality check (PCORnet EDC `DC x.yy` or an Ovid2-native panel) grouped into report-cycle packages. |
| **Connection** | *How* to reach a system (credential-heavy, reusable) — e.g. a Snowflake account, an S3 bucket. |
| **Address** | *Where* in a connection — the **exact** folder / bucket prefix / `DATABASE/SCHEMA` the data is read from or written to (nothing is appended to it). |
| **Engine** | The *compute* backend: `pyspark`, `databricks_spark`, `snowpark`, or `duckdb` (in-process, single container). |
| **Driver** | The *storage* backend: `disc`, `s3`, `azure_blob`, `snowflake`, `access`, `gcs`, `databricks`, `postgres`, `mssql`. |
| **Stager** | The seam that moves data between an engine and a driver (Spark = pass-through; Snowpark = per-backend staging strategy). |
| **Instance id** | `YYYYMMDD-HHMMSS-<6hex>` — minted once per run and threaded end-to-end; the single correlation key across every tier and the event log. |
| **ODS (Data Space)** | Every storage account as a tree of plain directories, `/<account>/<path…>`; a folder's full path is the batch id of a run reading it. |
| **Draft job** | A fully-specified run that is *not* queued until a human presses ▶ (how the assistant hands work to you). |

## Architecture at a glance

Ovid2 enforces a **three-tier trust split** (untrusted planner → trusted API
→ executor), plus a
Dockerized Spark cluster that does the heavy lifting. Each diagram below is a
rendered image (source under [`docs/diagrams/`](docs/diagrams); expand
*Mermaid source* to edit) followed by a one-paragraph description.

> One correlation key rules them all: the **instance id** is minted when a run
> is submitted and flows verbatim into the `web_jobs` row → the
> `OVID2_INSTANCE_ID` env var → the container name (`ovid2-driver-<id>`) →
> the event log (`events-<id>.jsonl`) → the live web view. If you can see the
> instance id, you can trace the run everywhere.

### 1. System component map

The big picture: who lives where, and who is allowed to talk to whom.

![System component map](docs/diagrams/01-component-map.png)

<details>
<summary>Mermaid source (editable) — also available as <a href="docs/diagrams/01-component-map.svg">SVG</a></summary>

```mermaid
flowchart TB
    subgraph AGENT["Agent tier — untrusted planner"]
        MCP["ovid2 mcp<br/>(MCP server)"]
    end

    subgraph API["API tier — trusted gateway (no plaintext secrets)"]
        WEB["ovid2 web<br/>(FastAPI + HTMX + JSON API)"]
        DB[("scheduler.db<br/>web_jobs / web_pipelines / web_audit")]
        BROKER["_broker.py<br/>short-lived 'ovid2 tools' subprocess<br/>(probes / storage browse)"]
        ODS["Data Space<br/>/&lt;account&gt;/&lt;path&gt; browse · sample · export"]
        REPORTS["Report Studio<br/>layouts over report sources"]
    end

    subgraph EXEC["Executor tier — dereferences credentials, least-privilege"]
        WORKER["ovid2 web-worker<br/>(poll + cron/interval/watch dispatch)"]
        CLI["ovid2 etl / tools copy|move / health<br/>(host CLI)"]
        LLM["LLM assistant executor<br/>python -m ovid2.llm<br/>(GET-only token, proposals)"]
        subgraph CLUSTER["Per-invocation engine container(s)"]
            MASTER["driver (pyspark · duckdb · snowpark · databricks_spark)<br/>runs the container-mode pipeline"]
            WORKERS["N Spark workers<br/>(Spark engines only)"]
        end
    end

    STORE[("Storage backends<br/>disc · s3 · azure_blob · snowflake<br/>gcs · databricks · postgres · mssql · access")]
    EVENTS[["events-&lt;id&gt;.jsonl<br/>(append-only event log)"]]

    MCP -- "HTTP only" --> WEB
    WEB --> DB
    WEB --> BROKER
    WEB --> ODS
    WEB --> REPORTS
    WEB -->|spawn, scoped env| LLM
    LLM -- "HTTP only (GET)" --> WEB
    ODS -.->|metadata via broker| BROKER
    BROKER -.->|scoped, one-shot| STORE
    WORKER -->|claim queued jobs| DB
    WORKER -->|spawn subprocess<br/>allow-listed env + instance id| CLI
    WORKER -->|ingest report sources on finalise| REPORTS
    CLI -->|docker compose up<br/>scoped secret mounts + nss overlay| CLUSTER
    MASTER --> WORKERS
    MASTER <-->|AlgorithmRegistry → engine → stager → driver| STORE
    MASTER --> EVENTS
    EVENTS -->|byte-offset tail + SSE| WEB
    EVENTS --> RENDER["renderers:<br/>tui · json_file · email_digest · plain_log"]
```

</details>

- **Agent tier** (`src/ovid2/mcp/`) speaks *only* the typed HTTP API — it
  imports no secret, driver, connection, or pipeline module.
- **API tier** (`src/ovid2/web/`) authorizes, audits, and gates, but never
  resolves a plaintext secret in a request handler. Credential-bearing probes
  and directory listings go through a short-lived `ovid2 tools …` subprocess
  (`_broker.py`).
- **Executor tier** (`cli` / `core` / `drivers`) is the only place that
  dereferences credentials. Every executor subprocess the web tier or worker
  spawns gets an allow-listed environment and a private, scoped secrets
  directory (see *Control plane vs data plane* below).
- The legacy in-process `scheduler/service.py` is **parked for rollback** —
  the live scheduling path is the web-worker (see diagram 3).

#### Control plane vs data plane

Alongside the trust tiers, every operation is classified by **plane**:

| Plane | What it covers | Returns row values? |
|---|---|---|
| **Control** | Configuration, metadata, credential probes, listings (names, sizes, schemas, table metadata) | Never |
| **Row access** (data) | Engine-less reads: `sample_rows`, `iter_rows`, `count_rows`, table export | Yes |
| **Data plane** (data) | Engine reads and writes (`read` / `write` / `create_complementary_tables`) | Yes |

- **One driver, three views.** `Driver` stays the single concrete class per
  peripheral, but callers take a narrowed view through the `DriverControl`,
  `DriverRowAccess` or `DriverDataPlane` protocols, using the factories
  `control_driver` / `row_access_driver` / `data_driver` in
  `drivers/registry.py`. Control-tier code (web, MCP, Data Space browsing,
  overwrite checks, probes) never calls a row or data-plane method.
- **Scoped executor secrets.** Each executor subprocess (broker probes and
  browsing, worker jobs, engine tests, the LLM executor) runs with a private
  `0700` `OVID2_SECRETS_DIR` that holds `0600` copies of only the secrets its
  connections, addresses, engine and pipeline salt need. `OVID2_SECRETS_FILE`
  and the MCP / assistant tokens are always stripped. Inside containers the
  granted files are mounted at `/ovid2-scoped-secrets`.
- **Two-step roll-out.** `OVID2_SECRETS_SCOPE_MODE=warn` (the default) still
  resolves an out-of-scope read but logs a warning naming it. `enforce` makes
  the scope exclusive and hides the real `secrets.d` (tmpfs) in the driver
  container and in every Spark master and worker.
- **Full-table exports run in a container.** `ovid2 tools export-table` with
  no `--limit`, or a limit above `$OVID2_EXPORT_MAX_ROWS`, runs in a single
  driver container. Small synchronous downloads, samples and counts stay on
  the host (still scoped) to keep latency low.
- **Agents need approval to read rows.** For `mcp:` / `llm:` principals,
  Data Space sample, export, export jobs and job artifacts return
  `202 awaiting_approval` (action `dataspace.agent_row_access`). Each approval
  is single-use and covers one table. Metadata (describe, count, listing)
  stays open to agents, and human users are unaffected.
- **Spark capability is declared.** `Driver.spark_capable` is `False` for the
  DuckDB-only hybrid drivers, so pairing one with `pyspark` is refused at plan
  time rather than failing mid-run.

On the host, scoping gives least authority by construction, but it is not a
sandbox: host subprocesses still run as the web tier's uid. Containers under
`enforce` are real isolation, because nothing outside the grant is mounted.

### 2. Submit → execute (sequence)

What happens between clicking "submit" and rows landing in the warehouse.

![Submit to execute (sequence)](docs/diagrams/02-submit-sequence.png)

<details>
<summary>Mermaid source (editable) — also available as <a href="docs/diagrams/02-submit-sequence.svg">SVG</a></summary>

```mermaid
sequenceDiagram
    participant U as Operator / Agent
    participant W as ovid2 web (API)
    participant J as jobs_svc
    participant DB as web_jobs
    participant K as web-worker
    participant C as ovid2 etl (container)
    participant E as events-{id}.jsonl

    U->>W: POST /api/v1/runs
    W->>J: submit() (validate + engine/driver compat)
    J->>DB: INSERT status=queued, mint instance_id
    W-->>U: { job_id, instance_id, status: queued }
    loop worker tick
        K->>DB: claim_next_queued() (queued → running)
    end
    K->>C: Popen(ovid2 etl …, env: OVID2_INSTANCE_ID)
    C->>E: instance.started / table.* / engine.metrics
    E-->>W: SSE + byte-offset tail (live canvas)
    C-->>K: exit code
    K->>DB: mark_terminal (done / failed / cancelled)
```

</details>

State machine: `queued →(claim) running →(exit 0) done`; `→(exit≠0) failed`;
`→(SIGTERM) cancelled`; a worker crash re-fails orphaned `running` rows on the
next start.

### 3. What triggers a run

Four independent entry points, one queue.

![What triggers a run](docs/diagrams/03-triggers.png)

<details>
<summary>Mermaid source (editable) — also available as <a href="docs/diagrams/03-triggers.svg">SVG</a></summary>

```mermaid
flowchart LR
    MCP["MCP submit_run"] --> SUBMIT
    UI["Web /submit (manual)"] --> SUBMIT
    subgraph WK["web-worker clock (every tick)"]
        CRON["cron / interval<br/>(croniter → next_fire_at)"]
        WATCH["watch<br/>(scan for new batch folders)"]
    end
    CRON --> SUBMIT
    WATCH --> SUBMIT
    SUBMIT["jobs_svc.submit()"] --> Q[("web_jobs (queued)")]
    Q --> RUN["worker claims → ovid2 etl"]
```

</details>

`cron`/`interval` fire on the worker's clock (evaluated with `croniter`);
`watch` fires when the worker sees a new `<pipeline>/<batch>` folder appear.
All four converge on `jobs_svc.submit()` and the same queue.

### 4. Host mode vs container mode + isolation

`ovid2 etl` behaves differently depending on whether it is already inside the
Spark image (detected via `/.dockerenv`).

![Host mode vs container mode + isolation](docs/diagrams/04-host-container.png)

<details>
<summary>Mermaid source (editable) — also available as <a href="docs/diagrams/04-host-container.svg">SVG</a></summary>

```mermaid
flowchart TB
    START["ovid2 etl main()"] --> COMPAT{"engine/driver<br/>compatible?"}
    COMPAT -- no --> ABORT["abort rc=2 (before any cluster)"]
    COMPAT -- yes --> MODE{"/.dockerenv<br/>present?"}
    MODE -- no --> HOST["HOST MODE"]
    MODE -- yes --> CONT["CONTAINER MODE"]

    subgraph HOST_STEPS["Host: build the isolated cluster"]
        H1["OvidInstance():<br/>unique id · network · temp/work/logs dirs"]
        H2["build_disc_mounts + scoped secret mounts + nss overlay"]
        H3["docker compose up (master + N workers)"]
        H4["docker run driver → spark-submit"]
    end

    HOST --> H1 --> H2 --> H3 --> H4 --> CONT
    CONT --> PIPE["run the 5-stage pipeline (diagram 5)"]
```

</details>

Every invocation gets its own instance id, compose file, Docker bridge
network, temp/work/logs directories, secret scope, and event-log path, so
concurrent runs never clobber each other. A per-container `nss-wrapper`
overlay lets the container run as your uid/gid while still reading the
mode-`0600` secret mounts.

### 5. The five-stage lazy pipeline

Inside the container, one Spark plan per table, one write per pipeline.

![The five-stage lazy pipeline](docs/diagrams/05-five-stage.png)

<details>
<summary>Mermaid source (editable) — also available as <a href="docs/diagrams/05-five-stage.svg">SVG</a></summary>

```mermaid
flowchart LR
    RAW["Raw input"] --> FMT["format<br/>(adapter + sources + joins)"]
    FMT --> DED["deduplicate<br/>(salted dropDuplicates,<br/>key conflicts held out)"]
    DED --> TRN["transform<br/>(assigned chains / UDFs)"]
    TRN --> MAP["map<br/>(mapper ops)"]
    MAP --> FIX["fix<br/>(fixer chain)"]
    FIX --> WRITE["write() / persist()<br/>← the ONLY materialization"]

    CDM["CDM handle<br/>(cdm.registry)"] -.-> FMT
    SEM["Semantic registry<br/>(vocabularies / bindings)"] -.-> FMT
    ENG["Engine → Stager → Driver"] -.-> WRITE

    classDef term fill:#eef,stroke:#557;
    class WRITE term;
```

</details>

The whole plan is **lazy end-to-end** — nothing materializes until the
terminal `write()` (Spark) / `persist()` (staged engines like Snowpark). The
CDM handle and semantic registry feed the format stage without the engine
ever importing a CDM module. The engine→stager→driver seam is where compute
(PySpark/Snowpark) and storage (disc/s3/…) become orthogonal.

#### Algorithms ⟂ compute ⟂ storage

Three handlers, two seams, three guarantees.

| Axis | Handler (one entry point) | What it holds |
|---|---|---|
| **Algorithms** | `ovid2.algorithms.registry.AlgorithmRegistry` | formatters (adapters), the deduplicator, mapper ops, fixers, transforms, health checks — a facade over each kind's own registry |
| **Compute** | `ovid2.core.engines.registry` (`ENGINE_TYPE_MAP`) | `pyspark`, `databricks_spark`, `duckdb`, `snowpark` |
| **Storage** | `ovid2.drivers.registry` (`DRIVERS`) | disc, s3, azure_blob, gcs, snowflake, databricks, postgres, mssql, access |

- **Seam 1 — algorithms ↔ compute:** `ovid2.core.engines.dsl` /
  `protocols.py`. Algorithms call portable column functions and DataFrame
  methods; the active engine implements them (`core/engines/surface.py`).
- **Seam 2 — compute ↔ storage:** `EngineStager`. The engine moves data to
  and from any driver (natively, or through the Arrow bridge). Algorithms
  read through a resolved `SourceHandle` handed to them in their context.

Guarantees:

1. **Import contract.** Nothing under `formatters/`, `mappers/`,
   `transforms/`, `transformations/` or `algorithms/` imports `pyspark` /
   `snowflake` / `duckdb`, a concrete engine module, `ovid2.drivers` or
   `ovid2.connections` — not even lazily
   (`test_algorithms_engine_and_storage_free.py`). Pipeline code resolves
   algorithms only through the facade (`test_algorithm_registry_complete.py`).
2. **Plan-time capability check.** Every algorithm declares the engine
   capabilities it uses (`requires`, AST-checked); every engine declares
   `capabilities()`. `ovid2 etl` (exit `2`) and `jobs_svc.submit()` (HTTP
   400) refuse a run whose steps need a capability the engine lacks —
   before any cluster starts or any job is queued. See
   [`docs/engines.md`](docs/engines.md) → *Capabilities*.
3. **Conformance matrix.** Every algorithm runs on every engine that covers
   its `requires` against a fixture with expected rows
   (`tests/integration/test_algorithm_conformance.py`, marker
   `conformance`), and every engine × driver pair runs one pipeline end to
   end (`tests/integration/io_matrix/`).

### 6. Event bus & live display

Pipeline code never prints — it emits typed events; everything else
subscribes.

![Event bus and live display](docs/diagrams/06-event-bus.png)

<details>
<summary>Mermaid source (editable) — also available as <a href="docs/diagrams/06-event-bus.svg">SVG</a></summary>

```mermaid
flowchart LR
    PIPE["Pipeline stages"] -->|typed events| BUS["JsonlEventBus"]
    SAMP["metrics sampler thread<br/>(500ms Spark / 5s Snowpark)"] -->|engine.metrics| BUS
    BUS --> LOG[["events-&lt;id&gt;.jsonl"]]
    LOG --> TUI["ovid2 watch (TUI)"]
    LOG --> JSON["json_file"]
    LOG --> MAIL["email_digest"]
    LOG --> WEBT["web: byte-offset tail"]
    LOG --> SSE["web: engine.metrics SSE"]
    SSE --> D3["live D3 canvas<br/>(pulse / executors / throughput / gantt)"]
```

</details>

The JSONL log is append-only, mode `0600`, and bind-mounted at the same
absolute path inside and outside the container, so host renderers and the web
tier read exactly what the pipeline wrote. A daemon sampler thread emits cheap
`engine.metrics` heartbeats that drive the "cooking" live view.

Every engine runs a pipeline's tables **one at a time**. On entering each
stage of a table, `core/pipeline.py` emits a `stage.progress` *enter* event
(`stage_entered`, with `extra.lazy` for steps that only build the lazy plan),
so the run console and the navigator show the real chain and never present lazy
plan time as work. Between tables (and between health checks) every loop
calls `core.pause.gate`: an operator **pause** (`POST /api/v1/jobs/{id}/pause`,
mirrored by the worker to a `{WORK_DIR}/pause-<id>` flag file) holds the run
at the next table boundary and emits a run-level `stage="paused"` event;
resume and cancel work while paused.

## The ETL workflow

The core pipeline is five transforming stages plus the write: one lazy plan per
table, one write per pipeline:

```
┌─────────────┐    ┌─────────────┐    ┌───────────────┐    ┌─────────────┐    ┌─────────────┐    ┌─────────────┐    ┌─────────────┐
│  Raw Data   │───>│   Format    │───>│  Deduplicate  │───>│  Transform  │───>│     Map     │───>│     Fix     │───>│   Upload    │
│  (Input)    │    │             │    │               │    │             │    │             │    │             │    │  (Output)   │
└─────────────┘    └─────────────┘    └───────────────┘    └─────────────┘    └─────────────┘    └─────────────┘    └─────────────┘
```

1. **Format** — apply the pipeline's declarative spec (adapter + sources +
   joins + projection) to produce a CDM-shaped DataFrame.
2. **Deduplicate** — collapse exact-duplicate rows lazily via a salted
   `dropDuplicates` (skew-relief; see `DEDUP_SALT_BUCKETS`). Rows that share
   a complete key but differ elsewhere are never kept arbitrarily: they follow
   `DEDUP_ON_CONFLICT` (`hold_out` by default, or `keep_least`) and are
   written beside the table as `<table>_key_conflicts`.
3. **Transform** — run the declarative transform chains / UDFs assigned in
   `<pkg>/transforms/assignments.yaml` (no-op when nothing is assigned).
4. **Map** — apply the pipeline's mapper ops (`translate_by_dict`,
   `translate_by_concept`, `hash_id`, `case_map`, `regex_replace`, `literal`,
   `passthrough`, `legacy_select`, `apply_transforms`) to translate source values to standard
   vocabularies.
5. **Fix** — apply the pipeline's chain of common fixes plus any
   pipeline-specific fixes.
6. **Upload** — write to the output address (any of the nine drivers; disc
   for tests and local runs).

Beyond the ETL, Ovid2 also ships these run kinds / surfaces:

| Kind / surface | What it does |
|---|---|
| **`analysis`** | Reuse the pipeline with the analysis transformer chain (`monthly_counts`, `distinct_values`, `raw_distinct_values`). |
| **`dq_checks`** | PCORnet EDC data-characterization checks selected by **report cycle** (e.g. `dcq_v7_03`). |
| **`health`** | Data-health / EDC checks selected by cycle, part, or explicit check id; produces a browsable report. |
| **`copy` / `move`** | Driver-native one-shot table moves between any two addresses (no transformation; `--tables all` for self-describing sources such as Access). |
| **`export`** | Background full-table export of one Data Space table to csv / xlsx (created from the Data Space table page; runs in a driver container). |
| **`workflow_storage`** | Whole-table snapshot / restore / drop at one address, queued by a workflow run to back up an occupied output and roll it back on failure (job-only). |
| **`workflow_probe`** | Numbers-only data probe a workflow condition reads (row counts / filtered counts behind `sql_expr_guard`; job-only). |
| **`tools raw_upload`** | Ship raw pipeline files to the output address as-is. |
| **`web` / `web-worker` / `mcp`** | The control panel, its dispatcher, and the agent server. |

Every kind is one `KindSpec` entry in the run-kind registry
(`src/ovid2/run_kinds.py`); the web panel, worker, and CLI all read it.

## Design choices

The invariants that shape the codebase. Each is a deliberate choice, most of
them enforced by a contract test.

| Choice | What it buys |
|---|---|
| **Declarative formatters** | Tables are built from YAML/dict specs picking a framework-level adapter; hand-written `custom` classes are the rare exception, not the rule. |
| **Lazy end-to-end** | No `.collect()`/`.toPandas()`/intermediate writes in the pipeline; nothing materializes until the single terminal write. Enforced by contract tests. |
| **Display isolation** | Pipeline code emits typed events on an EventBus; renderers subscribe. Pipeline modules never import `display/`. |
| **Pluggable compute** | Engines (PySpark / Databricks Connect / Snowpark / DuckDB) sit behind `EngineSession` / `EngineFunctions` protocols; only engine modules may import a compute SDK. |
| **Pluggable storage** | Nine peripherals behind one `Driver` protocol; an `EngineStager` keeps engine and storage orthogonal (any engine ↔ any driver). |
| **CDM/ETL independence** | The engine never imports a CDM module — table lists, keys, valuesets, and shared views live on a `CdmHandle` authored as YAML. |
| **Trust separation** | Untrusted agent (MCP / assistant) → trusted API (web) → executor (CLI/core/drivers); only the executor dereferences secrets, and each executor subprocess sees only the secrets it is scoped to. Destructive operations, and agent reads of row values, require human approval. |
| **Control / data plane split** | Control-tier code (web, MCP, probes, listings) only touches metadata. Anything that returns row values goes through the row-access or data-plane driver views. |
| **Multiple control surfaces** | CLI **+** web control panel + JSON API **+** MCP server **+** in-panel LLM assistant, all over the same job model. |
| **XDG paths** | Config, secrets, runtime state, material, and data all resolve through XDG (with legacy paths honoured inside the Docker image). |
| **Installable & operable** | PEP 621 wheel, `pipx install .`, src-layout package + PEP 420 namespace pipelines, `ovid2 <cmd>` console script, systemd units. |
| **Enforced conventions** | `ruff`, `mypy --strict`, `pytest` markers, `pre-commit`, and a `tests/contract/` suite that fails the build on any invariant violation. |

## Subsystems

### Compute engines

Engines live in `src/ovid2/core/engines/` (concrete classes, the only place
allowed to `import pyspark` / `import snowflake.snowpark`) with a web-safe
config mirror at `src/ovid2/config/engines.py`. Registered types:
`pyspark`, `databricks_spark`, `snowpark`, `duckdb`. The pipeline talks to
`EngineSession` / `EngineFunctions` protocols and routes storage through an
`EngineStager`, so the choice of engine is orthogonal to the choice of
storage backend. A plan-time compatibility gate refuses incompatible pairings
(e.g. Snowpark against a peripheral it cannot stage) before any cluster spins
up. Enforced by `tests/contract/test_no_pyspark_outside_engine.py` and
`test_engine_registry_complete.py`.

Snowpark staging strategies (Snowflake ↔ disc / s3 / azure_blob / databricks /
gcs) live under `src/ovid2/drivers/snowflake/staging/`.

**DuckDB** (`--engine duckdb`) runs the same pipeline in-process on a lazy,
PySpark-shaped `DuckFrame`, so no Spark cluster is needed. A run is one driver
container sized from the host (75% RAM, all CPUs). Like every engine, it runs
tables one at a time so each table gets the whole machine; *Workers* only
sizes a Spark cluster.
Shared code imports column functions from `ovid2.core.engines.dsl`, so fixers,
mapper ops and transforms run unchanged. Guide: [Engines](src/ovid2/resources/manual/02-concepts/engines.md).

### Drivers & connections

Every storage peripheral is a `Driver` (`src/ovid2/drivers/`). One class
covers three planes, and callers take a narrowed protocol view of it:

| Plane | Protocol / factory | Methods |
|---|---|---|
| Control | `DriverControl` / `control_driver` | credentials, probe, listings, `describe_table`, container requirements |
| Row access | `DriverRowAccess` / `row_access_driver` | `sample_rows`, `iter_rows`, `count_rows` (no engine needed) |
| Data plane | `DriverDataPlane` / `data_driver` | engine `read` / `write` |

The per-plane method sets in `drivers/registry.py` are what the contract
tests check. Nine types are registered in `drivers/registry.py::DRIVERS`:

| Native drivers | Legacy-adapter (hybrid) drivers |
|---|---|
| `disc`, `s3`, `azure_blob`, `snowflake`, `access` | `gcs`, `databricks`, `postgres`, `mssql` |

The four hybrid types run through `LegacyDriverAdapter` today and declare
`spark_capable = False`, so they are DuckDB-only. Pairing one with `pyspark`
is refused at plan time. If a native driver fails to import, Ovid2 logs a
warning instead of silently falling back to the legacy adapter. Native ports
land per type. **Connections** (`src/ovid2/connections/`) are the reusable
credential-bearing endpoints; **addresses** are cheap views onto them.
Connections and drivers are top-level packages (not under `core`) so the web
and MCP tiers can import them without violating the pipeline-import contract.

The **`access`** driver reads Microsoft Access `.accdb` / `.mdb` files through
UCanAccess (JDBC). The jars and a custom Spark JDBC dialect (which fixes
UCanAccess's double-quoted-identifier behaviour) are baked into the Docker
image; host-side table listing uses the optional `access` extra
(`JPype1`, `jaydebeapi`). Sources like Access are *self-describing*, so
`copy` / `move` accept `--tables all`.

### CDM registry

CDMs are authored as YAML trees under `src/ovid2/resources/cdms/<cdm>/`
(`cdm.yaml` + `tables/*.yaml` + `valuesets/*.yaml`). Registered handles:
`pcornet_7_0` (default), `omop_5_3`, plus three lightweight pipeline-family
handles (`ovid2_pipeline_veritas_v1`, `_nursing_v1`, `_tumor_v1`). Add a CDM by
dropping a YAML directory and a five-line handle module. The ETL engine never
imports a CDM module — everything flows through `ovid2.cdm.registry`.

### Semantic layer

Cross-CDM clinical vocabularies (OMOP CONCEPT, LOINC, SNOMED, ICD-10-CM,
ICD-9-CM, RxNorm, NDC) live under `src/ovid2/resources/semantic/`
(`vocabularies/*.yaml` + `bindings/<cdm>.yaml`) and self-register at import
time. They back the `semantic_join` formatter adapter and the
`translate_by_concept` mapper op. Extract a slice from the OMOP CONCEPT bundle
with `ovid2 tools import-vocabulary`.

### Transforms library

`src/ovid2/transforms/` is a CDM-agnostic, pipeline-type-free menu of
**33 lazy DataFrame ops** — formatting (`trim`, `to_upper`, `pad`,
`normalize_whitespace`, …), correction (`clamp`, `null_if`,
`standardize_null`, `coalesce_columns`, …), reshape (`pivot`, `unpivot`,
`explode`, `reduce`, …), and sampling (`random_sample`, `stratified_sample`,
`head_by_group`, …). Ops compose into named YAML chains (shared under
`resources/transforms/`, per-pipeline under `<pipeline>/transforms/`) and are
wired into the map stage via the `apply_transforms` mapper op. Chains assigned
in `<pipeline>/transforms/assignments.yaml` run in their own **transform**
stage (deduplicate → transform → map); user-defined transforms (UDFs) are
declarative chains or `derive_column` computed columns whose Spark-SQL
expression must pass `ovid2.config.sql_expr_guard` — apply them from the
[Navigator](#navigator). The catalogue
is browsable at `GET /api/v1/transforms` and via MCP. See
[`docs/transforms.md`](docs/transforms.md).

### Report Studio

`src/ovid2/reports/` turns finished runs into research reports. When a job
finalises, the worker ingests a durable, aggregated **report source**
(`health`, `edc`, `analysis`, `run_summary`, or a `health_trend` across runs); a
report is a declarative **layout** (`report_layout.v1.json`) of sections and
blocks over one source. Charts are a curated *kind* + params from
`resources/reports/charts.yaml` (28 kinds) — never raw Vega-Lite — and
layouts change only through a closed list of edit ops, which is also the only
way the assistant can touch a report. The package is tier-neutral; the
renderers (`reports/render/`) are executor-only and run via
`ovid2 tools report-export`. See [Report Studio](#report-studio).

### Data Space (ODS)

Every storage account — disc, object store or warehouse — is a tree of plain
directories, `/<account>/<path…>` (`src/ovid2/dataspace/`). An address is the
exact location its data is read from / written to; a folder's complete path is
the batch id of a run that reads it. Browse it with
`ovid2 tools ods {ls,resolve,dimensions}` or the web *Data Space* page.

### Per-invocation isolation

Every `ovid2` invocation creates a unique instance id (`YYYYMMDD-HHMMSS-<6hex>`,
`core/isolation.py`) and scopes every shared resource to it: compose file,
bridge network, Spark temp/work/logs dirs, signal dir, and the event-log path.
A startup sweep removes orphaned instance files older than 6 hours.

### Display isolation

Pipeline code (`core/`, `transformations/`, `formatters/`, `mappers/`) must
not import from `display/`. It emits typed events; renderers subscribe.
Enforced by `tests/contract/test_display_isolation.py`.

### Declarative formatter engine

Every formatter is a YAML spec under
`pipelines/ovid2_pipelines/<pipeline>/formatters/<table>.yaml`, selecting a
framework-level adapter:

| Adapter | Purpose |
|---|---|
| `source_passthrough` | Rename / cast / literal columns from same-shaped sources |
| `semantic_join` | Join sources to a semantic vocabulary (superset of `omop_concept_join`) |
| `omop_concept_join` | Compatibility shim over `semantic_join` for OMOP CONCEPT joins |
| `union_of_specs` | Compose sub-specs (e.g. VITAL from BP + height + weight) |
| `custom` | Escape hatch — subclass `BaseFormatter` when YAML cannot express it |

(`pcornet_passthrough` remains registered as a **deprecated alias** for
`source_passthrough` so legacy YAMLs load.) Adding a per-pipeline adapter is
forbidden; adapters are framework-level. Spec schema:
`src/ovid2/resources/schemas/formatter_spec.v1.json`. Full reference:
[`docs/formatter-spec.md`](docs/formatter-spec.md).

## Tech stack

| Category | Technology |
|----------|------------|
| Language | Python — runs on 3.11+ (packaging floor); runtime image + dev target 3.14 (CI tests 3.11–3.14) |
| Big Data | Apache Spark 4.1 (PySpark, Scala 2.13) on `python:3.14-slim` + OpenJDK 21 (image); host-dev extra pins `pyspark>=4.1,<4.2` |
| Compute engines | PySpark, Databricks Connect, Snowpark, DuckDB |
| Containers | Docker + Docker Compose |
| Storage drivers | disc, s3, azure_blob, snowflake, access, gcs, databricks, postgres, mssql |
| Warehouse | Snowflake (RSA key-pair auth) is the most-exercised output path |
| Web / API | FastAPI + Jinja2 + HTMX + self-hosted D3 (no CDN) |
| Agents | MCP SDK (`ovid2 mcp`); OpenAI-compatible LLM endpoints for the assistant |
| Voice | `faster-whisper` (speech to text) + Kokoro-82M via `kokoro-onnx` (text to speech), on the CPU in the local `ovid2 voice serve` sidecar (`voice` extra) |
| Scheduling | `croniter` (cron/interval), watch-folder polling |
| Config validation | `pydantic` + `jsonschema` (spec + event schemas) |
| Build system | `hatchling` (PEP 621 in `pyproject.toml`) |
| Env manager | `uv` recommended (`pip` / `pipx` supported) |
| Encryption | PyCryptodome (SHA + XOR patient-ID cipher, ported from legacy) |
| Token matching | Datavant (external CLI, privacy-preserving linkage) |
| Systemd | Hardened units + logrotate + tmpfiles.d |

## Repository layout

```
ovid2/
  pyproject.toml            PEP 621 metadata, ruff/mypy/pytest config
  README.md                 This file
  CHANGELOG.md              Running change log
  CONTRIBUTING.md           How to contribute
  SECURITY.md               How to report a vulnerability
  .pre-commit-config.yaml   ruff, mypy, contract tests
  .github/                  CI workflow, issue + PR templates
  src/ovid2/                Python package (src-layout)
    cli/                    Subcommand modules (etl, analysis, dq_checks,
                            health, tools, scheduler, pipeline, semantic,
                            migrate, dev, manual, help, profile, demo)
    core/                   Pipeline runner, isolation, docker/compose,
                            addresses, loaders, events, engines/
    formatters/             Spec engine + adapter registry (adapters/)
    mappers/                Declarative mapper spec engine + ops/
    transforms/             CDM-agnostic transforms library (ops/)
    reports/                Report Studio: sources, charts, layouts, render/
    transformations/        deduplicators/, mappers/, fixers/, analysis/,
                            quality/ (health/EDC), plus format/map/fix/
                            deduplicate orchestrators
    cdm/                    CDM handle registry (YAML CDMs in resources/cdms/)
    semantic/               Semantic registry (YAML vocabs in resources/semantic/)
    connections/            Reusable endpoints + credentials (9 types)
    drivers/                One class per peripheral; single source in DRIVERS
    dataspace/              ODS /<account>/<path…> directory tree
    display/                Event bus, JSONL reader, renderers/
    scheduler/              Legacy in-process scheduler (parked for rollback)
    web/                    FastAPI + HTMX panel, JSON API, worker, static/
    mcp/                    MCP server + curated tools/
    llm/                    Executor-only LLM runtime (providers, router)
    agent_tools/            Tier-neutral loader for the assistant tool catalogue
    voice/                  Executor-only speech sidecar (Whisper + Kokoro)
    genui/                  Closed catalogue of voice-mode cards
    demo/                   Rehearsed demo set-up and reset
    algorithms/             AlgorithmRegistry — one entry point over every algorithm kind
    exports/                Executor-only table export writers (CSV, Excel, PDF, Word)
    legacy/                 Legacy-Ovid byte-parity layer
    manual/                 Ovid2 Manual loader / builder (pages in resources/manual/)
    packs/                  Domain packs (CDM + vocabularies + checks as one bundle)
    profiles/               Whole-installation settings profiles
    workspaces.py           Workspace (tenant boundary) registry
    installer/              ovid2 init / doctor / image / service / install /
                            launch / selftest
    tools/                  copy, move, import-cdm, import-vocabulary, ods, …
    config/                 settings.py, paths.py, secrets.py, addresses.py,
                            engines.py, llms.py
    run_kinds.py            Run-kind registry (etl / analysis / … / move)
    schema/                 CDM schema/DDL helpers
    utils/                  logging, datavant, geocoding, io, common helpers
    resources/              JSON schemas, CDMs, semantic vocabs, health
                            checks, report charts / themes / templates,
                            agent-tool catalogue, genUI cards, manual,
                            packs, samples, systemd templates,
                            branding (packaged into the wheel)
  pipelines/
    ovid2_pipelines/        PEP 420 namespace package
      <pipeline>/           pipeline_settings.py, dictionaries.py,
                            fixer_configs.{yaml,py}, transforms/assignments.yaml,
                            formatters/*.yaml,
                            formatters_custom/*.py (only when needed),
                            mappers/*.yaml (optional)
  tests/                    unit/, contract/, integration/, helpers/, fixtures/
  configs/                  Sample address JSONs (disc, snowflake)
  docker/                   Dockerfile, voice.Dockerfile, XOR shim, entrypoint,
                            UCanAccess dialect
  systemd/                  service templates, logrotate, tmpfiles
  scripts/                  Dev-only tools
  docs/                     formatter-spec, display-events, installer, auth,
                            llm, pipelines, transforms, quickstart-local, diagrams
```

## Requirements

- **Python 3.11+** (runtime image and dev target 3.14; CI tests 3.11–3.14).
  Python 3.15 is not supported yet (`snowflake-snowpark-python` caps at <3.15).
- **Docker** with the Compose plugin (or `docker-compose`) for containerised
  runs. Not needed for `ovid2 etl --local`.
- A **JDK** (17 or 21) for local Spark runs (Spark 4 dropped Java 8/11).
- A **PySpark cluster** — Ovid2 ships a Docker image (`ovid2:latest`, built on
  `python:3.14-slim` + PySpark 4.1) that provides one, or point the CLI at an existing
  cluster via `OVID2_SPARK_MODE=local` / `OVID2_SPARK_MASTER_URL`.
- Credentials for whichever storage backends you use (e.g. a **Snowflake**
  account with RSA key-pair auth).
- **OMOP `CONCEPT.csv`** (required only for OMOP-shaped pipelines and
  `raw_distinct_values` enrichment) under `$OVID2_MATERIAL_DIR/omop_cdm/v5.3/`.
- A **geocoding lookup** CSV at `$OVID2_MATERIAL_DIR/lists/` — required only by
  the address-geocoding formatters (see `GEOCODING_TABLE_PATH` in
  `config/settings.py`).

## Installation

### Developer install (recommended)

```bash
git clone https://github.com/uf-hobi-informatics-lab/Ovid2.git ovid2
cd ovid2

# uv is the recommended env manager
uv sync --extra dev --extra spark

# Or with pip:
python3.14 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,spark]"

# Install pre-commit hooks (ruff, mypy, contract tests)
uv run pre-commit install
```

Optional extras: `spark` (local PySpark), `web` (control panel), `mcp`
(agent server), `azure` (Azure Blob), `access` (host-side Access table
listing), `postgres` / `mssql` / `databricks` / `gcs` (those drivers),
`export` (Data Space PDF / Word export), `reports` (Report Studio
exporters), `voice` (the local speech sidecar for voice mode), `dev`
(lint/type/test tooling).

### Dev instances on a shared server

Each developer can run a private web panel + worker with its own port
(leased from `8100-8199`), state tree, session cookie and Docker image tag:

```bash
ovid2 dev up [NAME] [--mcp]     # prints the URL
ovid2 dev ls --all              # every instance on the host
eval "$(ovid2 dev env NAME)"    # point the CLI at that instance
ovid2 dev down NAME [--purge]
```

See [`docs/dev-instances.md`](docs/dev-instances.md).

### System install (operator)

```bash
pipx install .                 # or: uv tool install .

ovid2 init                     # bootstrap the XDG config tree (idempotent)
ovid2 init --interactive       # prompt for Snowflake credentials on stdin
ovid2 doctor                   # read-only diagnostics; non-zero on any error

ovid2 image build              # build the Spark image
ovid2 image push               # requires docker login

sudo ovid2 service install     # systemd units for scheduler / web / worker / mcp
sudo systemctl enable --now ovid2-web ovid2-web-worker
```

The Spark image bakes the Ovid2 wheel at build time (`docker/Dockerfile`).
**Rebuild it (`ovid2 image build`) after changing any code that runs inside
the container** — pipeline, formatter, mapper, fixer, or driver code.

### XDG paths

| Purpose | Path | Notes |
|---|---|---|
| User config | `$XDG_CONFIG_HOME/ovid2/` | Address configs, connections, engines, LLMs, `settings.json` |
| Secrets | `$XDG_CONFIG_HOME/ovid2/secrets.d/*.json` | Mode 0600, enforced by `ovid2 doctor` |
| Runtime state | `$XDG_RUNTIME_DIR/ovid2/` | Event logs, per-instance temp dirs |
| Material (CDM CSVs, geocoding) | `$XDG_DATA_HOME/ovid2/material/` | `OVID2_MATERIAL_DIR` overrides |
| Pipeline data (raw batches) | `$XDG_DATA_HOME/ovid2/data/` | `OVID2_DATA_DIR` overrides |
| System install | `/etc/ovid2/`, `/var/log/ovid2/`, `/var/run/ovid2/` | systemd |

Legacy paths (`/app/material`, `/data`, `/ovid_credentials`) are honoured
transparently when running inside the Docker image (detected via
`/.dockerenv`).

## Running Ovid2

Ovid2 exposes a single console script (`ovid2`) with subcommands. The
top-level command accepts `--verbose` (repeatable), `--version` and
`--workspace SLUG` (default `$OVID2_WORKSPACE`, else `default`); put them
before the subcommand.

### Command summary

| Command | Purpose | Status |
|---|---|---|
| `ovid2 init` | Bootstrap XDG config tree; drop sample configs + secret template | Stable |
| `ovid2 doctor` | Read-only environment diagnostics | Stable |
| `ovid2 image` | Build / push the Ovid2 Docker image | Stable |
| `ovid2 service` | Install / manage the systemd units | Stable |
| `ovid2 pipeline` | List / validate / delete pipeline packages and print a pipeline's table list (`tables`; `delete` moves a package to the trash) | Stable |
| `ovid2 semantic` | Inspect the semantic layer (vocabularies, bindings) | Stable |
| `ovid2 migrate` | Port legacy formatters to specs; golden-file diff | Stable |
| `ovid2 etl` | Run format → deduplicate → transform → map → fix → write (`--local` for in-process; `--engine duckdb` for no cluster) | Preview |
| `ovid2 analysis` | Same pipeline with the analysis transformer chain | Preview |
| `ovid2 dq_checks` | EDC / DC data-quality checks by report cycle | Preview |
| `ovid2 health` | Data-health / PCORnet EDC checks + report | Preview |
| `ovid2 scheduler` | Legacy in-process scheduler (parked for rollback) | Legacy |
| `ovid2 web` | FastAPI + HTMX control panel + JSON API | Stable |
| `ovid2 web-worker` | Poll the job queue; dispatch cron/interval/watch runs | Stable |
| `ovid2 mcp` | MCP server over the REST API (for AI agents) | Stable |
| `ovid2 watch` | Attach a TUI viewer (`ovid2-watch` is a synonym) | Stable |
| `ovid2 dev` | Private dev instances (own ports, state tree, image tag) | Stable |
| `ovid2 manual` | Check / build / serve / read the Ovid2 Manual, regenerate its reference, export the wiki | Stable |
| `ovid2 help` | Look something up in the Ovid2 Manual, in the terminal | Stable |
| `ovid2 tools` | Ad-hoc executor tools (see below) | Stable |
| `ovid2 install` | Assisted installer (`trial`, `apply-system`) | Preview |
| `ovid2 launch` | Start, stop or look at an installed Ovid2 (web panel + worker) | Preview |
| `ovid2 profile` | Save, compare and apply whole-installation settings profiles | Preview |
| `ovid2 selftest` | Run the sample pipeline for real and check its output | Preview |
| `ovid2 voice` | Local speech sidecar for voice mode (`fetch-models`, `serve`, `probe`; Whisper + Kokoro on the CPU) | Preview |
| `ovid2 demo` | Set up and reset the rehearsed demos (voice) | Preview |

Only `ovid2` and `ovid2-watch` are console scripts; `web`, `web-worker`,
`mcp`, and `scheduler` are subcommands with matching systemd `.service.in`
templates.

### `ovid2 tools` subcommands

| Command | Purpose |
|---|---|
| `tools copy` / `tools move` | Driver-native one-shot table move between two addresses (`--tables all` for self-describing sources) |
| `tools raw_upload` | Upload raw pipeline files to the output address as-is |
| `tools new-pipeline` | Scaffold a new pipeline package from a template |
| `tools import-cdm` | Regenerate a CDM YAML tree from an authoritative xlsx |
| `tools import-vocabulary` | Slice a vocabulary out of the OMOP CONCEPT bundle |
| `tools ods {ls,resolve,dimensions}` | Browse the Data Space namespace |
| `tools export-table` | Export a Data Space table (full-table or above `$OVID2_EXPORT_MAX_ROWS` runs in a driver container) |
| `tools test-engine` | Probe an engine config (used by the web tier via subprocess) |
| `tools probe-connection` | Probe a connection's credentials/reachability |
| `tools browse-storage` | List a storage location (host-side filesystem browser) |
| `tools test-llm` / `tools llm-chat` | Probe an LLM connection / run one routed chat turn (executor side) |
| `tools report-export` | Render a Report Studio report to pdf / html / docx / pptx / xlsx / svg / png / md / json (executor side; needs the `reports` extra) |
| `tools migrate-addresses` | Migrate legacy `{src_name, src_args}` addresses to the connection shape |
| `tools describe-table` / `sample-table` / `count-rows` / `list-source-tables` | Executor-side table metadata, sample rows, row counts and listings (used by the web tier) |
| `tools probe-output` | Check whether an output location is occupied (overwrite gate) |
| `tools migrate-fixers` | Convert a package's `fixer_configs.py` to `fixer_configs.yaml` |
| `tools pack` | Domain packs: list, show, validate, scaffold, enable, disable |
| `tools secret-status` | Report whether a secret exists / is filled in (key names only, never values) |
| `tools workflow-storage` / `tools workflow-probe` | Workflow rollback snapshots and branch-condition counts (job-only) |

### To run the full ETL pipeline

```
ovid2 etl \
    --input_address disc_input \
    --output_address disc_output \
    --pipeline example_pcornet \
    --batch_id 2024_01 \
    --tables all \
    --transformations all
```

### To run individual stages

```
ovid2 etl ... --transformations format
ovid2 etl ... --transformations format deduplicate
ovid2 etl ... --transformations format deduplicate transform map
ovid2 etl ... --transformations format deduplicate transform map fix
```

The terminal write to `--output_address` always runs; `all` expands to the
five stages `format deduplicate transform map fix`.

### To restrict tables, override Snowflake, pick an engine, or run in-process

```
ovid2 etl ... --tables demographic encounter
ovid2 etl ... --sf_account <account> --sf_database <db> --sf_schema <schema>
ovid2 etl ... --engine snowpark            # or pyspark (default) / databricks_spark / duckdb
ovid2 etl ... --local                      # no Docker: in-process local[*] Spark
```

`ovid2 etl --tables all` auto-skips un-migrated tables (with a warning);
explicit `--tables demographic` still fails loudly on a missing formatter.

### Analysis / DQ / health / copy

```
ovid2 analysis  ... --tables demographic --transformations format monthly_counts distinct_values
ovid2 dq_checks --input_address <pcornet_db> --output_address <results> --batch_id <id> --packages dcq_v7_03
ovid2 health    --input_address <pcornet_db> --output_address <results> --batch_id <id> --parts part1 part2
ovid2 health    --batch_id x --list-packages   # dcq_v7_03 (53 checks), 20r1 (11 checks)
ovid2 tools copy --from <src_address> --to <dst_address> --pipeline <name> --batch_id <id> --tables all
```

## Pipelines, adapters, mappers & fixes

### Pipelines

This repository ships two generic pipeline packages:

| Package | Shape | Use it for |
|---|---|---|
| `example_pcornet` | PCORnet 7.0 text extracts → PCORnet 7.0 CDM | A site-neutral reference; the `pcornet_etl` scaffolding template. All identity values in `pipeline_settings.py` are placeholders. |
| `pcornet_to_omop` | PCORnet 7.0 CDM → OMOP CDM 5.3 (18/18 tables) | Converting a PCORnet database to OMOP; the `pcornet_to_omop` template. |

Your own site pipelines belong in your own `ovid2_pipelines/` directory on
`PYTHONPATH` (the namespace package merges them) or in a separate installable
package. Scaffold one with:

```
ovid2 tools new-pipeline --template pcornet_etl --name myhospital
ovid2 pipeline validate --pipeline myhospital
```

Each pipeline directory under `pipelines/ovid2_pipelines/<pipeline>/`
contains:

- `pipeline_settings.py` — CDM, mapper family, DB name, Datavant key, harvest
- `dictionaries.py` — value-mapping dictionaries for the pipeline's raw data
- `fixer_configs.py` — declarative fixer chain
- `formatters/<table>.yaml` — declarative specs (one per CDM table)
- `formatters_custom/<table>.py` — hand-written formatters (rare)
- `mappers/<table>.yaml` — declarative mapper specs (optional)

`ovid2 pipeline list` prints the current state; `ovid2 pipeline validate`
loads every spec and reports errors. The web panel's **New pipeline** page
scaffolds from the same templates (templates whose source package is not
installed are hidden).

### PCORnet → OMOP converter

`pcornet_to_omop` is a native `kind='etl'` pipeline that converts PCORnet 7.0
source into OMOP CDM 5.3 (**18/18 tables**). It reuses the PCORnet CDM's OMOP
CONCEPT shared views for live concept resolution. Under `--engine snowpark`
the converter runs natively on Snowpark (no JVM); the PySpark path is
byte-for-byte unchanged.

### Mapper ops

The map stage is driven by declarative ops in `src/ovid2/mappers/ops/`:
`translate_by_dict`, `translate_by_concept` (vocabulary-driven),
`hash_id`, `case_map`, `regex_replace`, `literal`, `passthrough`,
`legacy_select` (reproduces a legacy mapper's `select(...)` verbatim), and
`apply_transforms` (bridge into the transforms library). Some pipelines still
resolve a legacy `mappers_type` family until their mapper specs are authored.

### Common fixes (23)

`src/ovid2/transformations/fixers/common/` ships **23 reusable fix plugins**
that any pipeline can opt into via `fixer_configs.py`. Highlights:

- `race_eth` — harmonize race/ethnicity fields
- `replication` — copy fields from parent tables to child tables
- `patid_orphans` / `encounterid_orphans` / `providerid_orphans` — remove
  records referencing non-existent parents
- `future_date_to_null` / `null_date_to_harvest_refresh` — date hygiene
- `copy_admit_date_or_delete` — backfill null dates from encounter ADMIT_DATE
- `panel_loinc_remover` / `loinc_mover` — LOINC handling for lab tables
- `delete_records_after_death` / `delete_records_before_birth` — clinical logic
- `delete_when_null` / `delete_when_null_or_fon` — required-value enforcement
- `norm_range_normalization` — normalize lab NORM_RANGE / NORM_MODIFIER
- `illogical_admit_date` / `illogical_discharge_date` — clamp out-of-window dates
- `add_missing_hash_token_patids` — stub HASH_TOKEN rows
- `list_remover` / `patterns_remover` — bulk-delete by ID list or regex
- `invalid_to_null` / `copy_when_null` — value-level repair
- `append_to_existing_lds_address_hx` — merge new addresses into LDS history

Every fix declares a registry entry (with a `generic` or CDM-specific scope)
so `ovid2 pipeline validate` catches mis-named fixes.

## Data health & EDC checks

`src/ovid2/transformations/quality/` runs **54 declarative checks** — 45
PCORnet EDC / Data-Characterization checks (`DC 1.01` … `DC 4.03`) plus nine
Ovid2-native health panels (freshness, future dates, mapping coverage, null
rate, orphan FKs, PK uniqueness, PK conflicts, valueset conformance,
vocabulary conformance). Each check is one YAML
spec under `src/ovid2/resources/health/checks/` (operator + params +
thresholds); checks are grouped into **report-cycle packages**
(`resources/health/packages/`, currently `dcq_v7_03` and `20r1`) so a new
quarterly cycle is a new YAML file, not a code change.

The DC checks follow `edc_report.sas` v7.03. They do not read the CDM tables
themselves: one pass per table computes the counts named in
`resources/health/characterization/dcq_v7_03.yaml`, and every check judges
those counts. A run of the whole package saves them as
`dcq_characterization` beside `dcq_results` (totals, never patient rows), and
the *PCORnet EDC report* in the [Report Studio](#report-studio) is drawn from
them.

- `ovid2 dq_checks` selects checks by cycle; `ovid2 health` by cycle, part
  (`part1`–`part4`), or explicit check id.
- Both run against **any** PCORnet database (pass `--input_connection` /
  `--input_location`) — no per-site pipeline needed.
- `--as_of YYYY-MM-DD` sets the query date (today by default);
  `--prev_input_address` names the previous refresh for `DC 4.01`–`4.03`:
  its CDM tables, or a folder with its `dcq_characterization`.
- Outcomes include a `not_applicable` state for checks whose inputs are
  absent; results land in the output address and are browsable in the web
  panel's run report.

See [`docs/pipelines.md`](docs/pipelines.md#health-checks-report-cycle-packages-20r1-20r2-).

## Web control panel & MCP

`ovid2 web` serves a FastAPI + HTMX control panel (loopback
`127.0.0.1:8090` by default; put TLS in front with a reverse proxy) with a
JSON API at `/api/v1` (**207 paths**; interactive docs at `/docs`, schema at `/openapi.json`) and a live D3
run canvas. Submit, monitor, pause / resume, cancel, rerun, and schedule runs; chain pipelines into
**workflows** on a visual canvas; browse
the whole workspace on the **Navigator** (`/navigator`), pipelines, formatters, mappers, transforms,
connections, addresses, engines, CDMs, health reports, research reports (Report Studio), and the Data Space; edit configs and secrets (secret
*values* are never returned by the API). Appearance is themeable: eight
built-in themes (sorted A to Z; **Data Factory** "LINE ONE" by default,
**Dune** replaces the retired Star Wars / Tatooine theme), plus accent / font
overrides and saved looks that appear in the theme list. A **full screen**
button at the right of the top bar (or <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>Shift</kbd>+<kbd>F</kbd>)
hides the browser chrome and stays on across link clicks; every response
carries `frame-ancestors 'self'` / `X-Frame-Options: SAMEORIGIN`. Search,
Appearance and Agent Ovid share one right-panel width. The
animated Ovid2 mark in the top bar shows pipeline activity: it follows the
job on a run page and shows whether any job is running everywhere else. The
browser-tab icon uses the same colours.

**Sign-in is ON by default** outside dev instances (`OVID2_DEPLOYMENT=dev`,
set by `ovid2 dev`). `auth.enabled` in `settings.json` can turn it off. A bad
`settings.json` fails closed, and `ovid2 web` refuses to bind a non-loopback
address while unauthenticated. Sign-in uses **Google / Microsoft SSO** with four roles
(`system_admin`, `pipeline_operator`, `viewer`, `guest`); new users are
`pending` until an admin activates them. First-admin bootstrap, a break-glass
local admin, and host CLI recovery (`ovid2 web grant-admin` / `list-admins` /
`set-role` / `reset-break-glass`) mean you can never get locked out. With auth
disabled the panel is fully open, so it is only allowed on loopback. Full setup in [`docs/auth.md`](docs/auth.md).

Capabilities are cumulative:

| Capability | guest | viewer | operator | admin |
|---|:-:|:-:|:-:|:-:|
| View public / CDMs / health / API docs | ✓ | ✓ | ✓ | ✓ |
| View runs, run reports; use the assistant | | ✓ | ✓ | ✓ |
| View pipeline data, submit / cancel jobs | | | ✓ | ✓ |
| Manage config / secrets / users / LLMs, settings, install | | | | ✓ |

`ovid2 mcp` exposes a curated **124-tool** MCP surface over that API for AI
agents (stdio or streamable-HTTP transport). It speaks *only* HTTP to the API
and imports no pipeline, driver, or secret module — the agent tier is the
untrusted planner. Agents can browse metadata freely, but reading row values
(`ods_sample_table`, exports, job artifacts) returns an approval id that a
human must approve first (`dataspace.agent_row_access`, single-use, one
table per approval).

## LLM assistant

The web panel includes an optional assistant (the **Agent Ovid** button on the
right rail) that routes each question through two configurable model slots:

| Slot | Role | Provider options |
|---|---|---|
| **System 1** | Fast decision model, asked first. Returns `{decision, confidence, action, rationale}`; if it abstains or is below the confidence threshold, the turn falls back to the general model. | `jev` (JEV or a similar decision model) or `openai_compatible` |
| **General** | Answers open questions. | `openai_compatible` — any OpenAI-compatible `/v1/chat/completions` endpoint (OpenAI, vLLM, NIM, LiteLLM, Ollama, an institutional gateway, …) |

Nothing is pre-configured: **you bring your own endpoint, model id, and API
key** under *Connect → LLMs*. Keys live in `secrets.d/llm_<name>.json`
(mode 0600) and are only read by a short-lived executor subprocess
(`python -m ovid2.llm`); the web server never holds them. Audit rows carry
metadata only (actor, session, model, token counts, latency, tool names).

- **Saved sessions.** Every conversation is saved server-side per user
  (shared `anonymous` history while sign-in is off) and kept until deleted.
- **History & search.** Header icons next to *Agent Ovid* toggle the session
  list (open / rename / delete) and keyword-search titles and messages.
- **Context meter.** `11.4k / 128k`, the latest turn's context against the
  model's window. It turns amber, then red, as context rot sets in. **New session**
  starts fresh.
- **Titles.** The general model names each session after its first prompt.
  Guide: [Sessions, history & context](src/ovid2/resources/manual/07-assistant/sessions.md).

With **assistant tools** enabled, the general model can call a pinned
allow-list of Ovid2 API routes
(`src/ovid2/resources/agent_tools/catalogue.yaml`, 110 tools):

- **Read tools** (66 GET routes) run automatically with a per-turn,
  GET-only token capped at the user's role (at most pipeline operator).
  Agent Ovid also answers "how do I…" questions from this manual
  (`search_manual` / `read_manual_page`).
- **Proposals and drafts** (31 tools: submit / cancel / pause / resume /
  rerun / draft a job, pipeline configs, workflows, storage accounts and
  locations, reports) are never executed by the model: they appear as cards
  you click **Run** on, or as a draft job you launch with ▶. The five
  delete proposals also stop at the human-approval gate.
  `create_connection` / `create_address` proposals are **editable forms**:
  the model's arguments are only a prefill, closed sets are selects, and
  secret fields are typed by you and never sent back to the model. A
  proposal no longer ends the turn, so one answer can chain account →
  location → workflow draft.
- **Operation router.** A fast System 1 model can route a turn straight to
  an operation opened in *draft mode*, a multi-step *plan*, a question, the
  general model or a refusal, from the closed catalogue
  `resources/agent_tools/operations.yaml`; the web tier re-checks every
  draft and plan against your role before a page opens.
- **UI actions** (13) change only *your* page, and your browser re-validates
  every value first; nothing reaches the API:
  - restyle it (theme, fonts, saved appearances);
  - edit the open report's unsaved working copy;
  - open the workflow canvas with an unsaved draft, or focus the Navigator;
  - open a left-menu page or a Data Space path and tab (`open_page`);
  - fill fields of the open form (`fill_form`) — **only a person presses
    Save**, and secret, user, approval and sign-in forms are off limits;
  - press view controls marked for it (`press_control`: filters, tabs,
    Test / Refresh / Count) — never Save, Run, Delete or Cancel;
  - in voice mode only, show a generative-UI card (`render_component`) or
    end the conversation (`end_voice`).
- **Input CDM.** Pipeline configs record the data model they read
  (`input_cdm`, e.g. `omop_5_3 → pcornet_7_0`). The assistant uses it to
  find conversions. Asked for "back up, convert, then check", it drafts a
  copy → ETL → health workflow.
- Secrets, settings, users, approvals, LLM connections and file-system
  browsing are **never** exposed, and a DELETE is listed only as a
  proposal on an approval-gated route (enforced by
  `tests/contract/test_agent_tools_catalogue.py`).

### Voice mode

Press **Talk** next to the Agent Ovid chat box to talk instead of type.
Your words show live while you speak; a pause sends the question; Ovid
writes the answer and reads it aloud (a male American voice, 1.3× by
default, other voices and speeds in the panel), then listens again. You can
talk over him, and "stop" / "wait" cuts the answer short.

- **Speech stays on your host.** Whisper (speech to text) and Kokoro (text to
  speech) run on the CPU in the local `ovid2 voice serve` sidecar (loopback
  only, or the `docker/voice.Dockerfile` image); audio is never stored and
  the audit log keeps only sizes and durations. The web tier reaches the
  sidecar over HTTP and never imports a speech library.
- **Cards, not new screens.** Voice turns keep every typed-chat tool and add
  `render_component`, which picks one of five existing components (dataset,
  run form, run status, failed checks, fix form) from the closed catalogue
  `resources/genui/components.yaml`. The server checks every name and your
  role, reads the facts itself, and nothing runs until you press **Run** or
  **Apply**.
- **Beyond the panel.** One **Talk** press covers the browser tab: voice
  mode keeps going on other pages and with the panel closed (a floating
  voice pill shows what Ovid is doing), and the tab title starts with 🎙
  while the microphone is open. Saying "end the conversation", "that's
  all" or "goodbye" ends it. Talking is never on by default.
- **Turn it on:** `pip install 'ovid2[voice]'`, `ovid2 voice fetch-models`,
  `ovid2 voice serve`, then `voice.enabled: true` in `settings.json` (the
  assistant and its tools must be on). Guide:
  [Voice mode](src/ovid2/resources/manual/07-assistant/voice.md).

Full guide: [`docs/llm.md`](docs/llm.md).

## Navigator

**Build → Navigator** (`/navigator`) draws the whole workspace as one
live, always-dark lane board across the three independent layers —
**storage** ⟂ **compute** ⟂ **algorithms**. It is built statically (JSON /
YAML / `ast`, `web/services/atlas_svc.py`); nothing reads data until you ask
for sample rows, and no secret is ever loaded.

- **Pipeline lines.** Every saved pipeline is one line: *trigger* → *input*
  → a rectangle (status dot, name, run kind · package · engine on the left;
  the clock with ‖ pause / ■ stop and, on its own line, the table count on
  the right) → *output*. The clock ticks for a live job and otherwise shows
  the latest run's time. The wires between the parts move to the right only
  while both of their ends are active.
- **Lines and groups.** ⛓ *Workflows* (the workflow's trigger, then its
  steps as a chain or the DAG you linked), ● *Pipelines*, ◫ *Storage
  accounts* and ∅ *Not used*. Every group, line and panel section folds on
  its own; **collapse all** folds every line; the choice is kept per browser.
- **Steady board.** Every row has one fixed height and lines keep their
  place while they run. **Runs** on a line lists its past runs under it, a
  workflow's with one box per step; hide them per line or for the whole
  board. Layer buttons (`1` `2` `3`), find (`/`), jump to running (`r`).
- **The bottom panel** (click a pipeline): **Run** — its runs (always on the
  latest; pick one or step with ‹ ›; live runs animate) and the chosen run
  with ▶ start / ‖ pause / ■ stop, tables, stage chain and event log;
  **Steps** — the package and the transform chains assigned per table
  (assign / remove); **Input and output** — graphical Data Space pickers (a
  warehouse offers only `DATABASE/SCHEMA`; read-only storage is never an
  output), the engine and the trigger. A package has **Fields**: the lanes of
  each table with the spec editor and UDFs.
- **Run, pause, stop.** ▶ runs; **‖ pauses at the next table boundary**
  (the running table's write finishes first; health / DQ runs hold between
  checks); ▶ resumes; ■ stops, paused or not.
  `POST /api/v1/jobs/{id}/pause|resume|cancel`, MCP `pause_job` /
  `resume_job` / `cancel_job`.
- **Honest animation.** The chain `read › format › deduplicate › transform ›
  map › fix › write` follows the running table from per-table
  `stage_entered` events; dashed (lazy) steps only build the plan, so the
  write's clock is the table's real time. Clocks use server times.
- **Drag to rebind** an engine or location onto a pipeline; every change is
  checked first (capability plan, read-only outputs, engine ↔ storage).
- **Overlays:** heat (30-day median time / failures), data health (failed
  checks pinned to locations and tables, with remediation), changed since
  last success, and who is here (presence, soft edit locks). Shift-click for
  a **blast radius**; shared **saved views** per workspace.
- **Declarative UDFs.** In the lanes of an editable package, apply a
  *computed column* (`derive_column`, checked live against the
  `sql_expr_guard` allow-list), a *chain* of library functions or an
  *existing chain*; keep it inline, private or in your transform library.
  Python UDFs are not supported; `legacy_ovid` ports are read-only.
- **For agents.** `atlas_subgraph`, `atlas_live` and
  `inspect_pipeline_lineage` return metadata only — never row values or
  secrets. The navigator adds **no second write path**: run, pause, save and
  edit all go through their owning routes.

API: `/api/v1/atlas/*` (graph, nodes, live, run history, replay, heat /
health / drift overlays, impact, subgraph, `rebind:check`, shared layouts,
presence), `POST /api/v1/addresses:resolve`,
`GET /api/v1/pipeline-packages/{p}/lineage[?table=]`, `POST …/udfs:apply`,
`POST /api/v1/expressions:check`.

Full guide: [Navigator](src/ovid2/resources/manual/03-web-panel/navigator.md)
in the Ovid2 Manual; ADR `adr-atlas.md`.

## Report Studio

The **Report Studio** (*Data → Reports*, `/reports`) is where results of
finished runs become shareable research reports.

- **Report sources.** When a job finalises, the worker stores a small,
  aggregated source — never the raw tables — that survives restarts
  (`$XDG_STATE_HOME/ovid2/reports/`, mode 0600):

  | Kind | Produced by |
  |---|---|
  | `health` | `health` / `dq_checks` runs |
  | `edc` | `health` / `dq_checks` runs of the whole package `dcq_v7_03` |
  | `analysis` | `analysis` runs (`monthly_counts`, `distinct_values`) |
  | `run_summary` | every run (stages, tables, fixes, timings) |
  | `health_trend` | **New trend** over two or more health checks |

- **Library.** All / mine / shared / favourites / archived views, folders,
  tags and search. **New report** starts from a finished run: choose the
  result, then one of the templates it can fill, your own template or an
  empty report. The **Results** tab lists one row per run. A health report
  page has **Open in Report Studio**.
- **PCORnet EDC report.** A template with the exception summary, Tables IA
  to VC and the trend charts of the EDC report v7.03, filled from a run of
  the whole package `dcq_v7_03`.
- **Editor.** One formatting bar on top that offers what fits the
  selection, the outline (drag to restack, hide), a live canvas, and
  **Settings** on request with a **28-kind chart gallery** (bars, lines,
  areas, distributions, heatmaps, part-to-whole, KPI tiles, tables),
  filters, top-N and captions. Tables take column titles, groups, formats
  and highlights. Undo / redo, versioned saves with history and
  restore, duplicate, save-as-template, autosave. The canvas is editable
  in place (floating toolbar, "+" insertion, keyboard shortcuts),
  there are *One sheet* and *Pages* views, free blocks (note, info, checklist,
  divider, spacer) and author-only **private notes**.
- **Report themes** — publication, grayscale print, colour-blind safe,
  presentation dark, high contrast, journal serif, EDC classic —
  independent of the page theme. Charts render fully offline (vendored Vega / Vega-Lite).
- **Sharing.** Reports are private by default; owners grant `view` / `edit`
  to a user or a role. Reading needs *view runs*; creating, editing,
  sharing and exporting need *run reports*. Every share and export is
  audited.
- **Privacy.** Columns that may carry raw source values are masked for
  users without *view pipeline data* and for the assistant; an optional
  small-cell suppression threshold applies to counts; hidden blocks are
  never rendered or exported.
- **Exports** — pdf (vector charts), single-file interactive html, docx,
  pptx (16:9 slide deck), xlsx (data + provenance), svg / png, md, and re-importable json —
  rendered by the executor (`ovid2 tools report-export`), never by the web
  server. Install the renderers with `pip install 'ovid2[reports]'` (already
  in the Docker image).
- **Assistant as planner.** The assistant can read sources and reports,
  open a private draft, and propose layout edits drawn from a closed list of
  ops, which you see applied to the unsaved copy with Undo — it never saves,
  shares or exports on its own. MCP exposes `list_report_sources`,
  `get_report_source`, `get_report_catalogue`, `list_reports`, `get_report`,
  `create_report_draft` and `edit_report`.

Full guide: [Report Studio](src/ovid2/resources/manual/05-data/report-studio.md)
in the Ovid2 Manual (also on the project wiki).

## Scheduling & the worker

The live scheduling path is the **web-worker** (`ovid2 web-worker`): a
long-running process that polls the `web_jobs` queue, evaluates each pipeline
config's trigger (`manual` / `cron` / `interval` / `watch`), and spawns
`ovid2 etl` subprocesses with an allow-listed environment and a pre-assigned
instance id. Cron/interval schedules are computed with `croniter`; `watch`
pipelines fire when a new `<pipeline>/<batch>` folder appears. Draft jobs are
never picked up until launched.

### Workflows

**Build → Workflows** chains saved pipeline configs into a DAG drawn on a
pan / zoom canvas (drag pipelines from a palette, drag a port to link steps,
edit the selection in an inspector, undo / redo, validate). A **data** link
feeds one step's output address in as the next step's input; an **after**
link only orders steps, so pipelines on unrelated storage can be sequenced.
The workflow owns its trigger — `manual`, `cron`, `interval`, or `watch`
(one run per new batch folder under the first step's input) — inherited from
the first pipeline. Each step runs as an ordinary job; on failure or cancel,
remaining steps are skipped and finished steps are **rolled back
automatically** (new tables dropped, overwritten tables restored from a
pre-step backup on disc / s3 / azure_blob / Snowflake). Workflows can be
added, edited, duplicated, enabled / disabled and deleted from the UI, the
REST API (`/api/v1/workflows`, `/api/v1/workflow-runs`) and MCP; the
assistant **drafts** them (saved disabled, opened on the canvas for review).

The older in-process `ovid2 scheduler` (`src/ovid2/scheduler/`) is retained
**for rollback only** and is not the recommended path.

### As a daemon (systemd)

```
sudo ovid2 service install
sudo systemctl enable --now ovid2-web ovid2-web-worker
sudo systemctl status ovid2-web-worker
ovid2-watch                              # live TUI viewer
```

| Action | Command |
|---|---|
| Start / stop / restart | `sudo systemctl {start\|stop\|restart} ovid2-web-worker` |
| Systemd journal | `journalctl -u ovid2-web-worker -f` |
| Structured JSONL event stream | `tail -f /var/run/ovid2/events-*.jsonl` |
| Live TUI viewer | `ovid2 watch` or `ovid2-watch` |

### Watching in real time

```
ovid2 watch                          # follow the latest instance
ovid2 watch --instance <id>          # follow a specific instance
ovid2 watch --follow-latest          # auto-switch to newer instances
```

Stopping `ovid2 watch` only detaches your view — it never affects a run.

## Testing

Ovid2 uses `pytest` with strict markers.

| Marker | Purpose |
|---|---|
| `unit` | Fast in-process unit tests |
| `contract` | Repository invariants (run on every commit) |
| `integration` | Multi-component tests requiring a Spark session |
| `smoke` | End-to-end sanity checks |
| `slow` | Takes more than a few seconds |
| `real_connection` / `real_cluster` | Require a live service / cluster (opt-in) |
| `perf` / `endurance` | Performance and stability benchmarks |
| `io_matrix` | Engine × storage matrix against local Docker emulators (opt-in, heavy gate) |
| `conformance` | Every algorithm on every capable engine against its fixture (heavy gate) |

```
uv run pytest -m "unit or contract"    # default CI suite
uv run ruff check --fix                # lint + auto-fix
uv run ruff format                     # format
uv run mypy src/ovid2                  # strict
uv run pre-commit run --all            # everything the commit hooks run
```

### Contract tests (a selection)

| Test | Enforces |
|---|---|
| `test_no_collect_in_src.py` | No `.collect()`/`.toPandas()`/`.take()`/intermediate writes in `src/` and `pipelines/` |
| `test_no_pyspark_outside_engine.py` | Only engine/driver-spark modules import pyspark |
| `test_display_isolation.py` | Pipeline modules must not import from `display/` |
| `test_cdm_registry_complete.py` | Every CDM handle is registered and loadable |
| `test_driver_protocol_complete.py` | Every `DRIVERS` entry implements the `Driver` ABC |
| `test_engine_registry_complete.py` | Every engine type resolves to a class |
| `test_formatter_specs_valid.py` | Every YAML spec validates against its schema |
| `test_event_schema.py` | Emitted events validate against `events.v1.json` |
| `test_web_no_pipeline_imports.py` | The web tier imports no pipeline module |
| `test_agent_tier_capability_only.py` | The MCP tier speaks only the HTTP API |
| `test_llm_tier_isolation.py` | Web / MCP never import the executor-only LLM runtime |
| `test_voice_tier_isolation.py` | Web / MCP reach the speech sidecar over HTTP only and never import it or a speech library |
| `test_genui_components.py` | Every voice-mode card has a schema, a partial, a facts builder and a tool-enum entry |
| `test_assistant_never_submits.py` | No assistant script submits a form; only a person saves |
| `test_agent_tools_catalogue.py` | The assistant's tool allow-list matches real routes and excludes sensitive ones |
| `test_column_roles_complete.py` | Every transform op, mapper op and fixer declares the column role the navigator's lineage uses |
| `test_destructive_ops_require_approval.py` | Destructive operations and agent row reads go through the human-approval gate |
| `test_tier_import_closure.py` | The web / MCP transitive imports stay free of `ovid2.core`, engines and SDKs |
| `test_executor_subprocess_env_scoped.py` | Every web/MCP spawn passes a scoped env, and every broker call passes a secret scope |
| `test_control_tier_no_row_access.py` | Control-tier code calls no row-access or data-plane driver method |
| `test_driver_data_plane_declared.py` | Every driver declares `spark_capable` and has a data plane |
| `test_web_openapi_stable.py` | The public API schema only changes intentionally |
| `test_atlas_catalogue.py` | Navigator node kinds match between `atlas_svc.NODE_KINDS` and `static/atlas/kinds.js` |
| `test_engine_logos.py` | Every engine and storage type has a logo mark |
| `test_fullscreen_mode.py` | Full screen is wired on every page and the panel can only be framed by itself |
| `test_no_menu_numbering.py` | No theme numbers the left menu |

## Documentation

**Start with the Ovid2 Manual** — a one-stop, searchable guide for
operators, researchers, developers and administrators (12 chapters:
welcome, getting started, concepts, the web panel, running jobs, data models,
authoring pipelines, the assistant, operations, the developer guide, a
generated reference, and help).

- In the web panel: **System → Manual** (`/manual`).
- As a static site: `ovid2 manual build --out site/` (or `ovid2 manual serve`).
- Source: [`src/ovid2/resources/manual/`](src/ovid2/resources/manual/).

Background and design notes:

- [`docs/quickstart-local.md`](docs/quickstart-local.md) — Docker-less local run
- [`docs/formatter-spec.md`](docs/formatter-spec.md) — declarative formatter reference
- [`docs/pipelines.md`](docs/pipelines.md) — pipeline kinds, health-check packages, copy/move
- [`docs/transforms.md`](docs/transforms.md) — the transforms library
- [`docs/llm.md`](docs/llm.md) — LLM assistant (general + System 1), assistant tools and voice mode
- [`docs/demo-voice.md`](docs/demo-voice.md) — the rehearsed two-minute voice demo
- [`docs/auth.md`](docs/auth.md) — web-panel SSO + RBAC operator guide
- [`docs/display-events.md`](docs/display-events.md) — event bus + renderers
- [`docs/installer.md`](docs/installer.md) — installation and systemd deployment
- [`docs/diagrams/`](docs/diagrams) — architecture diagrams (Mermaid sources + renders)
- [`CHANGELOG.md`](CHANGELOG.md) — public change log

## Contributing & security

Issues and pull requests are welcome against the `main` branch — see
[`CONTRIBUTING.md`](CONTRIBUTING.md). Development happens in an upstream
repository and is mirrored here; accepted PRs are applied upstream and
appear in the next sync.

Report vulnerabilities privately — see [`SECURITY.md`](SECURITY.md). Never
include credentials, PHI, or real patient data in an issue, PR, or log.

## License

MIT — see [`LICENSE`](LICENSE).
