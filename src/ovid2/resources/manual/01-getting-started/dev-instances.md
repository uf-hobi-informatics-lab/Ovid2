---
title: Dev instances on a shared server
summary: Give every developer a private web panel and worker with its own port, state, cookie, image tag and command.
audience: [developer]
---

When several people share one server, each runs their own Ovid2 with
`ovid2 dev`. Instances never share ports, state, session cookies or Docker
image tags, either with each other or with the production deployment.

An instance runs the code of the `ovid2` that started it. So each developer
works in **their own clone**, on **their own branch**, with **their own
virtualenv**, and never runs someone else's checkout.

## Guided set-up (recommended)

From your own clone, run the installer and choose **Developer instance**:

```bash
cd ~/work/ovid2
./install.sh            # or: .venv/bin/ovid2 install --deployment dev
```

It walks you through each step. Type `?` at any question for its help
(or press F1 in the full-screen interface), and `b` to go back.

| Step | Question | What to choose |
| --- | --- | --- |
| Instance | Name | A short name per piece of work, such as `feat-x`. An existing name is refused; start that instance with `ovid2 dev up <name>` instead. |
| Code | Which Ovid2 code to run | **Your source checkout, editable** runs your clone's `.venv`; the installer creates it (`pip install -e ".[web,dev]"`) when it is missing. **Another Python** takes any interpreter that can import `ovid2`, for example another clone's `.venv/bin/python`. |
| Data | Reference material | **A shared material folder** reuses read-only vocabularies and CDM files. **Its own** keeps the instance completely apart. |
| Docker | Image for container runs | **Copy ovid2:latest** gives the instance its own tag at once. **Build it now** builds from your clone. **Later** skips it. |
| Services | MCP server | Only if you work on the agent tier. |
| Command | The command that calls Ovid2 for this instance | Defaults to `ovid2-<name>`. Must not be `ovid2`, an existing command, or another instance's command. |
| Start | Start when done | Starts the web panel and the worker. |

Before it changes anything, the installer shows a summary and the steps it
will run. It then:

1. checks Python, the port registry, Docker and whether `~/.local/bin` is on
   your `PATH`;
2. prepares the code;
3. creates the instance;
4. gives it its image tag;
5. writes its command;
6. starts it.

Each step reports what it did. If a step fails, fix the problem it names
and run `./install.sh --resume`.

### The instance's command

The command (for example `ovid2-feat-x`) is a small script in
`~/.local/bin`. It runs `ovid2` already pointed at that one instance, so
you never need `eval "$(ovid2 dev env …)"`:

```bash
ovid2-feat-x doctor
ovid2-feat-x etl --help
ovid2-feat-x image build --context ~/work/ovid2   # builds this instance's own image tag
```

The plain `ovid2` command keeps acting on your main installation. If
`~/.local/bin` is not on your `PATH`, the installer prints the line to add
to `~/.zshrc` or `~/.bashrc`.

Manage commands later with:

```bash
ovid2 dev alias feat-x                    # show it
ovid2 dev alias feat-x --set ovid2-fx     # rename it
ovid2 dev alias feat-x --remove           # remove it
```

`ovid2 dev down feat-x --purge` removes the command along with the instance.
A file in `~/.local/bin` that Ovid2 did not write is never changed or
deleted.

## Set up your own checkout by hand

If you prefer not to use the installer, do this once, in your own account.

1. **Clone the repository into your own folder and branch off.**

   ```bash
   git clone <repo-url> ~/work/ovid2
   cd ~/work/ovid2
   git switch -c feature/<topic>
   git config core.hooksPath scripts/git-hooks   # the repository's hooks
   ```

2. **Create your own virtualenv with an editable install.** It needs
   Python 3.11 or newer (3.14 is the target); an older system `python3`
   cannot run Ovid2.

   ```bash
   uv sync --extra dev --extra spark --extra web --extra mcp
   # or, without uv:
   python3.14 -m venv .venv && .venv/bin/pip install -e ".[dev,spark,web,mcp]"
   ```

   Because the install is editable, your instance runs whatever is in your
   clone.

