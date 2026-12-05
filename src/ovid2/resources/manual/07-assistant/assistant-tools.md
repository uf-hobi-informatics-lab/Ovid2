---
title: Assistant tools
summary: What the assistant may read, propose, draft and restyle — and what it can never touch.
audience: [user, developer]
---

With tools enabled (`settings.llm.tools_enabled`), the general model can
call tools that map one-to-one to `/api/v1` routes. The allow-list is
`src/ovid2/resources/agent_tools/catalogue.yaml`. Your current list is at
`GET /api/v1/llm/tools`.

```text
model ─ tool call ─┬─ GET tool   → executor calls /api/v1/… with a per-turn read-only token
                   │               → result fed back to the model → loop
                   ├─ draft tool → a DRAFT job opens in your browser; ▶ to queue it
                   ├─ proposal   → a "Proposed action" card; nothing runs until YOU click Run
                   └─ UI action  → your browser re-checks and applies a cosmetic change, with Undo
```

## Read tools

The assistant can read jobs, job logs, runs, timelines, health reports,
pipeline configs and packages, domain packs (`list_packs`, `get_pack`), the
repair context of a failed health run (`get_repair_context`), formatter and
mapper specs, field-level
lineage (`inspect_pipeline_lineage`, the same view as the
[navigator](../03-web-panel/navigator.md)), addresses, connections,
engines and the Data Space. These run automatically with a
**per-turn token**. The token:

- is **GET-only** (the API refuses anything else, even with auth off);
- carries your role, **capped at pipeline operator**;
- is attributed as `llm:<your user id>`;
- is revoked when the turn ends.

## Draft jobs

Ask *"run the weekly health check on CHAR_DEMO"* and the assistant
prepares a **draft**: a complete job (kind, pipeline, input, output,
packages, engine, workers) that is **not queued**. Your browser opens the
draft's run page, where ▶ pulses. Press ▶ to queue it, or **discard** to
delete it. The worker never runs a draft by itself.

Ask *"build an EDC summary of the last health run"* and the assistant drafts
a **report** instead (`create_report_draft`). It reads the source's columns
and the chart library first, then opens the private draft in the
[Report Studio](../05-data/report-studio.md). Nothing is shared or exported.

Ask *"every night run site_x, then copy its output to the warehouse"* and
the assistant drafts a **workflow** (`draft_workflow`). It reads your
pipeline configs and addresses first, links the steps (*data* when a step
reads the previous output, *after* when it only waits), saves the workflow
**disabled** and opens it on the [workflow canvas](../03-web-panel/workflows.md).
You review it, then save and enable or run it.

If the workflow can't be saved yet because an address is unknown or you still
have to choose a pipeline, the assistant opens the canvas instead
(`open_workflow_canvas`). It fills in the steps and links it knows and lists
what you still have to pick. Nothing is saved until you press **Save**.
For example, *"convert our OMOP data to PCORnet, back up the OMOP data first
and run the EDC checks on the output"* becomes three steps:

- a copy step (backup);
- the OMOP → PCORnet ETL, linked *after* the copy;
- the checks, linked by *data* to the ETL.

The assistant finds the conversion through each config's **input CDM**
(`input_cdm`, shown as `omop_5_3 → pcornet_7_0` on the Pipelines page). If
several configs match, it asks which one to use.

## Proposals

For `submit_run`, `run_pipeline_config`, `cancel_job`, `pause_job`,
`rerun_job`, creating, changing (`update_pipeline_config`, a partial
update), enabling or disabling configs, and running, changing, duplicating, enabling or cancelling
[workflows](../03-web-panel/workflows.md), the assistant shows a card with the method, path and body.
**Run** sends the request from **your** browser session, with your
permissions and any approval gate. **Dismiss** discards it.

### Proposals you can edit

The assistant can also offer to **create a storage account**
(`create_connection`) or a **saved address** (`create_address`). This needs
the *manage config* permission. These cards are short forms instead of JSON:

- What the assistant worked out is filled in; you can change anything.
- Fields that must come from a list (type, mount mode, file format, storage
  account) are drop-downs.
- Missing required fields are highlighted, and **Run** stays disabled until
  you fill them.
- Passwords and keys are typed **by you** into the form. The assistant never
  sees them. They are not saved in the chat and not sent back to the model.
