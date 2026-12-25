---
title: The web control panel
summary: A guided tour of the browser UI — layout, navigation, keyboard shortcuts and what each section is for.
audience: [user, admin]
---

`ovid2 web` serves the control panel (default `http://127.0.0.1:8090`).
Everything the panel does goes through the same `/api/v1` REST API that
the MCP server and scripts use, so nothing is possible only in the browser.

## Layout of the panel

| Region | Contents |
| --- | --- |
| **Top bar** | the animated Ovid2 mark and wordmark (home link), your user chip, *Logout* and the **full screen** button |
| **Left drawer** | the menu button, then navigation in six task groups (*Run*, *Build*, *Data*, *Connect*, *Admin*, *Help*); collapsible to an icon rail |
| **Main area** | the current page |
| **Right rail** | the command palette, the *Appearance* panel, and the *Agent Ovid* assistant |

The drawer adapts to the screen. On wide and medium screens the **menu
button** (☰) sits at the top of the drawer and switches between full labels
and a compact icon rail. The button stays in the same place either way, and
the choice is remembered. On phones the drawer is hidden, and the menu
button is in the top bar.

### Full screen

The **full screen** button at the right end of the top bar (or
<kbd>Ctrl</kbd>/<kbd>⌘</kbd> + <kbd>Shift</kbd> + <kbd>F</kbd>) makes the
panel fill the whole screen. The browser's tabs and address bar and your
desktop disappear. The panel itself is unchanged: the top bar, the menu,
the right rail and the footer all stay, and everything works as usual.

Following a link keeps you in full screen.

To leave, press <kbd>Esc</kbd>, click the same button (now **Exit full
screen**), or press the shortcut again. You stay on the page you were
viewing. In full screen <kbd>Esc</kbd> belongs to the browser, so it leaves
full screen even while a dialog or the palette is open.

*Logout* and signing in always open in the normal window, which ends full
screen. The button is hidden in browsers without full-screen support.

### The Ovid2 mark

The leaf mark next to *Ovid2* shows pipeline activity:

| Mark | Meaning |
| --- | --- |
| breathing gently, blue gradient | nothing is running |
| leaves lighting up in turn (O → I → D) | a job is running or queued |
| left / centre / right leaf highlighted | the job on this page is reading, transforming or writing |
| green rustle | the job on this page finished |
| amber stem | a data-quality check on this job reported exceptions |
| red, drooping | the job on this page failed |

On a job page the mark follows that job. On every other page it shows
whether *any* job you can see is running. The browser-tab icon follows the
same colours. If your operating system asks for reduced motion, the mark
changes colour but does not move.

### The left menu

The menu is compact: every entry fits on a screen that is 900 pixels high.
The *Navigation* size in the [Appearance](appearance.md) panel still
overrides the default text size.

When the menu is taller than the window, the list scrolls on its own and
fades at the top or bottom edge. A **▾ N more** button at the bottom
counts the items hidden below the fold; click it to scroll them into
view. On load, the menu scrolls so the current page's item is visible.

### Assistant panel

The **Agent Ovid** button on the right rail opens the assistant. Its
header has these controls:

- **Session history** opens the list of saved conversations;
- **Search sessions** searches their titles and messages;
- the **context meter** shows how much of the model's context the last
  turn used;
- **New session** starts a fresh conversation.

Every conversation is saved on the server as a session. See
[Sessions, history & context](../07-assistant/sessions.md).

## Navigation map

Which links you see depends on your [role](../08-operations/auth.md).