3. **Point at the shared material folder.** `material/` is not in git, so a
   fresh clone has none. Without this setting an instance looks inside its
   own empty state tree. Put it in your shell profile so every instance gets
   it:

   ```bash
   export OVID2_MATERIAL_DIR=<shared-material-dir>
   ```

4. **Check that your account can use Docker** (`docker ps`). Pipeline runs
   start containers.

5. **Start your instance from your clone.** Always use the clone's own
   `ovid2`, never another one on your `PATH`:

   ```bash
   cd ~/work/ovid2
   .venv/bin/ovid2 dev up <name>
   ```

   It prints the URL. The instance listens on `127.0.0.1` only, so from your
   laptop open an SSH tunnel to the printed port and browse to it:

   ```bash
   ssh -L <port>:127.0.0.1:<port> <server>
   ```

6. **Run CLI commands against it** by loading its environment:

   ```bash
   eval "$(.venv/bin/ovid2 dev env <name>)"
   ```

### After you change code

| You changed | Do |
| --- | --- |
| Web panel, worker or CLI code | `.venv/bin/ovid2 dev restart <name>` |
| Code that runs inside the run container (pipeline, transformations, formatters, mappers, drivers, pipeline packages) | `<command> image build` (or `eval "$(.venv/bin/ovid2 dev env <name>)" && ovid2 image build`), run from your clone — builds the instance's own tag `ovid2:dev-<you>-<name>`, never the shared one |
| Static assets (JS, CSS) | hard-refresh the browser |

Share your work by committing on your branch, pushing it and opening a pull
request. Nothing you do touches anyone else's checkout or instance.

## Which copy, which instance?

Two separate things decide what happens when you type `ovid2`:

1. **Which copy of the code runs.** Your shell runs the first `ovid2` it
   finds on your `PATH`. Each clone's `.venv/bin/ovid2` runs *that* clone's
   code. Check with `type ovid2`.
2. **Which instance it acts on.** This comes from environment variables, not
   from the copy:

   | Your terminal | `ovid2 …` acts on | Image used by `ovid2 image build` and runs |
   | --- | --- | --- |
   | A plain terminal | the main installation on this account (`~/.config/ovid2/`, `~/.local/state/ovid2/`) — production, if this account runs it | `ovid2:latest` |
   | After `eval "$(.venv/bin/ovid2 dev env <name>)"` | dev instance `<name>` | `ovid2:dev-<you>-<name>` |
   | The instance's command (`ovid2-<name> …`) | dev instance `<name>`, in any terminal | `ovid2:dev-<you>-<name>` |

   `ovid2 dev up|down|restart|logs <name>` always manage the named dev
   instance, whatever the terminal. To see where a terminal points:

   ```bash
   echo ${OVID2_DEV_INSTANCE:-main}
   ```

   A new terminal is always plain. Keep one terminal per dev instance and run
   its `eval` there first, so a command meant for a dev instance never lands
   on the main installation.

### Give each copy its own command name

