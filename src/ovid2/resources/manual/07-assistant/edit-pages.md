---
title: Editing pages with Agent Ovid
summary: Ask Agent Ovid to find something, open its edit page and change fields in front of you; only you press Save.
audience: [user, admin, developer]
---

**Agent Ovid** can work on the pages of the control panel with you, typed or
in [voice mode](voice.md). It finds things, opens their edit page and fills
in fields while you watch. **Saving is always yours.** Ovid has no way to
press **Save** or submit a form. If you ask him to, he says no and tells you
to press it yourself.

```text
"show me the acme pipeline"     ─► Pipelines, filtered to "acme"
"edit it"                      ─► /pipelines/acme/edit
"change the name to acme_v2"    ─► Name field changes, highlighted, with Undo
"save"                         ─► "Only you can save — check and press Save."
you press Save                 ─► renamed; workflows that ran "acme" now run "acme_v2"
```

## Find and open

- **Filter a list.** "Show me the acme pipeline" opens the list with its
  search box filled in (`/pipelines?q=acme`). The same works on Workflows,
  Reports, Storage, Engines, LLMs, Packages and Health.
  The filter is part of the address, so you can share the filtered list as a
  link.
- **Open an edit page.** "Edit the acme pipeline", "open the lake storage
  account for editing" and "change the duckdb engine" each open that item's
  edit page. Storage items are named `connection:NAME` (a storage account) or
  `address:NAME` (a location).

## Change fields

On an edit page, Ovid sees the form's fields and their current, unsaved
values. He never sees passwords, keys or other secret fields.

- **Ask in plain words.** For example "set the engine to duckdb", "turn the
  schedule off" or "rename it to acme_v2".
- **What changes.** Each changed field is highlighted and marked **Changed
  by Agent Ovid**. The chat lists what changed and has an **Undo** button.
- **What Ovid can set.** He only uses values the page offers. A drop-down
  takes one of its own options, and a name must match the field's rules.
  If a value does not fit, the chat says why and nothing changes.
- **Fields that appear later.** Some fields only appear after a choice, for
  example the cron box after you pick a cron trigger. Ovid changes the
  choice first and fills the new field on your next message.
- **Location pickers.** The *Input* and *Output* pickers on a pipeline are
  not form fields. Ovid can prepare that change as a proposal card, which you
  confirm.

Nothing is saved until **you** press **Save**. Leaving the page drops unsaved
changes, as usual.

## Saving is yours

"Save", "submit it" or "press save" on a page with a form is refused before
any model sees it (refusal `human_saves`). Questions such as "how do I save?"
are answered normally. Ovid can open, fill and highlight, and press the
page's [view controls](page-controls.md), but he cannot submit, save, run or
confirm for you.

## Pages Ovid will not fill

The forms for **secrets**, **users**, **installation**, **approvals**,
**workspace members** and **sign-in** are closed to him, and he does not see
their fields.

## Renaming

Every edit page (pipelines, storage accounts, locations, engines and LLM
connections) shows the item's **Name**. Save a new name and Ovid2 renames
the item and updates everything that names it in the same save:

| Renamed           | Also updated                                              |
|-------------------|-----------------------------------------------------------|
| Pipeline          | Workflow steps that run it; its on / off and schedule state |
| Location          | Pipelines that read or write it; workflow step overrides   |
| Storage account   | Its locations                                             |
| Engine            | Pipelines that use it; the default engine setting         |
| LLM connection    | The assistant routing (System 1 / general)                |

A rename is refused when:

- the new name is taken;
- a job that uses the item is queued or running;
- the file lives in a system directory.

When a rename is refused, nothing changes. Run history keeps the old name.
`PATCH /api/v1/pipelines/{name}` with `{"name": "<new>"}` renames a pipeline
from the API.

## For developers

- **Mark the form.** An editable page marks its form
  `data-assistant-form`. A forbidden one marks it
  `data-assistant-form="off"`. `tests/contract/test_assistant_form_coverage.py`
  fails the build when an editing form has neither.
- **The browser half** is `static/assistant_form.js` (`Ovid2PageForm`):
  - the form outline sent with each turn (`ui_context.form`);
  - the `fill_form` check, apply and Undo.
- **No submit path.** `tests/contract/test_assistant_never_submits.py` pins
  that no assistant script submits or clicks anything.
- **Renames** go through `web/services/rename_svc.py`.
