---
title: System check and true test
summary: One report on the state of an installation — host, services, sign-in, engines, storage and the active profile — plus an optional real run of the sample pipeline.
audience: [admin, user]
---

Two commands answer "is this installation working?". Both are run by the
[installer](../01-getting-started/quick-test.md) at the end, and both stand
on their own.

> [!NOTE]
> This is the **system** check. A *health check* in Ovid2 means the quality of
> pipeline data — see [`ovid2 health`](../10-reference/cli.md).

## System report

```bash
ovid2 doctor --full              # the report
ovid2 doctor --full --self-test  # run the true test first and include it
ovid2 doctor --full --json       # for scripts
```

| Section | Shows |
| --- | --- |
| Host | Python, free disk space, optional packages, Docker and the image |
| Layout | configuration, cache, state and runtime folders; the mode of each secrets file |
| Services | whether the web panel answers at its address |
| Security | whether sign-in is on, whether the panel is reachable from the network, the deployment mode, the secrets scope mode |
| Engines and storage | the saved engines and the default, storage accounts, addresses |
| Settings profile | the active [profile](profiles.md) and whether the installation changed since it was applied |
| True test | the last result of the true test, or "not run" |

The exit code is `0` when everything is fine, `1` with warnings, `2` with
errors. Each report is saved under the state folder
(`~/.local/state/ovid2/install/system-report-latest.txt` and `.json`, plus a
dated copy). Plain `ovid2 doctor` keeps its short list of host checks.

Sign-in **off** is a warning on a panel bound to the machine itself and an
error on one reachable from the network.

## True test

```bash
ovid2 selftest
ovid2 selftest --via cli --engine <name> --keep
```

The true test runs the shipped sample pipeline (`trial_demo`, two small
synthetic tables) on the default engine and counts the rows of the output.

- With the web panel up it goes **through the panel and the worker**: it
  submits the run to the API with a short-lived operator token, waits for the
  worker to finish it, and deletes the token. This is the same path an
  operator uses.
- Otherwise, or with `--via cli`, it runs `ovid2 etl` directly and says
  *command line*: the panel and the worker were not exercised.

It creates one storage account (`ovid2_samples`) and two addresses for its
data, empties its output folder before the run, and removes the output
afterwards unless you pass `--keep`. The result is recorded and shown in the
system report. It waits 120 seconds for an in-process run and 600 for a
container run (`--timeout`).

The test is optional everywhere: skipping it is never an error.
