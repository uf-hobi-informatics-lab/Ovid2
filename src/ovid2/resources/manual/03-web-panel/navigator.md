---
title: Navigator
summary: The whole workspace as a board, one line per workflow and per pipeline, with the past runs of each — to navigate, edit, run, pause and watch every pipeline without leaving the page.
audience: [user, developer, researcher]
---

**Build → Navigator** (`/navigator`) draws the whole setup of your
workspace as one board. Everyone in the workspace sees the same board.
Nothing on it reads data until you ask for sample rows. The board is
always dark, whatever theme the rest of the panel uses.

## The three layers

Ovid2 keeps *where data lives*, *what computes it* and *what is computed*
independent. The Navigator keeps them as three layers. **Show → Parts**
hides or shows each:

| Layer | *Show → Parts* | Holds |
| --- | --- | --- |
| **algorithms** | Type and package | workflows, pipeline packages (formatter → … → fix specs), and the saved pipelines (run configs) |
| **compute** | Engine | engines — saved engine configs and the built-in types a pipeline uses |
| **storage** | Input and output | output locations, input locations, and the storage accounts that hold them |

## A pipeline line

Every saved pipeline is one **line**, read left to right:

```
[⏱ Daily 3:00 AM] ── [▤ lake:raw/demo] ── ┃● demo_etl             04:12  ‖ ■┃ ── [▤ lake:cdm/demo]
                                          ┃  ETL example_pcornet · duckdb  3/12 tables┃
```

| Part | Shows |
| --- | --- |
| **trigger** (left end) | what starts the pipeline, in words: *On demand*, *Daily 3:00 AM*, *Every 15 minutes* or *When new data arrives*, and when it starts next. Faded when the pipeline is disabled. Click it to change the trigger |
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
| ⛓ **Workflows** | one line per workflow: a head panel (name, status, ▶ run workflow, and a line such as *3 steps, daily 10:00 PM, last run succeeded*), then the workflow's **trigger** and its steps. A straight chain sits on one line, each step a two-line rectangle. Where a step writes what the next reads, the two meet at one location printed once; steps that pass no data are separated by a dotted *after* gap. A workflow that branches is laid out the way it links its steps (*data* solid, *after* dashed, failure ✗ red, *always* ∀, *otherwise* "else", an **any** badge on a step that joins with *any*) |
| ● **Pipelines** | one line per saved pipeline that no workflow uses |
| ◫ **Storage accounts** | the storage accounts, the way into the Data Space |
| ∅ **Not used** | packages and engines no pipeline uses |

Every line has the **same height**, with two workflows on the board or
forty: a small board leaves room free, a long one scrolls inside the canvas.
A pipeline rectangle always has two rows (name, then run kind · package ·
engine on the left; clock and table count on the right). A workflow with
steps side by side is as many rows tall as it needs. Lines are in
alphabetical order in their group and **keep their place** while they run;
**Running** (`r`) takes you to the one that is running.

Nothing on a line is cut short. Every part — a workflow or step name, a
package, an engine, a location — is as wide as its whole text. A workflow
too wide for the canvas extends to the right: use the scroll bar under the
board (or Shift + mouse wheel). The workflow's name stays in view on the
left while you scroll.

### Past runs

**Runs** on a workflow or pipeline line lists its earlier runs under it,
newest first. Click it again to hide them.

- A **workflow** run shows its date, state and length, then one box per step
  with that step's state and time. The boxes are the steps the workflow had
  *in that run*, also when you changed the workflow afterwards.
- A **pipeline** run shows its date, state, length and how many tables were
  done.
- Click the date to open the run's page. Click a step to open that step's run
  in the bottom panel.
- **Show older** adds five more. A run that is going on is the first row and
  keeps itself up to date.

To hide the past runs of the whole board, and the **Runs** buttons, clear
**Past runs** under **Show**. What you opened is kept in this browser.

### Collapsing

Every **group**, every **line** and every **section of the bottom panel**
has its own ▾ button: folding one leaves the others as they are. A folded
line keeps one row (the dot, the name, the clock, the buttons). **Collapse
all** folds every line at once and turns into **Expand all**. Your
choices are kept in this browser and come back the next time you open the
page.

### The title row

- **Find** (`/`) dims everything that does not match. Press Enter to go to
  the first hit and open it.
