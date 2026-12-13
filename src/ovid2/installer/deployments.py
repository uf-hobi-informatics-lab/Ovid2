"""The deployment catalogue: every way the installer can set Ovid2 up.

A closed registry. Which questions the installer asks, which steps it runs and
what it warns about all derive from a deployment's *flags* — never from its
name (``tests/unit/installer/test_deployments.py``). The chosen id is recorded
in the settings profile as ``install.deployment``.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Every flag a deployment may carry.
FLAGS: frozenset[str] = frozenset(
    {
        "own_root",  # lives in one self-contained directory (asks a name)
        "samples",  # installs the sample data and pipeline
        "inprocess",  # runs pipelines in-process, no Docker
        "loopback_only",  # the panel is bound to this machine only
        "generated_admin",  # the installer generates the first admin password
        "foreground",  # processes are started by the installer, not systemd
        "selftest",  # the true test can run at the end
        "handoff_dev",  # handled by `ovid2 dev`
        "dev_setup",  # guided developer set-up: code, data, image, MCP, start
        "alias",  # gets a command of its own (a wrapper in ~/.local/bin)
        "named",  # has a name (asked)
        "paths",
        "network",
        "auth",
        "engines",
        "storage",
        "image",
        "packs",
        "services",
        "privileged",
    }
)


@dataclass(frozen=True)
class DeploymentSpec:
    """One deployment type.

    Attributes:
        id: Stable id (``install.deployment`` in a profile).
        label: Name shown in the chooser.
        summary: One line under the label.
        needs: What the machine must have.
        limits: What this deployment cannot do (shown before confirming).
        flags: Behaviour switches, a subset of :data:`FLAGS`.
        ready: Whether this build of the installer can carry it out.
        help_key: Manual page explaining it.
    """

    id: str
    label: str
    summary: str
    needs: tuple[str, ...]
    limits: tuple[str, ...] = ()
    flags: frozenset[str] = frozenset()
    ready: bool = True
    help_key: str = "01-getting-started/install"


DEPLOYMENTS: tuple[DeploymentSpec, ...] = (
    DeploymentSpec(
        id="trial",
        label="Quick test",
        summary="A complete Ovid2 in one folder, running in a minute. Nothing else is touched.",
        needs=("Python 3.11 or newer", "one free local port"),
        limits=(
            "Pipelines run in-process on DuckDB: no Docker, Java or Spark.",
            "Health checks, analysis, copy and move runs need Docker and are not available.",
            "The panel answers on this machine only (use an SSH tunnel from elsewhere).",
        ),
        flags=frozenset(
            {
                "named",
                "own_root",
                "samples",
                "inprocess",
                "loopback_only",
                "generated_admin",
                "foreground",
                "selftest",
            }
        ),
    ),
    DeploymentSpec(
        id="user",
        label="Single user",
        summary="Ovid2 in your own account: your settings, engines and storage.",
        needs=("Python 3.11 or newer", "Docker for container runs (optional)"),
        limits=(
            "Sign-in is on. The installer creates the first administrator when there is none.",
            "Without Docker, pipelines run in-process on DuckDB; other run kinds need Docker.",
            "Storage accounts and their secrets are added afterwards, in the panel.",
        ),
        flags=frozenset(
            {
                "named",
                "paths",
                "network",
                "auth",
                "engines",
                "storage",
                "image",
                "packs",
                "foreground",
                "selftest",
            }
        ),
        ready=True,
    ),
    DeploymentSpec(
        id="system",
        label="System service",
        summary="A shared server: a service account and systemd units for the team.",
        needs=("sudo", "systemd", "Docker for container runs"),
        limits=(
            "The installer never becomes root: it writes a plan and shows every step first.",
            "Root carries the plan out: sudo ovid2 install apply-system --plan … --sha256 …",
            "Sign-in is on; the first-admin password is printed once by that command.",
        ),
        flags=frozenset(
            {
                "named",
                "network",
                "engines",
                "image",
                "packs",
                "services",
                "privileged",
            }
        ),
        ready=True,
        help_key="08-operations/deployment",
    ),
    DeploymentSpec(
        id="dev",
        label="Developer instance",
        summary="An isolated instance for working on Ovid2 itself (sign-in off).",
        needs=("a source checkout",),
        flags=frozenset({"named", "own_root", "handoff_dev", "dev_setup", "alias"}),
        help_key="01-getting-started/dev-instances",
    ),
)


def get(deployment_id: str) -> DeploymentSpec:
    """Return the deployment with ``deployment_id``.

    Raises:
        KeyError: When no such deployment exists.
    """
    for spec in DEPLOYMENTS:
        if spec.id == deployment_id:
            return spec
    raise KeyError(deployment_id)


def ids() -> tuple[str, ...]:
    """Return every deployment id, in chooser order."""
    return tuple(spec.id for spec in DEPLOYMENTS)
