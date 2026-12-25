---
title: Pipelines
summary: Saved pipelines, their schedules and what they ask for at run time — plus the packages and transforms behind them.
audience: [user, developer]
---

**Build → Pipelines** (`/pipelines`) lists the saved **pipelines** (also
called *pipeline configs*): an input, an engine, an output, what runs in
between, and what starts it. The code they run is in
[**packages**](#pipeline-packages).

## Saved pipelines

Each row shows the pipeline's name over its flow (*input → engine →
output*), what starts it and when it runs next, and whether it is enabled.
**▶** runs it; **⋯** holds *Customize the package*, *Open in Navigator* and
*Delete*. Click the row to open the pipeline's page, which adds its recent
runs, all its settings, and **Edit** and **Enable** / **Disable**.

Search by name, or open **Filters** to choose a type, what starts it, its
state, or the data model it reads or writes. A pipeline that reads one data
model and writes another shows both, for example `omop_5_3 → pcornet_7_0`.

### Input CDM

Every pipeline has an **input CDM** (`input_cdm`): the data model it *reads*,
as opposed to the CDM it writes. If you don't set it, the config uses the
package's `INPUT_CDM` setting. If the package has none, the input CDM is the
same as the CDM. To change it, open **Edit** and choose from **Reads data
model**. The first choice goes back to the package's value.
The assistant uses this field to find a conversion pipeline, for example
OMOP → PCORnet.

### Create a pipeline

Click **New pipeline**. The whole form is on one page:

1. **The flow at the top.** Click **Input** and **Output** to pick each
   place, or take *Choose at run time* to be asked on every run. Choose the
   **Engine** in the box between them. Every engine runs every package.
2. **Basics.** The name, the **type**, and what that type runs:

   | Type | You choose |
   | --- | --- |
   | ETL | a **template**. *Create* copies it to a package of the pipeline's own name |
   | Analysis | an installed **package** |
   | DQ checks | one or more **report cycles** |
   | Health, Copy, Move | nothing more; Copy and Move ask for tables |

3. **Schedule.** What **starts** it: only a person, a schedule, a fixed
   interval, or new data in the input. See
   [Scheduling](../04-running-jobs/scheduling.md).
4. **Tables.** *All of them*, or pick some. **What runs for each table**
   opens a list of the template's formatter, files, mapper, fixes and
   transforms per table. When an input is chosen, it also says which of
   those files are there.
5. **Names to match** (ETL). The names the new package must share with other
   places: network and datamart ids, warehouse databases, the Datavant key.
   They are filled in for you; check that they are yours. **Other names it
   uses** checks salts, dictionaries, fixers and class paths.

The bar at the bottom names what is still missing. When nothing is, press
**Create**. Workers, stages and other rare settings are on the pipeline's
**Edit** page.

> [!TIP]
> A pipeline that starts by itself writes to the same output every time.
> Tick **Replace what is in the output** (`allow_overwrite`), or every run
> after the first stops because the output is no longer empty.

### Run a pipeline with an open side

**▶** starts the run at once when the pipeline knows its input and output.
When a side is open, or a copy has no tables yet, a window asks for just
that and nothing else.

## Pipeline packages

**Build → Packages** (`/pipeline-packages`) lists the installed
`ovid2_pipelines.*` packages and whether a pipeline uses them. Open one to
see:

- the **pipelines** that use it;
- its **formatters** and **mappers**, with a check for each and **Check all**;
- its **settings** and its **files**. Python files are shown read-only.

**Customize** opens the **pipeline builder**
(`/pipeline-packages/<name>/builder`):

- the list on the left holds the documents of the whole package (*Names*,
  *Transforms per table*, *Own transforms*, *Fixes per table*, *Settings*)
  and every table of the data model, with what is set up for it;
- choosing a table draws its flow *Format → Transform → Map → Fix*; click a
  box to change that stage;
- every document can be edited as a **Form** or as **YAML**. The two stay
  the same. Saving from the form drops comments in the YAML; saving from the
  YAML keeps them.