- **Running** (`r`) opens the first running pipeline.
- **Collapse all** / **Expand all** folds or opens every line.
- **Show** holds what the board draws:
  - **Parts** (keys `1` `2` `3`): the three layers. Double-click one to see
    only that one.
  - **Marks**: see [Marks](#marks).
  - **Past runs** (on at the start): the **Runs** button on every line. See
    [Past runs](#past-runs).
  - **Saved view**, **Save view** and **Clear** (`c`), which clears the
    search and the marks.

## The bottom panel

Click a pipeline (or press Enter on it) to open the **panel** under the
board. Drag its top edge to resize it. The buttons at its right end give it
the whole page or fold it away. Its tabs depend on what you chose:

| Tab | For | Shows |
| --- | --- | --- |
| **Overview** | everything but pipelines | what it is, and what it is used for |
| **Run** | pipelines | its runs, and the chosen run (see below) |
| **Steps** | pipelines | what the pipeline runs (see below) |
| **Input and output** | pipelines | where it reads and writes, its engine and what starts it (see below) |
| **Fields** | packages | the [fields of each table](#fields-and-specs) and what happens to them |
| **Data** | storage accounts, locations | what is in there; for a table its columns and rows, and **Show sample rows** |
| **Edit** | what can be edited here | its settings |
| **Ask Agent Ovid** | everything | sends the selection to the assistant |

The address bar is a deep link: `/navigator?node=config:<name>&tab=run`.
The old navigator links (`/navigator?p=<package>&t=<table>&f=<FIELD>`) open
that package's fields.

### Run

The **runs** list on the left is the pipeline's history, newest first. It
always follows the **latest** run; click another run (or use **‹** older /
**›** newer, or ← → on the keyboard) to look at it. Clicking the latest run
again goes back to following it. A running run's row has a moving bar.

The right side shows the chosen run:

- its time, state and clock, with **▶** (run now), **‖** (pause) and
  **■** (stop);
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

### Steps

- The **type** (read only: another type is a new pipeline) and the
  **package** it runs. Choose another package and press **Use this
  package**; the switch is checked against the engine's capabilities first.
- **Transforms**: what is used for each table
  (`transforms/assignments.yaml`, *every table* = `*`). **Add** takes one
  from your library, the shipped library or the package; **Remove** drops
  one. Generated legacy ports are read-only.
- **Fields**: a table's fields with the steps that write them, the spec
  editor, and **Add a transform** (see below).

### Input and output

The **input** and **output** are chosen on a **Data Space picker**: the
workspace's storage accounts as a tree you open level by
level. What you can choose depends on the storage:

| Storage | You can choose |
| --- | --- |
| a warehouse (Snowflake, PostgreSQL, SQL Server, Databricks) | only a **schema** (`DATABASE/SCHEMA`, catalog/schema on Databricks). A database only opens; tables are not listed |
| a folder store (disc, S3, Azure Blob, GCS) | any folder, the account root included |
| Microsoft Access | a database file — as an input only, it is read-only |

Read-only storage is not offered for the output. Pressing **Use** checks
the choice (the engine can read and write that storage, the output is
writable) and reuses or creates the matching location. The middle column
sets the **engine**, what **starts** the pipeline and whether it is
enabled. **Save** keeps the changes; nothing is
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

## Fields and specs

In a package's **Fields** tab, hover a field to see its **blast radius**: every
step that reads it and every field those steps write, transitively. Click a
step and the spec editor opens beside the fields:

- **Step details** shows what the step writes and reads, the reference
  tables it uses, and the document and path that define it.
- **The editor** is the same one the [pipeline builder](pipelines.md)
  uses, with **Form** and **YAML** tabs and live checks. It opens the
  step's formatter, mapper, transform chain, assignments or fixer chain,
  scrolled to that step.

Saving refreshes the fields. Python sources open in a
read-only viewer at the matching line. These are custom formatters,
generated legacy formatters and vendored legacy fixer scripts.

Legacy-parity ports are **generated**. Change them by regenerating, never
by hand-editing (see `docs/parity.md`), so every step of a `legacy_ovid`
package is read-only here.

## Applying your own UDF

On a package you may change, **Add a transform** (for the table), or **+ƒ**
next to a field, opens a window for it. A UDF is
*declarative*: library functions and a checked Spark-SQL expression.
Python UDFs are not supported.

| Kind | You give |
| --- | --- |
| **A formula** | a column and a row expression, e.g. `coalesce(nullif(upper(trim(SEX)), ''), 'UN')`. The expression is checked as you type against the allow-list of built-in functions: no sub-queries, aggregates or unknown functions. A warning flags names that are not columns of the table. Column and function names autocomplete. |
| **Steps** | `trim`, `to_upper`, `regex_replace`, `null_if`, `default_value`, `cast`, …, with the field pre-selected. |
| **One that exists** | a transform from your library, the shipped library or this package, with everything it is used for already and the fields it writes. |

Then choose where to **keep it**:

- **without a name, in this package** — an entry in this package's
  `transforms/assignments.yaml`;
- **with a name, in this package** — a transform in `transforms/<name>.yaml`;
- **with a name, for every package** — your transform library (`$XDG_CONFIG_HOME/ovid2/transforms`),
  reusable by every pipeline.

Finally choose what to use it for: this table or every table (`*`). It runs
in the *transform* stage, after deduplicate and before map. This needs the
manage-config capability. Everything is validated before anything is
written. The same action is available to agents as
`POST /api/v1/pipeline-packages/{p}/udfs:apply`.

## Marks

**Show → Marks** adds these to the board:

| Mark | Shows |
| --- | --- |
| **Run times** | the usual run time, and how often it failed, per pipeline and per table over 30 days |
| **Data checks** | the failed checks of the latest health run, at the locations and tables they are about. Under **Fields**, a *fix:* button opens the fixes the check recommends |
| **Changes** | what was edited after a pipeline last succeeded: the pipeline, its package, its engine, its locations or their storage account |
| **People** | the other people on this page, and what they look at. Orange means editing |

**Blast radius**: shift-click a card (or hold Alt while hovering it) to dim
everything that is *not* downstream of it. Esc clears it.

**Saved views** keep the parts, the marks, the order, pinned parts and the
panel size (what you folded stays in your browser only). Everyone in the
workspace can open them. Saving one needs
manage-config. You can delete only the views you created.

## Ask Agent Ovid

Pin parts with `p` to add them to the question, then use **Ask Agent
Ovid**, or just type in the assistant panel. On this page the panel sends the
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
