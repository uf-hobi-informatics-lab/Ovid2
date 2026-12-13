---
title: Single-user installation with the installer
summary: Let the installer set Ovid2 up for real work in your own account, start it, and bring a quick test's settings along.
audience: [user, admin]
---

The **single-user** deployment is Ovid2 for one person on one machine: the web
panel and the worker run under your account, with your settings, engines and
storage. The installer asks a few questions, writes a
[settings profile](../08-operations/profiles.md) from the answers, applies it,
starts Ovid2 and checks it.

```bash
./install.sh            # from a checkout; or `ovid2 install` when Ovid2 is installed
```

Choose **Single user** at the first question. Nothing is changed until you
confirm the plan the installer shows.

## The questions

| Question | What it decides |
| --- | --- |
| Name | the name of the installation and of its settings profile |
| Where it lives | **your account** (`~/.config/ovid2`, `~/.local/state/ovid2` — what the rest of this manual assumes) or **a folder of its own** (everything under one directory) |
| Who reaches the panel | this machine only (`127.0.0.1`) or other computers on the network |
| Port | where the panel answers |
| How jobs run | **in the worker's own process** (DuckDB, no Docker; ETL pipelines only) or **in Docker containers** (every run kind and engine) |
| The image | for container runs: use the one that is there, build it now, or later |
| Domain packs | which packs to enable |
| Sample data | for in-process runs: the sample storage account and pipeline the true test uses |
| True test | whether to run the sample pipeline for real at the end |

> [!IMPORTANT]
> The installer always leaves sign-in **on**. When the installation has no
> administrator yet it generates a first-admin (break-glass) password, shows it
> once at the end and stores it nowhere. An existing administrator is kept. See
> [Authentication](../08-operations/auth.md).

Storage accounts with credentials are not asked for: add them afterwards in
the panel (*Configure*), or in the profile with
[`ovid2 profile edit`](../08-operations/profiles.md#in-the-terminal).

## Without the questions

Every question can be answered in advance, and `--yes` takes the default for
the rest:

```bash
ovid2 install --deployment user --name main \
  --set execution=inprocess --set port=8088 --yes
ovid2 install --deployment user --dry-run --yes      # show the plan and the profile only
```

`--set` takes the question's id: `location` (`account` / `folder`), `root`,
`exposure` (`local` / `network`), `port`, `execution` (`inprocess` /
`container`), `image` (`existing` / `build` / `later`), `packs`, `samples`,
`run_selftest`. `--root <folder>` is short for a folder of its own.

If you stop part-way, `ovid2 install --resume` keeps the answers already given.

## From a quick test

A [quick test](quick-test.md) can become the starting point:

```bash
ovid2 install --from-trial demo
```

The storage accounts and addresses you added while trying Ovid2 come over,
with the secrets files they name (copied with mode `0600`; a secret that
already exists is kept). The quick test's own engine and sample account are
left behind, a new first-admin password is generated, and every question is
asked again. The quick test itself is not touched — remove it with
`ovid2 install trial down demo --purge` when you no longer need it.

## Starting and stopping

The installer starts the panel and the worker. Later:

```bash
ovid2 launch                  # start (does nothing when already running)
ovid2 launch status           # do they run, and does the panel answer?
ovid2 launch down
ovid2 launch restart
ovid2 launch --profile staging        # apply a stored profile, then start with it
ovid2 launch --root ~/ovid2-main      # an installation in a folder of its own
ovid2 launch --root ~/ovid2-main run -- doctor --full    # any command, inside it
```

To have them restarted when they fail, run them as per-user systemd units
instead of plain background processes:

```bash
ovid2 launch --systemd        # writes ovid2-<name>-web / -worker units, enables and starts them
ovid2 launch status           # shows the units once they exist
ovid2 launch down             # stops and removes them
loginctl enable-linger        # keep them running after you log out
```

What is started — the address, how jobs run, the paths — is what the applied
settings profile says. To change it, edit the profile, apply it, and
`ovid2 launch restart`.

> [!NOTE]
> `ovid2 launch` runs the processes in the background under your account; they
> do not survive a reboot. For a shared server, use the system service
> described in [Deployment](../08-operations/deployment.md).

Reference: [`ovid2 install`, `ovid2 launch`](../10-reference/cli.md) ·
[System check](../08-operations/system-check.md).
