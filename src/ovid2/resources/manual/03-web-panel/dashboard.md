---
title: Dashboard
summary: The landing page — what runs now, what failed lately and what needs attention.
audience: [user]
---

The **Dashboard** (`/`) is the first page you see. It keeps itself up to
date while it is open.

| Part | Shows |
| --- | --- |
| **The numbers at the top** | how many runs are running, queued, failed in the last 7 days and recorded in all, and how many health warnings there are. Click a number to open the list it counts |
| **Recent runs** | the latest runs with their input, engine and output, when they started and how they ended. Click one to open its page |
| **Health** | the checks of `ovid2 doctor` that need attention |

**Run a pipeline** at the top right starts a new run.

## Run states

| State | Meaning |
| --- | --- |
| Draft | complete but **not started**; it waits for you to press **Run** |
| Queued | waiting for the worker |
| Running | the worker started it |
| Succeeded | finished |
| Failed | stopped with an error. Its page says which one |
| Cancelled | stopped by a person |

The API and the logs use the stored names of these states: `draft`,
`queued`, `running`, `done`, `failed` and `cancelled`.

> [!TIP]
> Runs that stay **Queued** usually mean that the worker isn't running.
> Start `ovid2 web-worker`, or `sudo systemctl start ovid2-web-worker` on a
> server.