| Group | Page | What it is for | Guide |
| --- | --- | --- | --- |
| Run | Dashboard | what runs now, recent runs, health warnings | [Dashboard](dashboard.md) |
| | Run a pipeline | start a run: Input → Pipeline → Output | [Run a pipeline](submit.md) |
| | Runs | every run, with its live console and report | [Runs](jobs.md) |
| Build | Pipelines | saved pipelines: run, edit, schedule | [Pipelines](pipelines.md) |
| | Workflows | chain pipelines on a canvas; triggers, runs, rollback | [Workflows](workflows.md) |
| | Packages | what runs for each table, and the pipeline builder | [Pipeline packages](pipelines.md#pipeline-packages) |
| | Transforms | the reusable transform library (UDFs) | [Transform library](pipelines.md#transform-library) |
| | Navigator | one line per workflow and pipeline, with the past runs of each | [Navigator](navigator.md) |
| Data | Data Space | browse, inspect and export any table | [Data Space](dataspace.md) |
| | Reports | design, organise, share and export research reports | [Report Studio](../05-data/report-studio.md) |
| Connect | Storage | storage accounts, and saved input / output **Locations** | [Storage & engines](storage-and-warehouses.md) |
| | Engines | compute engines (Spark, Databricks, Snowpark, DuckDB) | [Storage & engines](storage-and-warehouses.md) |
| | LLMs, Secrets | assistant models; credential files and what uses them | [Configure](configure.md) |
| Admin | Users, Workspaces | activation, roles, team spaces | [Administration](administration.md) |
| | Settings, CDMs, Domain packs, Setup wizard, Health | configuration and diagnostics | [Configure](configure.md) |
| Help | **Manual**, API | this manual, Swagger UI | — |

Old addresses keep working: `/submit`, `/runs`, `/warehouses` (now
redirects to `/engines`) and `/storage`.

## Keyboard

| Keys | Action |
| --- | --- |
| <kbd>Ctrl</kbd>/<kbd>⌘</kbd> + <kbd>K</kbd> | command palette: jump to any page by name |
| <kbd>Ctrl</kbd>/<kbd>⌘</kbd> + <kbd>Shift</kbd> + <kbd>F</kbd> | enter or leave full screen |
| <kbd>/</kbd> | in the manual: focus search |
| <kbd>Tab</kbd> <kbd>Enter</kbd> | open and choose in the location picker |
| <kbd>Esc</kbd> | close a dialog, palette or tooltip; in full screen, leave full screen |

## Help tips

A small **?** next to a heading or field opens an explanation. Hover over
it, focus it with the keyboard, or tap it on a phone. Pages keep their
descriptions there, so the forms themselves stay short.

## Forms only show what applies

When you create, edit or run a pipeline, the form shows only the fields
that matter for the job type, engine and trigger you picked. For example,
*Workers* shows only for Spark engines (never for copy / move, DuckDB or
Snowpark), and *Stages*
disappears for data-health jobs. Rarely used options sit under
**Advanced**. When a field
must be one of a known set (a CDM, engine, table, column, file format,
role or secret file), it is a drop-down list rather than a text box.

## Every page looks the same

There are four kinds of page, and each kind always has the same parts in the
same places:

| Kind | From top to bottom |
| --- | --- |
| **List** (Pipelines, Storage, Secrets, …) | the title with one **New …** button; a bar with search, **Filters** and the count; one row per item |
| **Item** (one pipeline, one run, one engine, …) | the title with the item's state and its buttons; the flow *input → engine → output*; a few facts; then titled sections |
| **Form** (everything that creates or edits) | the title; the flow, where there is one; groups of fields; the save bar at the bottom |
| **Tool** (Data Space, Navigator, a workflow, a report) | the title with its buttons; then the tool itself |

A row shows the item's name over one line about it, then when it last did
something, its state, and its actions: the main one as an icon, the rest
behind **⋯**. Click anywhere on the row to open the item.

The save bar stays in view. While something is missing it names the fields;
click a name to go to it. The pipeline builder, a workflow and a report ask
before you leave them with unsaved changes.

What an action did is said in one line under the title. When a second person
has to agree first (some deletions), that line says so and names the
request.

### States and times

A state has the same word and colour everywhere, for example *Succeeded*,
*Failed* or *Enabled*. Times are written the way you say them, such as
*Today 2:04 AM* or *Dec 3, 9:15 PM*, in the time zone set in *Settings*.
Hover over a time to see it exactly.

## Input and Output

Everywhere a run reads or writes data, the two sides are called **Input**
and **Output**, and every page uses the same **location picker**:

- choose a **saved location**, or open a storage account and press **Use**
  on the exact place: a folder, or a `DATABASE/SCHEMA` in a warehouse;
- where a pipeline allows it, take **Choose at run time** to be asked on
  every run;
- storage that is read-only is not offered as an output.

The picker only offers places that are valid. Saved locations are listed
on **Storage → Locations**.

## Pages in this chapter

<div class="cards">
  <a class="card" href="dashboard.md"><strong>Dashboard</strong><span>The at-a-glance view.</span></a>
  <a class="card" href="submit.md"><strong>Run a pipeline</strong><span>Input, pipeline, output, go.</span></a>
  <a class="card" href="pipelines.md"><strong>Pipelines</strong><span>Saved pipelines, packages and transforms.</span></a>
  <a class="card" href="workflows.md"><strong>Workflows</strong><span>Chain pipelines on a canvas.</span></a>
  <a class="card" href="navigator.md"><strong>Navigator</strong><span>The whole workspace as one live board.</span></a>
  <a class="card" href="jobs.md"><strong>Runs</strong><span>Every run, its live console and its report.</span></a>
  <a class="card" href="dataspace.md"><strong>Data Space</strong><span>Browse, inspect and export tables.</span></a>
  <a class="card" href="storage-and-warehouses.md"><strong>Storage & engines</strong><span>Storage accounts, locations, engines.</span></a>
  <a class="card" href="configure.md"><strong>Configure</strong><span>LLMs, secrets, CDMs, settings, setup wizard.</span></a>
  <a class="card" href="administration.md"><strong>Administration</strong><span>Users, roles, approvals.</span></a>
  <a class="card" href="appearance.md"><strong>Appearance</strong><span>Themes, colours, fonts.</span></a>
</div>
