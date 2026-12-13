---
title: Submit — the job builder
summary: Build a job visually — pick a type and pipeline, an input and an output, set options, and submit.
audience: [user]
---

**Run → Run a pipeline** (`/submit`) is a graphical job builder. You need the
`submit_jobs` capability (pipeline operator or above).

## Layout

- **Navigator (left).** Four sections, one open at a time. A section closes
  once you fill it in, and the next one opens.
- **Job graph (right).** *Input → Pipeline → Output*. Nodes are grey and
  dashed until you assign them, then turn green. Click a node to reopen
  its section.

## 1 · Job & pipeline

1. Pick a **job type** tile: ETL, Analysis, DQ checks, Health, Copy or
   Move. Each tile shows how many saved pipelines of that type exist.
2. Pick a **pipeline**. A package appears only under the job types that
   have a saved pipeline referencing it. If none match, a *Create one →*
   link opens the new-pipeline form.

Health types also list the generic EDC labels, such as `pcornet_edc`.
Copy and Move take a free-form job name. Changing the job type always
clears the chosen pipeline.

## 2 · Input and 3 · Output

Both sections use the shared **location picker** (the same one as the
pipeline editor, the new-pipeline wizard and the Run dialog):

- choose a **saved location** from the list, or
- open a **storage account** in the tree and press **use** next to the
  exact place: a folder (folder stores, the account root included), a
  `DATABASE/SCHEMA` (warehouses: a database only opens, tables are not
  listed), or a database file (Access).

The picker only offers valid exact locations. Read-only storage is not
offered for the Output. The chosen place shows as a chip at the top of the
section.

## 4 · Options (optional)

| Option | Applies to | Default |
| --- | --- | --- |
| Tables | ETL, Analysis, Copy/Move | `all` |
| Stages (transformations) | ETL, Analysis | `all` |
| Report cycle / checks | Health, DQ checks | the newest cycle |
| Engine | all | `settings.defaults.engine` (`pyspark`) |
| Workers | ETL, Analysis, Health, DQ checks on Spark engines | `settings.defaults.workers` (25) |
| Strict CDM type check | Move | off |
| *Advanced:* Snowflake ACCOUNT override | ETL, Analysis, Health, DQ checks on Snowpark | — |
| *Advanced:* Mirror events to stderr | ETL, Analysis, Health, DQ checks | off |
| *Advanced:* Extra bind mounts | Copy/Move | — |

Only the options that apply to the chosen job type and engine are shown;
the rest are hidden. The chips under the graph show the current values,
and highlight any you changed from the defaults.

## Batch id and submit

The read-only **Batch id** under the graph fills in from the chosen
input: its full Data Space path. **Submit job** stays disabled until every
node is green.

If the target already holds tables, you are asked to confirm the
overwrite. See [Overwrite & batches](../04-running-jobs/overwrite-and-batches.md).

After submitting, you land on the job's run page. See [Jobs & runs](jobs.md).
