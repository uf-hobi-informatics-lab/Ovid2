---
title: Run a pipeline
summary: Start a run from one page — an input, a pipeline and an output, then the tables and stages.
audience: [user]
---

**Run → Run a pipeline** (`/submit`) starts one run. You need the
`submit_jobs` capability (pipeline operator or above).

The page is a form with the flow at the top: **Input → Pipeline →
Output**. Click a box to fill it in; a box that is not filled in yet says
*Choose…*. Below the flow are the options that apply to what you chose.

## Pipeline

| Field | What it is |
| --- | --- |
| **Type** | ETL, Analysis, DQ checks, Health, Copy or Move |
| **Package** | the packages that have a pipeline of this type. A health run names its report instead |
| **Name** | for Copy and Move: what the run is called in the list of runs |
| **Engine** | what does the computing. Starts at the default in *Settings* |

## Input and Output

Both use the shared [location picker](index.md#input-and-output):

- choose a **saved location** from the list, or
- open a **storage account** and press **Use** next to the exact place: a
  folder (the root of the account included), a `DATABASE/SCHEMA` in a
  warehouse, or a database file (Access).

Read-only storage is not offered for the output.

## Options

| Option | Applies to | Starts as |
| --- | --- | --- |
| Tables | ETL, Analysis, Copy, Move | *All of them* |
| Stages | ETL, Analysis | all of them |
| Report cycle, which checks | DQ checks, Health | the newest cycle, all of it |
| *Advanced:* Workers | ETL, Analysis, Health, DQ checks on Spark engines | the default in *Settings* |
| *Advanced:* Snowflake account | runs on Snowpark | the account of the engine |
| *Advanced:* Stop when a column has another type | Move | off |
| *Advanced:* Write every event as text too | ETL, Analysis, Health, DQ checks | off |
| *Advanced:* More folders for the run | Copy, Move | none |

Only the options that apply to the chosen type and engine are shown.

## Starting the run

The bar at the bottom names what is still missing. Click a name to go
there. When nothing is missing, press **Run**.

If the output already holds tables, Ovid2 names them and asks before
anything is written. See
[Overwrite & batches](../04-running-jobs/overwrite-and-batches.md).

After that you are on the [run's page](jobs.md). The run's *batch id* is the
full Data Space path of the input; you never type it.