The guided set-up already gives every instance its own command (see
[The instance's command](#the-instances-command)). The steps below are for
naming a *copy of the code* rather than an instance.

If you keep more than one copy of the code (say a main clone and a test
clone), give each one its own name, so you never run the wrong one. `ovid2`
stays the copy already on your `PATH`; the other copy gets a new name such
as `ovid2-test`.

1. **Find your shell's settings file.** Run `echo $SHELL`. If it ends in
   `zsh` the file is `~/.zshrc`; if it ends in `bash` it is `~/.bashrc`.

2. **Back it up, then add the new name to the end of it.** Replace the path
   with your test clone's folder (for bash, use `~/.bashrc`):

   ```bash
   cp ~/.zshrc ~/.zshrc.bak
   echo 'alias ovid2-test=~/work/ovid2-test/.venv/bin/ovid2' >> ~/.zshrc
   ```

   Or open `~/.zshrc` in an editor and paste this line at the end:

   ```bash
   alias ovid2-test=~/work/ovid2-test/.venv/bin/ovid2
   ```

3. **Open a new terminal.** Terminals that were already open do not know the
   new name (or run `source ~/.zshrc` in one).

4. **Check it, then use it like `ovid2`:**

   ```bash
   type ovid2 ovid2-test          # two different paths
   ovid2-test dev up test         # an instance running the test copy's code
   eval "$(ovid2-test dev env test)"
   ```

An instance runs the code of whichever command last started or restarted
it, so always start and restart an instance with the same command name.

## Quick start

Run these from your clone (use `.venv/bin/ovid2`, or activate the
virtualenv first).

```bash
ovid2 dev up                       # start instance "default"; prints its URL
ovid2 dev up feature-x --mcp       # a second instance, plus an MCP server
ovid2 dev ls                       # your instances
ovid2 dev ls --all                 # every instance on the host
ovid2 dev logs feature-x worker -f
ovid2 dev restart                  # pick up code changes
ovid2 dev down feature-x           # stop and release the ports
ovid2 dev down feature-x --purge   # ...and delete its state
```

To run CLI commands against an instance, load its environment first:

```bash
eval "$(ovid2 dev env feature-x)"
ovid2 image build                  # builds ovid2:dev-<you>-feature-x, never the shared tag
```

## What is isolated

| Concern | Per instance |
| --- | --- |
| Web / MCP port | a leased pair from `8100-8199` (web even, MCP = web + 1) |
| State (jobs, audit, users, approvals) | `~/.local/share/ovid2-dev/<name>/state/` |
| Config, connections, engines, pipelines, settings, secrets | `<root>/config/ovid2/` (fresh from `ovid2 init`) |
| Work dir, archive, cache | `<root>/run/`, `<root>/state/ovid2/archive`, `<root>/cache/` |
| Session cookie | `ovid2_session_<user>_<name>` |
| Docker image tag | `ovid2:dev-<user>-<name>` (seeded from `ovid2:latest`; instances created before this change keep `ovid2:dev-<user>`) |
| Process logs | `<root>/logs/{web,worker,mcp}.log` |
| Command | `~/.local/bin/<alias>`, which only ever calls this instance |
| Run ids | an inherited `OVID2_INSTANCE_ID` is dropped, so runs never reuse another shell's container or network names |

Input data under `OVID2_DATA_DIR` is intentionally shared. Material
(`OVID2_MATERIAL_DIR`) is shared unless the guided set-up was told to give
the instance its own.

When an instance restarts, it keeps its own port pair, so no other instance
can take the port in the meantime. A lease is only held by live Ovid2
processes; a crashed instance whose process id was reused by another
program does not block the port.

Port leases live in a host-wide directory (`/var/tmp/ovid2-dev/ports/`).
Claims are serialised with `flock`. A lease whose processes have all died
is reclaimed automatically.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `OVID2_DEV_HOST` | `127.0.0.1` | bind address (a LAN address needs sign-in enabled for the instance) |
| `OVID2_DEV_PORT_RANGE` | `8100-8199` | inclusive port range |
| `OVID2_DEV_HOME` | `~/.local/share/ovid2-dev` | where instance trees live |
| `OVID2_DEV_REGISTRY` | `/var/tmp/ovid2-dev` | shared lease registry |
| `OVID2_DEV_BASE_IMAGE` | `ovid2:latest` | image the per-instance tag is seeded from |
| `OVID2_BIN_DIR` | `~/.local/bin` | where instance commands are written |

## Security note

Dev instances run with `OVID2_DEPLOYMENT=dev`, so sign-in is **off** and
secret scopes are only warned about. They bind to **loopback** by default;
reach one from another machine with an SSH tunnel.

To share an instance on the network, turn on sign-in for it first
(`eval "$(ovid2 dev env)"; ovid2 web reset-break-glass`, then set
`auth.enabled` to `true` in its `settings.json`; see
[Authentication & roles](../08-operations/auth.md)) and then
`ovid2 dev up --host <lan-ip>`. With sign-in off, a non-loopback host is
refused: an open panel on the network gives every visitor full admin,
including deleting pipeline packages and overwriting secrets.
`--insecure-allow-network-without-auth` overrides this; don't use it on a
shared network.

While auth is off, everyone using the instance also shares one
[assistant history](../07-assistant/sessions.md#who-can-see-my-sessions).
