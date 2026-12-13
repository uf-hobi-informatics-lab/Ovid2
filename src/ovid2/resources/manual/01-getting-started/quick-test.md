---
title: Quick test with the installer
summary: Get a complete, working Ovid2 in one folder in about a minute — no Docker, Java or Spark — then run the true test and read the system report.
audience: [user, admin, developer]
---

The installer sets Ovid2 up by asking a short series of questions. Its first
option, the **quick test**, needs almost nothing from the machine and gives
you the real thing: the web panel, the worker, sign-in, sample data and a
sample pipeline you can run.

## Start

From a checkout of Ovid2, on the Linux server:

```bash
./install.sh
```

`install.sh` is the only thing you run by hand. It finds Python 3.11 or
newer, puts Ovid2 in a private virtual environment
(`~/.local/share/ovid2/venv`), and hands over to `ovid2 install`, which asks
the rest. If Ovid2 is already installed, start at `ovid2 install`.

In a terminal of at least 80 x 24 the installer opens **full screen**: the
question and its options on the left, the steps and their results below, and
the manual beside them when you ask for it.

| Key | Does |
| --- | --- |
| Enter | choose the highlighted option, or accept what is typed |
| `F1` (or `?` on a list) | open or close the manual at the page for this question |
| Esc | go back one question |
| Ctrl+Q | quit — at a question, or once it has finished |

In the manual panel, type a link's number, `/words` to search, `t` for the
contents, `n` / `p`, or `b` — the same commands as
[`ovid2 help`](../00-welcome/how-to-use-this-manual.md#reading-it-in-the-terminal).
When the screen closes, everything it reported is printed to the terminal, so
the address and the password stay in the scrollback.

Over a pipe, on a small or `dumb` terminal, or with `--plain`, the installer
asks the same questions one line at a time: Enter for the default, `?` for
help, `b` to go back, `q` to quit. `--no-motion` keeps the logo still.
Nothing is changed until you confirm the plan.

To skip the questions:

```bash
./install.sh --deployment trial --yes
```

## What you need

| Deployment | Needs | State |
| --- | --- | --- |
| **Quick test** | Python 3.11+, one free local port | available |
| Developer instance | a source checkout | available — hands over to [`ovid2 dev`](dev-instances.md) |
| Single user | Python 3.11+; Docker only for container runs | available — see [Single-user installation](single-user.md) |
| System service | sudo, systemd; Docker for container runs | available — the installer writes the plan, root runs it: [Deployment](../08-operations/deployment.md#install-with-the-installer) |

## What the quick test does

1. Checks the machine and reserves a local port.
2. Creates one folder, `~/.local/share/ovid2/trials/<name>`, holding the
   configuration, state, logs and sample data. Nothing outside it is touched.
3. Turns sign-in **on** and generates a first-admin password. It is shown
   once, at the end, and stored nowhere.
4. Installs the sample data and applies a
   [settings profile](../08-operations/profiles.md): a DuckDB engine, one
   storage account and two addresses.
5. Starts the web panel and the worker.
6. Offers the **true test** (below), then shows the
   [system report](../08-operations/system-check.md).

Open the address it prints, choose the break-glass sign-in and enter the
password. From another computer, tunnel first:
`ssh -L 8100:127.0.0.1:8100 <server>`.

> [!NOTE]
> A quick test runs pipelines in-process on DuckDB. Health checks, analysis,
> copy and move runs need Docker and are not available in it. The panel
> answers on the server itself only.

## The true test

The true test runs the sample pipeline for real — submitted to the web panel,
picked up by the worker, executed on the engine — and checks that the output
tables hold the expected rows. It is **optional**: answer *no* (or pass
`--skip-test`) and run it whenever you like.

```bash
ovid2 install trial selftest <name>     # in a quick-test installation
ovid2 selftest                          # in any installation
```

## Afterwards

```bash
ovid2 install trial ls                  # every quick-test installation
ovid2 install trial status <name>
ovid2 install trial down <name>         # stop it
ovid2 install trial up <name>           # start it again
ovid2 install trial report <name>       # the system report
ovid2 install trial run <name> -- profile list    # any ovid2 command inside it
ovid2 install trial down <name> --purge # stop it and delete its folder
```

If you lose the password:
`ovid2 install trial run <name> -- web reset-break-glass`.

When you want to keep going for real, turn the quick test into a
[single-user installation](single-user.md#from-a-quick-test):
`ovid2 install --from-trial <name>`.

## Options

| Option | Effect |
| --- | --- |
| `--deployment <type>` | answer the first question up front |
| `--name <name>` | name of the installation |
| `--root <folder>` | put a quick test somewhere else |
| `--yes` | take every default, ask nothing |
| `--skip-test` | do not run the true test |
| `--dry-run` | show the plan and the profile; change nothing |
| `--verify` | only run the system report with the true test |
| `--no-color` | plain text (also `NO_COLOR=1`) |

`install.sh` reads `OVID2_INSTALL_VENV` (the environment to use),
`OVID2_INSTALL_SOURCE` (what to install), `OVID2_INSTALL_PYTHON` (which
interpreter) and `OVID2_INSTALL_UPGRADE=1` (reinstall).
