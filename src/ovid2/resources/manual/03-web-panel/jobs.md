---
title: Runs
summary: The list of runs, a run's page with its live console, and health reports.
audience: [user, researcher]
---

## The Runs page

**Run → Runs** (`/runs`) lists every run: drafts, queued, running and
finished ones. Search by name, or open **Filters** to choose a status or a
pipeline. The rows of running runs update by themselves, and older runs load
as you scroll. Click a row to open the run's page.

## A run's page

`/runs/<instance_id>` follows one run. On the left is the list of runs, with
filters for status and pipeline; click one to open it. On the right is the
open run:

- its **name**, and the **flow**: input → engine → output. Each box opens
  what it names;
- the **console**. Its head names the run: pipeline, kind, folder, tables,
  engine, input, output, and who submitted it. Below are every table on the
  left and the details of each on the right, and at the foot the **Total
  Elapsed Time**.

The word **ovid2** at the top of the console has the colour of the run's
state: green while it is running and once it succeeded, red when it failed,
grey when it was cancelled. Point at it to read the state. The button beside
it depends on the state:

| Button | Shown when | Does |
| --- | --- | --- |
| ▶ **Run** | the run is a draft | starts it |
| ■ **Cancel run** | the run is queued or running | stops it (a running job gets SIGTERM) |
| ▶ **Rerun** | the run is over | starts the same run again, as a new one |

A draft also has *Discard the draft*. The icons above the details open the
worker's log and the raw event log, the **report** of a health run, and the
file of an **export**. The pipeline's name opens the saved pipeline.

To **pause** a running run at the next table (and resume it), use ‖ / ▶ on
its line in the [Navigator](navigator.md#running-pausing-stopping) or
`POST /api/v1/jobs/{id}/pause|resume`. See
[Pause and resume](../04-running-jobs/monitoring.md#pause-and-resume).

### When the output already holds tables

**Run** and **Rerun** look at the output first. If it already holds tables,
a window names them and asks **Overwrite the output?**. *Cancel* starts
nothing and changes nothing. A run that you once allowed to replace its
output does not ask again when you rerun it.

### The console

The list on the left holds every table of the run, or every check of a
health run, with its state and its time. The part on the right shows the
stages, the fixes and any error of each table. It follows the running table
until you pick one yourself; **Follow the running table** goes back.

The console reads the run's event log as it is written, so it catches up by
itself after a lost connection.

## Health reports

Health and DQ checks runs have a **report** at
`/runs/<instance_id>/report`. The checks are grouped by how they ended, the
failed ones first. Open a check to see what it measured, the result and the
limit. See [Reading a health report](../05-data/reading-health-reports.md).

> [!NOTE]
> A run's page needs `view_runs` (viewer and above). Cancel and rerun need
> `submit_jobs`.
