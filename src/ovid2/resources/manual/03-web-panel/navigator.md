---
title: Navigator
summary: The whole workspace as a board, one line per workflow and per pipeline, fitted to the page — to navigate, edit, run, pause and watch every pipeline without leaving the page.
audience: [user, developer, researcher]
---

**Build → Navigator** (`/navigator`) draws the whole setup of your
workspace as one board. Everyone in the workspace sees the same board.
Nothing on it reads data until you ask for sample rows. The navigator is
always dark, whatever theme the rest of the panel uses.

## The three layers

Ovid2 keeps *where data lives*, *what computes it* and *what is computed*
independent. The navigator keeps them as three layers:

| Layer | Holds |
| --- | --- |
| **algorithms** | workflows, pipeline packages (formatter → … → fix specs), and the saved pipelines (run configs) |
| **compute** | engines — saved engine configs and the built-in types a pipeline uses |
| **storage** | output locations, input locations, and the storage accounts that hold them |

## A pipeline line

Every saved pipeline is one **line**, read left to right:

```
[⏱ cron 0 3 * * *] ── [▤ lake:raw/demo] ── ┃● demo_etl             04:12  ‖ ■┃ ── [▤ lake:cdm/demo]
                                          ┃  ETL example_pcornet · duckdb  3/12 tables┃
```

| Part | Shows |
| --- | --- |
| **trigger** (left end) | how the pipeline starts: *manual*, *cron …*, *every 15m* or *watch*, with the next fire time. Struck through when the pipeline is disabled. Click it to change the trigger |
| **input** / **output** | the exact locations it reads and writes: a raised chip with a storage icon, marked **IN** (teal) or **OUT** (amber), the *account:* on the first line and the path on the second. *per run* (flat, dashed) when the location is chosen at run time; dimmed when it no longer exists |
| **the rectangle** | a raised blue box, so a pipeline stands out from the grey workflow parts. On the left: a status **dot** (hollow = never ran), the name, and under it the **algorithm** — the run kind (its shape and colour: the shape is the kind, the colour is the engine type) and the package — and the **engine**. On the right: the **clock** with **‖ pause** / **■ stop** (or **▶ run**), and the **table count** on its own line under them |

The **clock** ticks while a job runs (it freezes while paused). When
nothing runs it shows how long the **latest run** took, so every line
always shows a time; *--:--* means the pipeline has never run. The table
count is the live run's *done/total*, else the latest run's.

The **lines between the parts** move to the right while the pipeline runs,
like a conveyor. Each line only moves while *both* of its ends are active:
a running (not paused) job makes its pipeline, its input and its output
active. A paused or queued run, or a finished one, stops them.

- Click a **location**, the **package** or the **engine** to open it; click
  anywhere else on the line for the pipeline.
- Drag a location or the engine onto another pipeline — or onto a
  workflow step — to re-bind it.
- Hiding a layer hides its parts: no storage hides the ends, no compute
  drops the engine and its colour, no algorithms hides the kind and the
  package.

### Workflows and pipelines

The board is a list of **lines** in groups, stacked top to bottom with a
wide gap between groups. Each **workflow is drawn as a raised key**: a lit
top edge, a shadow underneath and a blue rail down its left side, the same
for every workflow. Hovering or selecting a workflow presses its key in; a
running one turns its rail and rim orange. Every line starts at its
**trigger**, a lavender-rimmed block on two lines — *START* and the next fire
time, then the trigger itself — joined to the first step by a lavender arrow (the
other wires are grey arrows), so it is never mistaken for a step. A workflow that
starts with several steps side by side gets one lavender arrow to each of them,
and parallel steps sit well apart. So a workflow that takes several
rows is easy to tell from its neighbours:

