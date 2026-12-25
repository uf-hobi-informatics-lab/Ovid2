---
title: Settings profiles
summary: Save the whole installation's settings as one YAML document, compare it with the live state, and switch between saved profiles.
audience: [admin]
---

A **settings profile** is one YAML document that describes a whole
installation: the global settings, the environment-driven runtime settings,
the enabled domain packs, and each workspace's connections, addresses, engines
and assistant model connections. Profiles are saved under a name, so you can
keep several (`laptop`, `staging`, `prod`) and switch between them.

A profile is a **snapshot you apply**, not a new place where settings live.
`settings.json` and the per-workspace files described in
[Configuration](configuration.md) stay the live stores. Capturing reads them;
applying writes them through the same validating, audited writers the panel
uses.

> [!IMPORTANT]
> A profile never holds a secret value. A resource names its secrets file
> (`secret_ref`); the file itself stays in `secrets.d/`
> (see [Secrets](secrets.md)). A profile with a password, token or key typed
> into it is refused.

## The document

```yaml
ovid2_profile: 1
name: prod
description: Production server
runtime:                      # environment-driven; a change needs a restart
  web: { bind: "127.0.0.1:8088", public_url: "https://ovid.example.org", max_parallel_jobs: 2 }
  execution_mode: container
settings:                     # exactly settings.json
  defaults: { engine: duck }
  auth: { enabled: true }
packs:
  enabled: [pcornet]
workspaces:
  default:
    engines:
      duck: { type: duckdb, args: {} }
    connections:
      lake: { type: s3, args: { bucket: demo-bucket }, secret_ref: lake }
    addresses: {}
    llms: {}
```

Every section is optional. An unknown key is an error, so a typo is caught
when the profile is checked rather than silently ignored.

| Section | Applying it… |
| --- | --- |
| `runtime` | merges the listed fields into the managed block of `web.env`; services must be restarted |
| `settings` | replaces `settings.json`; leave out `auth` to keep sign-in exactly as it is |
| `packs` | replaces the enabled-pack list |
| `workspaces` | creates or updates the listed resources; nothing is ever deleted |

## Commands

```bash
ovid2 profile capture prod            # save the live installation as "prod"
ovid2 profile list                    # stored profiles; the active one is marked
ovid2 profile show prod
ovid2 profile edit prod               # form or YAML, full screen
ovid2 profile validate prod           # or a path to a YAML file
ovid2 profile diff prod               # what applying it would change
ovid2 profile apply prod              # asks for confirmation
ovid2 profile delete old-test
```

Profiles are stored in `~/.config/ovid2/profiles/<name>.yaml`
(`OVID2_PROFILES_DIR` moves the directory). `list` shows whether the
installation was **modified since** the active profile was applied.

## In the terminal

```bash
ovid2 profile edit prod
```

opens the profile full screen, with two tabs on the same document:

- **Form** — the sections fold; a value that must come from a list (an engine
  type, a secrets file, a pack, a timezone) is a list; the description of the
  field in focus is shown under the form. *Add to …* and *Remove …* manage
  named entries such as connections.
- **YAML** — the text itself. Comments are kept when the form changes a value.

Findings are listed at the bottom as you type. `Ctrl+S` saves, `F1` opens this
manual beside the editor, `Ctrl+Q` leaves (twice, to drop unsaved changes). A
profile whose YAML cannot be read is not saved; one with findings is, so you
can finish it later. Editing changes nothing on the installation — that is
`ovid2 profile apply`.

On a terminal smaller than 80 x 24, or with `--editor`, the YAML opens in
`$VISUAL` / `$EDITOR` and is checked when you close it.

## In the web panel

**Settings → Settings profiles** (`/settings/profiles`, administrators only)
does the same from the browser:

- **Save current settings** captures the live installation under a name.
- Open a profile to edit it as a **Form** — sections with boxes and dropdowns,
  each explained under its "?" — or as **YAML**, with findings marked as you
  type. Both edit the same document; switch at any time.
- **Preview changes** shows exactly what applying would change, next to what is
  there now. **Apply profile** is enabled once the preview has no errors.

Two things differ from the terminal:

- The panel never writes the environment file. Runtime changes are listed as
  *waiting for a terminal*, with the command to run on the server.
- Switching sign-in off, and deleting a stored profile, wait for a second
  person's [approval](../07-assistant/approvals.md).

## What an apply does

1. **Checks everything first.** The schema, each resource against its type's
   fields, and the safety rules below. While any error or blocker stands,
   nothing is written.
2. **Saves a snapshot** of the live state as `auto-<time>-before-<name>` (the
   ten most recent are kept). Applying that snapshot undoes the change.
3. **Writes in order:** connections, addresses, engines, model connections,
   packs, `settings.json`, then the environment file.
4. **Records** the profile as active and writes a `profile.applied` audit row.

> [!WARNING]
> An apply is not atomic across files. If a write fails part-way, Ovid2
> re-applies the snapshot and reports `rolled back`; check `ovid2 profile diff`
> afterwards.

## Safety rules

| Situation | Result |
| --- | --- |
| A secret value typed into the profile | error |
| A `secret_ref` whose secrets file does not exist | blocker — create the secret first |
| The profile switches sign-in **off** | needs `--allow-auth-off` and a typed confirmation; refused when run unattended (`--yes`) |
| Sign-in off together with a non-loopback bind | blocker, with no override |
| The installation changed between preview and apply | refused — preview again |

The deployment mode (`OVID2_DEPLOYMENT`) is not a profile field: a profile
cannot turn a production installation into a development one.

Some `settings` fields are stored but not yet read by any service (the
polling intervals, e-mail notifications, retention days). The schema marks
them `x-ovid2-status: inert`.

Reference: [`ovid2 profile`](../10-reference/cli.md) ·
[environment variables](../10-reference/environment.md).
