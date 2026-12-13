# Dev instances (`ovid2 dev`)

When several developers share one server, each runs their own Ovid2
(web panel + job worker, optionally the MCP server) with `ovid2 dev`.
Instances never share ports, state, session cookies or Docker image tags
with each other or with the production deployment.

An instance runs the code of the `ovid2` that started it, so each developer
works in their own clone, on their own branch, with their own virtualenv.
The full walkthrough is in the manual: *Getting started → Dev instances on a
shared server*.

## Guided set-up

`./install.sh` (or `ovid2 install`) → **Developer instance** asks, with `?`
help on every question: the instance name, which code to run (your
checkout's editable `.venv`, created if missing, or another Python), shared
or own material, the instance's Docker image (copy `ovid2:latest`, build,
or later), the MCP server, the instance's **command** (default
`ovid2-<name>`), and whether to start it. It shows a summary, then checks
the machine, prepares the code, creates the instance, tags the image,
writes the command and starts it (`src/ovid2/installer/dev_install.py`).

The command is a wrapper in `~/.local/bin` (`$OVID2_BIN_DIR`) that runs
`ovid2 dev exec <name> -- "$@"`: the CLI already pointed at that instance,
from any terminal. Manage it with `ovid2 dev alias <name> [--set C | --remove]`;
`ovid2 dev down <name> --purge` removes it. A file in that folder without
the `# ovid2-dev-alias:` marker is never touched.

## Quick start

```bash
# once, in your own account
git clone <repo-url> ~/work/ovid2 && cd ~/work/ovid2
git switch -c feature/<topic>
git config core.hooksPath scripts/git-hooks
uv sync --extra dev --extra spark --extra web --extra mcp   # or pip install -e ".[dev,spark,web,mcp]"
export OVID2_MATERIAL_DIR=<shared-material-dir>             # material/ is not in git

# from your clone (use .venv/bin/ovid2 or activate the venv)

ovid2 dev up                 # start instance "default"; prints its URL
ovid2 dev up feature-x --mcp # a second instance (+ MCP HTTP server)
ovid2 dev ls                 # your instances
ovid2 dev ls --all           # every instance on the host (all users)
ovid2 dev logs feature-x worker -f
ovid2 dev restart            # pick up code changes in the web/worker
ovid2 dev down feature-x     # stop and release the ports
ovid2 dev down feature-x --purge   # ... and delete its state
```

Run CLI commands (`ovid2 etl`, `ovid2 image build`, `ovid2 web create-user`,
…) against an instance by loading its environment first:

```bash
eval "$(ovid2 dev env feature-x)"
ovid2 image build            # builds ovid2:dev-<you>-feature-x, never the shared tag
```

The instance runs whatever `ovid2` you invoked it with, i.e. your own
checkout's editable install.

## What is isolated

| Concern | Per instance |
|---|---|
| Web / MCP port | leased pair from `8100-8199` (web even, MCP = web + 1) |
| State (`scheduler.db`, jobs, audit, users, approvals) | `~/.local/share/ovid2-dev/<name>/state/` |
| Config, connections, engines, LLMs, pipelines, `settings.json`, `secrets.d` | `<root>/config/ovid2/` (fresh from `ovid2 init`) |
| Work dir (compose files, event logs), archive, cache | `<root>/run/`, `<root>/state/ovid2/archive`, `<root>/cache/` |
| Session cookie | `ovid2_session_<user>_<name>` |
| Docker image tag | `ovid2:dev-<user>-<name>` (seeded from `ovid2:latest` via `docker tag`; an image already recorded in `instance.json` wins) |
| Process logs | `<root>/logs/{web,worker,mcp}.log` |
| Command | `~/.local/bin/<alias>` → `ovid2 dev exec <name>` |

Run containers are already isolated per run (`ovid2-*-<instance-id>`); an
inherited `OVID2_INSTANCE_ID`, `OVID2_DUCKDB_SCRATCH_ROOT`,
`OVID2_MCP_WORKSPACE` or `OVID2_EXECUTION_MODE` is dropped from an
instance's environment. Input data under `OVID2_DATA_DIR` is intentionally
shared; `OVID2_MATERIAL_DIR` too, unless `instance.json` records a
`material_dir` (the guided set-up always does — empty means the instance's
own).

## Port leases

Leases live in a host-wide sticky directory (`/var/tmp/ovid2-dev/ports/`)
so all accounts see each other's claims. A claim is serialised with
`flock` and only succeeds when the port pair is also bindable. A lease
whose processes are all dead (or whose PIDs now belong to a non-Ovid2
program) is reclaimed automatically, so a crash or a reboot never leaks a
port. `up` / `restart` keep the instance's own lease in place rather than
releasing it first, and an explicit `--port` may not take 8090/8091
(production).

## Settings

| Env var | Default | Meaning |
|---|---|---|
| `OVID2_DEV_HOST` | `127.0.0.1` | Bind address (`--host` per run; a LAN address needs sign-in enabled for the instance) |
| `OVID2_DEV_PORT_RANGE` | `8100-8199` | Inclusive port range |
| `OVID2_DEV_HOME` | `~/.local/share/ovid2-dev` | Where instance trees live |
| `OVID2_DEV_REGISTRY` | `/var/tmp/ovid2-dev` | Shared lease registry |
| `OVID2_DEV_BASE_IMAGE` | `ovid2:latest` | Image the per-dev tag is seeded from |

## Security note

Auth is off by default, so a dev instance listens on `127.0.0.1` only;
reach it with an SSH tunnel. To share it on the network, enable auth in the
instance first (`eval "$(ovid2 dev env)"; ovid2 web reset-break-glass`, then
turn `auth.enabled` on in its `settings.json`) and start it with
`--host <lan-ip>`. With auth off a non-loopback host is refused unless you
pass `--insecure-allow-network-without-auth`, which makes every visitor a
full admin using *your* connections.