| Group | Shows |
| --- | --- |
| ⛓ **Workflows** | one line per workflow: a head panel (name, status, ▶ run workflow, and *3 steps · cron · last ✓ done*), then the workflow's **trigger** and its steps. A straight chain sits on one line, each step a two-line rectangle. Where a step writes what the next reads, the two meet at one location printed once; steps that pass no data are separated by a dotted *after* gap. A workflow that branches is laid out the way it links its steps (*data* solid, *after* dashed, failure ✗ red, *always* ∀, *otherwise* "else", an **any** badge on a step that joins with *any*) |
| ● **Pipelines** | one line per saved pipeline that no workflow uses |
| ◫ **Storage accounts** | the storage accounts, the way into the Data Space |
| ∅ **Not used** | packages and engines no pipeline uses |

The lines always **fit the page**. They share the canvas height and are
re-fitted when you resize the window, the panel or the side panel. A
pipeline rectangle always has two rows (name, then run kind · package ·
engine on the left; clock and table count on the right); a tall line adds
the running table and its stage chain. With many lines each keeps its two
rows and the list scrolls, inside the canvas. Only a line you fold is drawn
as a single row.

Nothing on a line is cut short. Every part — a workflow or step name, a
package, an engine, a location — is as wide as its whole text. A workflow
too wide for the canvas extends to the right: use the scroll bar under the
board (or Shift + mouse wheel). The workflow's name stays in view on the
left while you scroll.

### Collapsing

Every **group**, every **line** and every **section of the bottom panel**
has its own ▾ button: folding one leaves the others as they are. A folded
line keeps one row (the dot, the name, the clock, the buttons). **collapse
all** (bar) folds every line at once and turns into **expand all**. Your
choices are kept in this browser and come back the next time you open the
page.

### The bar

- **running on top** (key `t`, on by default) floats every line with a
  running, queued or paused job to the top of its group.
- **Layer buttons** (or keys `1` `2` `3`) show or hide a layer's parts.
  Double-click a layer button (or Alt-click it) to show only that layer.
- **Find** (`/`) dims every card that does not match. Press Enter to scroll
  to and open the first hit.
- **running** (`r`) opens the first running pipeline. **clear** (`c`)
  clears the search and highlights.

## The bottom panel

Click a pipeline (or press Enter on it) to open the **panel** under the
board. Drag its top edge to resize it, ▢ maximises it and ▁ collapses it;
selecting something opens it again at the size you left it. A pipeline has
three tabs:

| Tab | Shows |
| --- | --- |
| **run** | the run history and the chosen run (see below) |
| **algorithm & transforms** | what the pipeline runs (see below) |
| **input · output · engine** | where it reads, where it writes, what it runs on, and its trigger (see below) |

Other cards (locations, storage accounts, engines, packages, workflows)
open their own tabs: **overview**, **data space** (browse, a table's
columns and row count, **load sample rows**), **lanes** and **edit**.
**ask steward** asks Agent Ovid about the selection.

The address bar is a deep link: `/navigator?node=config:<name>&tab=run`.
The old navigator links (`/navigator?p=<package>&t=<table>&f=<FIELD>`) open
that package's lanes.

### Run

The **runs** list on the left is the pipeline's history, newest first. It
always follows the **latest** run; click another run (or use **‹** older /
**›** newer, or ← → on the keyboard) to look at it. Clicking the latest run
again goes back to following it. A running run's row has a moving bar.

The right side shows the chosen run:

- its time, status and clock, with **▶ start** (run now), **‖ pause** and
  **■ stop**;
- **tables**: one row per table with its status and time; click one to see
  its stage chain;
- the **chain** `R › F › D › T › M › X › W` of a table;
- **events**: the run's event log, live.

### Running, pausing, stopping

- **▶** runs the pipeline now. If its output already holds tables you are
  asked to confirm the overwrite.
- **‖** pauses the run *at the next table boundary*. The table that is
  running finishes first, because its write is already executing. The run
  then holds and its clocks freeze. Health and DQ runs hold between
  checks. One-shot jobs (exports) cannot pause.
- **▶** on a paused run resumes it with the next table.
- **■** stops (cancels) the run, paused or not.