- If you rename an account in its form, the address card that uses it follows.
  A workflow draft from the same answer waits until you have run the forms
  (**Open now** skips the wait).

Example: *"run the NU ETL automatically on new folders in inboxarchive/NU
and load into CHAR_NU"*. The assistant answers with:

1. a storage account on the NU folder, suggested from the existing
   `inboxarchive_acme` account next to it;
2. a Snowflake address `CHAR_NU` / `PUBLIC`;
3. a draft workflow with a **watch** trigger.

If automatic triggers are switched off on the server (Settings → *route
dispatch*), it tells you so. On its first scan a watch treats every existing
sub-folder as new.

## UI actions

`set_appearance`, `save_appearance` and `apply_saved_appearance` let you
say *"use the dark theme with a teal accent and save it as night shift"*.
Your browser:

- re-validates every value (known themes only, allowed variables only,
  safe colours, sizes, weights and fonts);
- refuses unreadable contrast;
- applies the change and shows **Undo**.

`edit_report_layout` changes the report open in the
[Report Studio](../05-data/report-studio.md), for example *"hide the status
section, move exceptions first and switch to the colour-blind theme"*. The
system prompt carries the report outline (ids only, sanitised). Your browser
sends the ops to the same server validator the editor uses, applies them to
your **unsaved** working copy, and shows **Undo**. Only you can **Save**.

`open_workflow_canvas` opens `/workflows/new` with an **unsaved** workflow.
It makes no API call. Your browser checks every step and link, and the canvas
drops any pipeline or address that does not exist and tells you about it.
**Undo** takes you back to the page you were on.

To undo a UI change, press **Undo** on its chip. Typing *"undo"* only asks
the assistant, which will point you to the button.

## On the navigator

The assistant can work the [pipeline navigator](../03-web-panel/navigator.md)
with you:

| You ask | It reads | It offers |
| --- | --- | --- |
| *"what is running?"* | `atlas_live` | `pause_job`, `cancel_job`, `cancel_workflow_run` cards |
| *"pick an output for site_x"* | `atlas_rebind_candidates` (each target pre-checked) | an `update_pipeline_config` card that changes only that field |
| *"move this pipeline to DuckDB"* | `atlas_rebind_candidates` role `engine` | `update_pipeline_config` |
| *"chain the backup, the ETL and the checks"* | `atlas_graph` / `atlas_subgraph` | `draft_workflow`, or `update_workflow` to extend one |
| *"save a new run config like X"* | `atlas_node`, `get_pipeline_config` | `create_pipeline_config` |
| *"delete the old staging address"* | `atlas_impact` (what else breaks) | a red **Proposed delete** card |

On `/navigator` the panel sends what you see: the selected and pinned
cards, the open tab and the live job ids. These are ids only, checked on
the way in. With `focus_navigator` the assistant selects and outlines the
cards it is talking about and opens a tab (*io*, *run*, *impact* …). Your
browser ignores ids that are not on the board. **Undo** restores your
selection.

### Deletes

Deleting a run config, workflow, address, storage account or engine is a
**Proposed delete** card. A delete needs two humans' say-so:

1. **Delete** asks you to confirm, then the API answers *awaiting approval*.
2. An approver approves it on the [Approvals](approvals.md) page.
3. Press **Run again** on the card. Only then is the item deleted.

Deletes remove definitions only. Data at an address is never touched.

## Never exposed

Secrets, settings, install, users, approvals, LLM connections, storage
browse, file preview, filesystem listing. A DELETE is listed only when its
route is behind the human-approval gate. Secrets, LLM connections,
workspaces and packages are never deleted by the assistant. A contract test
checks the catalogue against this list on every commit.

## Limits

| Setting | Default | Meaning |
| --- | --- | --- |
| `max_tool_iterations` | 10 | model round-trips per turn. A step that only repeats an earlier identical look-up is not counted (at most twice per turn). The last one offers only draft / proposal / UI tools and tells the model it is the last. If the budget runs out mid-look-up, one tool-free call makes the model answer, so a turn never ends empty. |
| `tool_result_max_chars` | 8000 | cap on each tool result; job logs keep the tail |
| `OVID2_LLM_TOOLS_API_URL` | the server's own socket | where the executor calls back |