A save is checked on the server first (the schema, the parameters of each
step, the list of allowed SQL functions, the fixers, the tables of the data
model) and recorded. In *Settings* only plain values can be changed; a value
that Python computes is read-only, and so are formatters written in Python.

### Open in navigator

*Open in Navigator* on a pipeline, on a package and in the builder opens the
[Navigator](navigator.md) at that package (`/navigator?p=<package>`).

### Delete a package

Deleting a pipeline on **Pipelines** keeps its package. To remove the
package itself, choose **⋯ → Delete** on the package's page or its row, then
confirm.

- The package folder is **moved**, not erased, to
  `$XDG_STATE_HOME/ovid2/trash/pipelines/<name>-<timestamp>/`. Restore it
  with `mv`.
- The pipelines that use the package are deleted with it. The question
  names them.
- The package disappears from the navigator and the package list
  immediately.
- Only people with the manage-config capability see it, and never for a
  **template source**: the packages that *New pipeline* copies from cannot
  be deleted.
- A package whose folder is a symlink is refused. Remove it by hand.

From the command line:

```bash
ovid2 pipeline delete demo                  # refused if a run config still uses it
ovid2 pipeline delete demo --with-configs   # also delete those run configs
ovid2 pipeline delete demo --with-configs --yes   # no confirmation prompt
```

Agents and scripts use `DELETE /api/v1/pipeline-packages/{name}`
(`?with_configs=true` to include the configs). It is
[approval-gated](../07-assistant/approvals.md) (`pipeline_package.delete`):
it answers `202` with an `approval_id` until a human approves. It answers
`409` while run configs still use the package and `with_configs` is not
set, and `400` for a template source or an unknown package.

> [!TIP]
> If git tracks the deleted folder, it shows up as an unstaged deletion.
> Commit or restore it separately.

## Transform library

**Build → Transforms** (`/transforms`) is the reusable transform library:
chains of steps ("UDFs") you create once and use for the tables of any
pipeline. **My transforms** are yours, stored in
`$XDG_CONFIG_HOME/ovid2/transforms/`; **Shipped with Ovid2** ones are
read-only. The **Operations** tab explains every step a transform can have.
The concepts are in [Transforms library](../06-authoring/transforms.md).

Creating, saving and using transforms in a package need the manage-config
capability.

### 1. Create a transform

1. Click **New transform** and give it a name: lower-case letters, digits
   and `_`, starting with a letter.
2. Build the **steps** as a **Form** (add, move and remove steps, fill in
   what each needs) or as **YAML**. The two stay the same.
3. Click **Create**. The server first checks the schema, what each step
   needs and the list of allowed SQL functions.

To change a shipped transform, choose **Duplicate** and save the copy under
a new name.

### 2. Test it on a sample

- **The formula is checked as you type.** For `derive_column` and
  `filter_expr` the form says at once when a formula is not allowed, and
  why.
- **Run it on a small sample.** This page does not run transforms on data.
  Use the transform in a scratch copy of your pipeline (step 3), then run
  that pipeline on a sample input with DuckDB. Look at the result in the
  [Data Space](dataspace.md). See
  [Test on a sample](../06-authoring/validate-and-test.md#test-on-a-sample).

### 3. Use it for a table

Open the transform and go to **Used in**:

1. **Use it in**: choose the package.
2. **Tables**: choose one or more, or every table.
3. Click **Add**.

This adds the transform to the package's `transforms/assignments.yaml`. It
runs in the `transform` stage, between deduplicate and map. In the pipeline
builder, *Transforms per table* changes the order or removes it. Shipped
transforms can be used as they are.

### 4. See where it is used

**Used in** also lists every package and table the transform is used for.

### 5. Delete it

**⋯ → Delete** removes one of your own transforms. Pipelines that use it
would fail on their next run, so a second person has to agree
(`transform.delete`): the page says that it is **waiting for approval** and
names the request. Once a system admin has
[approved it](../07-assistant/approvals.md), delete it again.

> [!TIP]
> Look at **Used in** before you delete a transform, and remove it from
> those tables first.

Authoring guide: [Authoring pipelines](../06-authoring/index.md).