These need the submit-jobs capability. The same actions are
`POST /api/v1/jobs/{id}/pause|resume|cancel`, and the MCP tools
`pause_job` / `resume_job` / `cancel_job`.

About the chain: finished steps are filled, the running step pulses,
pending steps are hollow. **Dashed steps** (R to X) only build the engine's
*lazy plan*, so they finish almost instantly and never show a time. The
engine does the real work during **write**. Clocks use the server's times,
so every member sees the same numbers. Turn on *reduce motion* in your
system settings to stop every animation.

### Algorithm & transforms

- **pipeline type** — the run kind (read only: another kind is a new
  pipeline) and the **package** it runs. Pick another package and press
  **use**; the switch is checked against the engine's capabilities first.
- **transformations** — the transform chains assigned to each table
  (`transforms/assignments.yaml`, *every table* = `*`). **assign** adds a
  chain from your library, the shipped library or the package; **remove**
  drops one. Generated legacy ports are read-only.
- **fields & functions** — a table's field lanes, the spec editor, and the
  UDF buttons (see below).

### Input · output · engine

The **input** and **output** are chosen on a graphical **Data Space
picker**: the workspace's storage accounts as a tree you open level by
level. What you can choose depends on the storage:

| Storage | You can choose |
| --- | --- |
| a warehouse (Snowflake, PostgreSQL, SQL Server, Databricks) | only a **schema** (`DATABASE/SCHEMA`, catalog/schema on Databricks). A database only opens; tables are not listed |
| a folder store (disc, S3, Azure Blob, GCS) | any folder, the account root included |
| Microsoft Access | a database file — as an input only, it is read-only |

Read-only storage is not offered for the output. Pressing **use** checks
the choice (the engine can read and write that storage, the output is
writable) and reuses or creates the matching location. The middle column
sets the **engine**, the **trigger** (manual, cron, interval, watch) and
whether the pipeline is enabled. **save** keeps the changes; nothing is
written before. This needs the manage-config capability. If another member
has the pipeline open in an editor, you see *"X is editing this right
now"* — a soft lock: you can still save.

### Drag to rebind

Drag an **engine** or a **location** onto a **pipeline** to re-bind it.
Drop a location on the target's input or output to bind that end; dropped
elsewhere you are asked which end it is. Before anything is saved the drop
is checked:

- the engine has every capability the package's steps need;
- an output is not read-only storage (Microsoft Access);
- the engine can read and write those storage types.

A refused drop shakes red and the reason is shown at the bottom right.

## Field lanes and specs

In a package's **lanes** tab, hover a field to see its **blast radius**: every
step that reads it and every field those steps write, transitively. Click a
chip and the spec editor opens beside the lanes:

- **Step details** shows what the step writes and reads, the reference
  tables it uses, and the document and path that define it.
- **The editor** is the same one the [pipeline builder](pipelines.md)
  uses, with **Form** and **YAML** tabs and live checks. It opens the
  step's formatter, mapper, transform chain, assignments or fixer chain,
  scrolled to that step.

Saving refreshes the tree and the lanes. Python sources open in a
read-only viewer at the matching line. These are custom formatters,
generated legacy formatters and vendored legacy fixer scripts.

Legacy-parity ports are **generated**. Change them by regenerating, never
by hand-editing (see `docs/parity.md`), so every step of a `legacy_ovid`
package is read-only here.

## Applying your own UDF

On an editable package, **+ UDF for &lt;table&gt;** (above the lanes) or
**+ƒ** / **Apply UDF to &lt;FIELD&gt;** opens the UDF dialog. A UDF is
*declarative*: library functions and a checked Spark-SQL expression.
Python UDFs are not supported.

| Kind | You give |
| --- | --- |
| **Computed column** | a column and a row expression, e.g. `coalesce(nullif(upper(trim(SEX)), ''), 'UN')`. The expression is checked as you type against the allow-list of built-in functions: no sub-queries, aggregates or unknown functions. A warning flags names that are not columns of the table. Column and function names autocomplete. |
| **Chain of functions** | `trim`, `to_upper`, `regex_replace`, `null_if`, `default_value`, `cast`, …, with the field pre-selected. |
| **Existing chain** | a chain from your library, the shipped library or this package. **Used by** lists every pipeline · table it is assigned to and the fields it writes. |

