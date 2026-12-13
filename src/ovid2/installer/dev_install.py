"""The guided set-up of a developer instance (``ovid2 install`` → *Dev*).

The questions live in :mod:`ovid2.installer.flow.questions` (flags
``dev_setup`` and ``alias``); this module turns the answers into an
instance, step by step, saying what each step did:

1. check this machine (Python, the port registry, Docker, ``~/.local/bin``);
2. prepare the code — the checkout's own ``.venv`` with an editable install,
   created when missing;
3. create the instance folder and record the choices in ``instance.json``;
4. give the instance its own Docker image tag (copied or built);
5. write its command (alias) — a wrapper that runs ``ovid2 dev exec <name>``;
6. start it with ``ovid2 dev up`` under the chosen Python.

Everything the instance keeps is under ``ovid2 dev``'s instance root, its
ports come from the shared lease registry, and its image tag, session
cookie and command are its own: a new instance never touches another.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ovid2.cli import dev
from ovid2.installer.flow import questions
from ovid2.installer.plain import Cancelled, PlainUI

__all__ = ["DevPlan", "install_dev", "plan_from_answers"]

_HELP_PAGE = "ovid2 help 01-getting-started/dev-instances"


class DevPlan:
    """What the answers describe, resolved to paths and names.

    Attributes:
        name: Instance name.
        root: Instance root folder.
        code: ``checkout``, ``installer`` or ``other``.
        checkout: Source checkout (``None`` when not running from one).
        python: Interpreter the instance runs.
        create_venv: Whether the checkout's ``.venv`` must be created first.
        material_dir: Shared material folder, or ``""`` for the instance's own.
        image: The instance's Docker image tag.
        image_mode: ``tag``, ``build`` or ``later``.
        mcp: Whether the MCP server is started too.
        alias: The instance's command.
        start: Whether the instance is started at the end.
    """

    def __init__(self, answers: dict[str, Any]) -> None:
        """Resolve ``answers`` (already validated by the flow)."""
        self.name = str(answers["name"])
        self.root = dev.instance_root(self.name)
        self.code = str(answers.get("code") or "installer")
        self.checkout = questions.source_checkout()
        if self.code == "checkout" and self.checkout is not None:
            python = questions.checkout_python(self.checkout)
        elif self.code == "other":
            python = Path(str(answers["python"])).expanduser()
        else:
            python = Path(sys.executable)
        self.python = python
        self.create_venv = self.code == "checkout" and not python.exists()
        self.material_dir = (
            str(Path(str(answers["material_dir"])).expanduser())
            if answers.get("material") == "shared"
            else ""
        )
        self.image = dev.default_image(self.name)
        self.image_mode = str(answers.get("dev_image") or "later")
        self.mcp = bool(answers.get("mcp", False))
        self.alias = str(answers.get("alias") or "")
        self.start = bool(answers.get("start_now", True))

    def steps(self) -> list[str]:
        """Return the step titles, in order."""
        return [
            "Check this machine",
            *(["Prepare the code"] if self.create_venv else []),
            "Create the instance",
            *(["Give it its own Docker image"] if self.image_mode != "later" else []),
            *(["Add its command"] if self.alias else []),
            *(["Start it"] if self.start else []),
        ]

    def summary(self) -> list[tuple[str, str]]:
        """Return ``(label, value)`` lines describing the instance."""
        low, high = dev.port_range()
        branch = questions.git_branch(self.checkout) if self.checkout else ""
        code = str(self.python)
        if self.code == "checkout" and self.checkout is not None:
            code = f"{self.checkout}" + (f" (branch {branch})" if branch else "")
        image_how = {
            "tag": f"copied from {os.environ.get('OVID2_DEV_BASE_IMAGE', 'ovid2:latest')}",
            "build": "built from the source now",
            "later": "build it later",
        }.get(self.image_mode, self.image_mode)
        return [
            ("Instance", f"{self.name}  →  {self.root}"),
            ("Code", code),
            ("Python", str(self.python) + ("  (will be created)" if self.create_venv else "")),
            ("Material", self.material_dir or "its own folder inside the instance"),
            ("Image", f"{self.image}  ({image_how})"),
            ("Ports", f"a free pair from {low}-{high}, leased for this instance only"),
            ("Services", "web panel + job worker" + (" + MCP server" if self.mcp else "")),
            ("Command", str(dev.bin_dir() / self.alias) if self.alias else "none"),
            ("Sign-in", "off (dev instances listen on 127.0.0.1 only)"),
        ]


def plan_from_answers(answers: dict[str, Any]) -> DevPlan:
    """Return the :class:`DevPlan` the flow's answers describe."""
    return DevPlan(answers)


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def _run(
    ui: PlainUI,
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 3600,
    show: bool = False,
) -> bool:
    """Run ``argv`` with its output captured (the full-screen interface owns the
    terminal); print its lines when ``show`` is set or it failed."""
    try:
        done = subprocess.run(
            argv, env=env, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        ui.status("error", f"could not run {argv[0]}: {exc}")
        return False
    lines = (done.stdout + done.stderr).strip().splitlines()
    if show or done.returncode != 0:
        for line in lines[-25:]:
            ui.note(line)
    return done.returncode == 0


def _preflight(ui: PlainUI, plan: DevPlan) -> bool:
    """Check this machine for what the instance needs; return whether it can go on."""
    ok = True
    version = sys.version_info
    if version >= (3, 11):
        ui.status("ok", f"Python {version.major}.{version.minor}.{version.micro}")
    else:
        ui.status("error", f"Python {version.major}.{version.minor} — 3.11 or newer is needed")
        ok = False
    try:
        registry = dev.registry_dir() / "ports"
        low, high = dev.port_range()
        dev.list_leases()
        if registry.exists() and not os.access(registry, os.W_OK):
            raise PermissionError(f"{registry} is not writable")
        busy = sum(1 for lease in dev.list_leases() if lease.alive())
        free = (high - low + 1) // 2 - busy
        if free <= 0:
            ui.status("error", f"no free port pair in {low}-{high} (see `ovid2 dev ls --all`)")
            ok = False
        else:
            ui.status("ok", f"port registry {registry.parent}: {free} free pair(s) in {low}-{high}")
    except (OSError, ValueError) as exc:
        ui.status("error", f"the port registry cannot be used: {exc}")
        ok = False
    if plan.image_mode != "later":
        if questions.docker_available():
            ui.status("ok", "Docker found")
        else:
            ui.status("error", "Docker was not found; choose Later for the image")
            ok = False
    if plan.alias:
        if dev.bin_dir_on_path():
            ui.status("ok", f"{dev.bin_dir()} is on your PATH")
        else:
            ui.status("warning", f"{dev.bin_dir()} is not on your PATH yet")
            ui.note(f'Add this line to ~/.zshrc or ~/.bashrc:  export PATH="{dev.bin_dir()}:$PATH"')
    for other, root in dev.iter_instances():
        if other != plan.name:
            meta = dev.read_meta(root)
            if meta.get("image") == plan.image:
                ui.status("error", f"instance '{other}' already uses the image {plan.image}")
                ok = False
    return ok


def _prepare_code(ui: PlainUI, plan: DevPlan) -> bool:
    """Create the checkout's ``.venv`` with an editable install of Ovid2."""
    assert plan.checkout is not None
    venv = plan.python.parent.parent
    ui.status("working", f"creating {venv}")
    if not _run(ui, [sys.executable, "-m", "venv", str(venv)], timeout=300):
        ui.status("error", f"could not create {venv} (is the python3-venv package installed?)")
        return False
    ui.status("working", "installing your checkout in editable mode — this takes a few minutes")
    pip = [str(plan.python), "-m", "pip", "install", "--quiet"]
    _run(ui, [*pip, "--upgrade", "pip"], timeout=600)
    if not _run(ui, [*pip, "-e", f"{plan.checkout}[web,dev]"]):
        ui.status("error", "pip could not install the checkout; see the messages above")
        return False
    ui.status("ok", f"{venv} runs your checkout (editable)")
    return True


def _create(ui: PlainUI, plan: DevPlan) -> bool:
    """Create the instance tree and record the choices in ``instance.json``."""
    problem = questions.check_python(str(plan.python), {})
    if problem:
        ui.status("error", problem)
        return False
    host = dev.default_host()
    meta: dict[str, Any] = {
        **dev.read_meta(plan.root),
        "name": plan.name,
        "host": host,
        "image": plan.image,
        "python": str(plan.python),
        "material_dir": plan.material_dir,
        "mcp": plan.mcp,
        "alias": None,
        "setup": "incomplete",
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    env = dev.meta_env(plan.root, plan.name, meta, port=0, mcp_port=0)
    try:
        for line in dev.provision(plan.root, plan.name, env, python=str(plan.python)):
            ui.status("ok", line)
    except RuntimeError as exc:
        ui.status("error", str(exc))
        return False
    dev.write_meta(plan.root, meta)
    ui.status("ok", f"own config, state, secrets and database in {plan.root}")
    ui.status("ok", f"own session cookie {dev.cookie_name(plan.name)}")
    return True


def _image(ui: PlainUI, plan: DevPlan) -> bool:
    """Give the instance its own image tag (copied or built)."""
    if plan.image_mode == "tag":
        base = os.environ.get("OVID2_DEV_BASE_IMAGE", "ovid2:latest")
        done = subprocess.run(
            ["docker", "tag", base, plan.image], capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            ui.status("error", f"docker tag {base} {plan.image} failed: {done.stderr.strip()}")
            return False
        ui.status("ok", f"{plan.image} copied from {base}")
        return True
    if plan.checkout is None:
        ui.status("error", "no source checkout to build the image from")
        return False
    ui.status("working", f"building {plan.image} — this takes several minutes")
    env = dev.meta_env(plan.root, plan.name, dev.read_meta(plan.root))
    argv = [str(plan.python), "-m", "ovid2.cli", "image", "build", "--tag", plan.image,
            "--context", str(plan.checkout)]  # fmt: skip
    if not _run(ui, argv, env=env):
        ui.status("error", "the image build failed; see the messages above")
        return False
    ui.status("ok", f"{plan.image} built")
    return True


def _alias(ui: PlainUI, plan: DevPlan) -> bool:
    """Write the instance's command and record it."""
    try:
        path = dev.write_alias(plan.alias, plan.name, str(plan.python))
    except (ValueError, OSError) as exc:
        ui.status("error", str(exc))
        return False
    meta = dev.read_meta(plan.root)
    meta["alias"] = plan.alias
    dev.write_meta(plan.root, meta)
    ui.status("ok", f"{plan.alias} → ovid2 for '{plan.name}' ({path})")
    return True


def _start(ui: PlainUI, plan: DevPlan) -> tuple[bool, str]:
    """Start the instance under its own Python; return ``(ok, url)``."""
    argv = [str(plan.python), "-m", "ovid2.cli", "dev", "up", plan.name]
    if plan.mcp:
        argv.append("--mcp")
    if not _run(ui, argv, timeout=300, show=True):
        ui.status("error", f"the instance did not start; see `ovid2 dev logs {plan.name}`")
        return False, ""
    meta = dev.read_meta(plan.root)
    url = f"http://{meta.get('host')}:{meta.get('port')}"
    try:
        with urllib.request.urlopen(f"{url}/login", timeout=15) as reply:  # noqa: S310
            ui.status("ok", f"web panel answering at {url} (HTTP {reply.status})")
    except (urllib.error.URLError, OSError) as exc:
        ui.status("warning", f"{url} did not answer yet ({exc}); it may still be starting")
    return True, url


def _closing(ui: PlainUI, plan: DevPlan, url: str) -> None:
    """Print what to do next."""
    cmd = plan.alias or f"ovid2 dev exec {plan.name} --"
    ui.write()
    ui.write(ui.paint(f"Dev instance '{plan.name}' is ready", "ok", bold=True))
    if url:
        port = url.rsplit(":", 1)[-1]
        ui.write(f"  Open        {url}")
        ui.write(f"  From afar   ssh -L {port}:127.0.0.1:{port} <this-server>, then open {url}")
    else:
        ui.write(f"  Start       ovid2 dev up {plan.name}" + (" --mcp" if plan.mcp else ""))
    ui.write(f"  Use it      {cmd} doctor     {cmd} etl …     {cmd} help")
    ui.write(f"  Logs        ovid2 dev logs {plan.name} -f")
    ui.write(f"  After edits ovid2 dev restart {plan.name}")
    if plan.image_mode == "later":
        where = str(plan.checkout) if plan.checkout else "<checkout>"
        ui.write(f"  Image       {cmd} image build --context {where}   (builds {plan.image})")
    ui.write(f"  Stop        ovid2 dev down {plan.name}")
    ui.write(f"  Remove      ovid2 dev down {plan.name} --purge   (also removes its command)")
    ui.write("  All of them ovid2 dev ls")
    if plan.alias and not dev.bin_dir_on_path():
        ui.note(f"Open a new shell after adding {dev.bin_dir()} to PATH to use {plan.alias}.")
    ui.note(f"Help: {_HELP_PAGE}")


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------


def install_dev(
    ui: PlainUI, answers: dict[str, Any], args: argparse.Namespace, *, dry_run: bool
) -> int:
    """Set up (and start) a developer instance from the flow's answers.

    Args:
        ui: The front end.
        answers: Validated answers (``deployment``, ``name``, ``code`` …).
        args: The ``ovid2 install`` arguments (``--yes`` is on ``ui``).
        dry_run: Show the plan and stop.

    Returns:
        ``0`` on success, ``1`` when a step failed, ``2`` when the machine is
        not ready.
    """
    plan = plan_from_answers(answers)
    steps = plan.steps()
    ui.write()
    ui.write(ui.paint("Your dev instance", "installer", bold=True))
    width = max(len(label) for label, _ in plan.summary())
    for label, value in plan.summary():
        ui.write(f"  {label:<{width}}  {value}")
    ui.write(ui.paint("What will happen", "installer", bold=True))
    for number, title in enumerate(steps, start=1):
        ui.write(f"  {number}. {title}")
    if dry_run:
        return 0
    ui.write()
    if not ui.confirm("Proceed?", default=True):
        raise Cancelled

    actions: dict[str, Callable[[], bool]] = {
        "Check this machine": lambda: _preflight(ui, plan),
        "Prepare the code": lambda: _prepare_code(ui, plan),
        "Create the instance": lambda: _create(ui, plan),
        "Give it its own Docker image": lambda: _image(ui, plan),
        "Add its command": lambda: _alias(ui, plan),
    }
    url = ""
    for number, title in enumerate(steps, start=1):
        ui.write()
        ui.heading(title, number, len(steps))
        if title == "Start it":
            ok, url = _start(ui, plan)
        else:
            ok = actions[title]()
        if not ok:
            ui.note(f"Fix the problem above, then run `ovid2 install --resume`. ({_HELP_PAGE})")
            return 2 if number == 1 else 1
    meta = dev.read_meta(plan.root)
    meta["setup"] = "done"
    dev.write_meta(plan.root, meta)
    _closing(ui, plan, url)
    return 0


if __name__ == "__main__":
    raise SystemExit("run via `ovid2 install`")
