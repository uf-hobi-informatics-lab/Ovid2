---
title: Configure — LLMs, secrets, CDMs, settings, setup
summary: The remaining configuration pages and what each one controls.
audience: [user, admin]
---

## LLMs

**Connect → LLMs** (`/llms`, needs `manage_config`) lists the models Agent
Ovid can use. **Routing** below the list says which one answers: *System 1*
first, with the confidence it needs, and the *General* model when System 1
is not sure. It also switches Agent Ovid and its look-ups on and off. Full
guide: [Assistant & agents](../07-assistant/index.md).

## Secrets

**Connect → Secrets** (`/secrets`, needs `manage_secrets`) lists every file
in `secrets.d/` with the names of its keys and whether anything uses it. You
can create, change and delete a secret. **Values are never shown**: the
pages only name the keys.

## CDMs

**Admin → CDMs** (`/cdms`) lists every registered data model. Open one to see its tables and their
fields, its id columns, and the columns that have a list of codes. Everyone can see this page. Researchers:
[Data & data models](../05-data/index.md).

## Settings

**Admin → Settings** (`/settings`, `admin_all`) edits
`$XDG_CONFIG_HOME/ovid2/settings.json`:

| Section | Keys |
| --- | --- |
| Defaults | `engine` and `workers` of a run that doesn't name them |
| Worker | `poll_interval_seconds`, `route_dispatch_enabled` (cron / interval / watch on or off) |
| Display | `display_timezone`, `dashboard_poll_ms`, `run_events_poll_ms` |
| E-mail | SMTP host, port, from, to, secret ref (batch completion e-mails) |
| Retention | `event_log_days` (30), `web_jobs_days` (90) |
| Ovid2's own records | the storage account for them |

Authentication (`auth`) and assistant routing (`llm`) live in the same
file. See [Configuration](../08-operations/configuration.md).

## Setup wizard

**Admin → Setup wizard** (`/install`, `admin_all`) is a checklist for a
fresh server:

1. **Folders** for settings and secrets (the same as `ovid2 init`).
2. **Snowflake sign-in**, when you use Snowflake.
3. **Storage**: storage accounts and locations.
4. **Docker image**: is it on this server, and *Build the image*.
5. **Scheduler service**: the commands to run as root.
6. **Packages**: check that a package can be loaded.

Each step says *Done* or *To do* and why, so you can come back later.