Then choose where the UDF is kept:

- **inline** — an anonymous entry in this package's
  `transforms/assignments.yaml`;
- **private** — a named chain in `transforms/<name>.yaml`;
- **library** — your transform library (`$XDG_CONFIG_HOME/ovid2/transforms`),
  reusable by every pipeline.

Finally pick the scope: **this table** or **every table** (`*`). UDFs run
in the *transform* stage, after deduplicate and before map. Applying needs
the manage-config capability. Everything is validated before anything is
written. The same action is available to agents as
`POST /api/v1/pipeline-packages/{p}/udfs:apply`.

## Overlays

**overlays** (bar) adds these views to the board:

| Overlay | Shows |
| --- | --- |
| **heat** | median run time and failures per pipeline and per table over 30 days |
| **data health** | the latest failed health checks pinned to the locations and tables they flag. In the lanes, a *fix:* button opens the fix chain the check recommends |
| **changed since last success** | anything edited after a pipeline last ran cleanly — the pipeline, its package, its engine, its locations or their storage account |
| **who is here** | avatars of the other members, in the board's top corner and on the cards they look at. Orange means editing |

**Blast radius**: shift-click a card (or hold Alt while hovering it) to dim
everything that is *not* downstream of it. Esc clears it.

**Saved views** keep the layers, *running on top*, pinned cards, overlays
and the panel size (what you folded stays in your browser only). Everyone in the workspace can open them. Saving one needs
manage-config. You can delete only the views you created.

## Ask the Steward

Pin cards with `p` to add them to the context, then use **ask steward**,
or just type in the assistant panel. On this page the panel sends the
selection, pinned cards, open tab and live job ids (ids only). Agent Ovid
then reads what it needs through the `atlas_*` tools: metadata and links
only, never row values or secrets.

It can:

- tell you what is running and offer to **pause** or **cancel** it;
- list the inputs, outputs, engines or packages a pipeline could use, each
  already checked like a drag-to-rebind, and offer to switch one;
- chain pipelines into a workflow (input → ETL → output) or extend one;
- create a run config, or offer to **delete** a run config, workflow,
  location, storage account or engine. A delete also needs an approver.

When it points at something, the cards get a solid purple outline and the
panel opens the right tab (**Undo** on its chip restores your selection).
Cards a pending proposal would touch get a dashed purple outline. Nothing
changes until you click **Run** on the proposal. See
[assistant tools](../07-assistant/assistant-tools.md#on-the-navigator).

## Packages that are listed

A package appears when a saved pipeline uses it, or when it is the source of
a pipeline template. To delete a package, use its package hub (see
[Delete a package](pipelines.md#delete-a-package)) or
`ovid2 pipeline delete <name>`.

## For agents

| Tool | Returns |
| --- | --- |
| `atlas_graph` | the whole navigator (static) |
| `atlas_subgraph` | the navigator around some nodes |
| `atlas_node` | one node's details (a config's recent jobs, …) |
| `atlas_live` | what runs now, per table and stage |
| `atlas_config_runs` | one config's run history |
| `atlas_impact` | everything downstream of a node |
| `atlas_rebind_candidates` | compatible inputs / outputs / engines / packages for a config |
| `inspect_pipeline_lineage` | one package's field lineage |

Changes go through the routes that own them. Pausing and resuming are
proposals (`pause_job`, `resume_job`). A rebind is
`PATCH /api/v1/pipelines/{name}` (`update_pipeline_config` for the
assistant, `patch_pipeline_config` over MCP), which changes only the given
fields and re-runs the rebind check. Deletes are approval-gated. The REST
surface is `/api/v1/atlas/*` — see the [API reference](../10-reference/api.md).
