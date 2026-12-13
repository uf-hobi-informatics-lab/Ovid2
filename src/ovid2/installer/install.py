"""``ovid2 install`` — the assisted installer and launcher.

Asks how Ovid2 should be set up, shows what it is about to do, does it, then
verifies the result: an optional true test (``ovid2 selftest``) and the system
report (``ovid2 doctor --full``). It never talks to a language model — every
question, default and explanation is in :mod:`ovid2.installer.flow` and the
manual.

This module is the line-mode front end. ``ovid2 install trial …`` manages
quick-test installations afterwards (start, stop, test, report, remove).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from ovid2.cli import dev
from ovid2.installer import deployments, instance, theme, trial
from ovid2.installer.flow.engine import FlowEngine
from ovid2.installer.flow.questions import QUESTIONS
from ovid2.installer.plain import Cancelled, PlainUI

_TRIAL_ACTIONS = ("up", "down", "status", "ls", "selftest", "report", "run")


# ---------------------------------------------------------------------------
# Quick test
# ---------------------------------------------------------------------------


def _preflight(ui: PlainUI) -> bool:
    """Check what a quick test needs from this machine."""
    import importlib.util

    ok = True
    version = sys.version_info
    if version >= (3, 11):
        ui.status("ok", f"Python {version.major}.{version.minor}.{version.micro}")
    else:
        ui.status("error", f"Python {version.major}.{version.minor} — 3.11 or newer is needed")
        ok = False
    for module, why in (("duckdb", "the in-process engine"), ("fastapi", "the web panel")):
        if importlib.util.find_spec(module) is None:
            ui.status("error", f"{module} is not installed ({why}) — pip install 'ovid2[web]'")
            ok = False
        else:
            ui.status("ok", f"{module} available ({why})")
    return ok


def _show_report(ui: PlainUI, env: dict[str, str], root: Path) -> int:
    done = trial.run_cli(env, root, "doctor", "--full")
    for line in done.stdout.splitlines():
        ui.write(f"  {line}")
    return done.returncode


def _show_selftest(ui: PlainUI, env: dict[str, str], root: Path) -> bool:
    done = trial.run_cli(env, root, "selftest", "--json", timeout=900)
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        ui.status("error", "The true test did not report a result.")
        ui.note((done.stdout + done.stderr).strip()[-800:])
        return False
    via = "web panel + worker" if result.get("via") == "api" else "command line"
    rows = ", ".join(f"{t} {n} rows" for t, n in (result.get("tables") or {}).items())
    if result.get("ok"):
        ui.status("ok", f"True test passed in {result.get('seconds')} s ({via}; {rows})")
    else:
        ui.status("error", f"True test failed ({via}): {result.get('message')}")
        for line in str(result.get("log_tail") or "").splitlines()[-12:]:
            ui.note(line)
    for note in result.get("notes") or []:
        ui.note(note)
    return bool(result.get("ok"))


def _closing(ui: PlainUI, status: trial.TrialStatus, password: str | None) -> None:
    ui.write()
    ui.write(ui.paint("Quick test is running", "ok", bold=True))
    ui.write(f"  Open      {status.url}")
    if password:
        ui.write(f"  Sign in   choose the break-glass sign-in and enter:  {password}")
        ui.note("This password is shown once and stored nowhere. Keep it.")
    else:
        ui.write("  Sign in   with the password shown when this installation was created")
    ui.write(f"  Folder    {status.root}")
    where = "" if status.root == trial.trial_root(status.name) else f" --root {status.root}"
    ui.write(f"  Stop      ovid2 install{where} trial down {status.name}")
    ui.write(f"  Remove    ovid2 install{where} trial down {status.name} --purge")
    ui.write(f"  Test      ovid2 install{where} trial selftest {status.name}")
    ui.write(f"  Report    ovid2 install{where} trial report {status.name}")
    ui.note(
        "From another computer: ssh -L PORT:127.0.0.1:PORT <this server>, then open the address."
    )


def install_trial(
    ui: PlainUI, name: str, *, root: Path | None, run_test: bool, dry_run: bool
) -> int:
    """Create (or restart) a quick-test installation and verify it."""
    spec = deployments.get("trial")
    where = trial.trial_root(name, root)
    existing = trial.status(name, where)
    plan = [
        "Check this machine",
        "Reserve a local port",
        *([] if existing.exists else [f"Create the installation in {where}"]),
        "Install the sample data and apply the settings profile",
        "Start the web panel and the worker",
        *(["Run the true test (sample pipeline, for real)"] if run_test else []),
        "Show the system report",
    ]
    ui.write()
    ui.write(ui.paint("What will happen", "installer", bold=True))
    for number, planned in enumerate(plan, start=1):
        ui.write(f"  {number}. {planned}")
    ui.write(ui.paint("Good to know", "installer", bold=True))
    for limit in spec.limits:
        ui.note(limit)
    if dry_run:
        from ovid2.profiles import yamlio

        ui.write()
        ui.write(
            ui.paint("Settings profile that would be applied (port chosen at run time)", "dim")
        )
        ui.write(yamlio.dump(trial.build_profile(name, where, 0)))
        return 0
    if existing.running:
        ui.status("ok", f"'{name}' is already running at {existing.url}")
        return 0
    ui.write()
    if not ui.confirm("Proceed?", default=True):
        raise Cancelled

    total = len(plan)
    step = 0

    def begin(title: str) -> None:
        nonlocal step
        step += 1
        ui.write()
        ui.heading(title, step, total)

    try:
        begin("Check this machine")
        if not _preflight(ui):
            return 2
        begin("Reserve a local port")
        lease, env = trial.reserve(name, where)
        ui.status("ok", f"127.0.0.1:{lease.port}")
        password: str | None = None
        if not existing.exists:
            begin("Create the installation")
            password = trial.provision(where, name, env)
            ui.status("ok", f"created {where}")
            ui.status("ok", "sign-in is on; a first-admin password was generated")
        begin("Sample data and settings")
        for line in trial.configure(where, name, env, lease.port):
            if line.strip().startswith(("wrote", "Profile")):
                ui.status("ok", line.strip())
        begin("Start the web panel and the worker")
        status = trial.start(name, lease, env)
        ui.status("ok", f"web panel answering at {status.url}")
        ui.status("ok", f"worker running (pid {status.pids.get('worker', '?')})")
        tested = True
        if run_test:
            begin("True test")
            tested = _show_selftest(ui, env, where)
        begin("System report")
        code = _show_report(ui, env, where)
    except trial.TrialError as exc:
        ui.status("error", str(exc))
        return 1
    _closing(ui, status, password)
    return 0 if tested and code < 2 else 1


def _trial_entry(args: argparse.Namespace, ui: PlainUI) -> int:
    action = args.trial_action
    root = Path(args.root).expanduser() if args.root else None
    if action == "ls":
        found = trial.list_trials()
        for item in found:
            ui.write(f"{item.name:<20} {'running' if item.running else 'stopped':<8} {item.url}")
        if not found:
            ui.write("No quick-test installations.")
        return 0
    name = args.name or "trial"
    try:
        if action == "status":
            item = trial.status(name, root)
            state = "running" if item.running else ("stopped" if item.exists else "not installed")
            ui.write(f"{item.name}: {state}  {item.url}  ({item.root})")
            return 0 if item.exists else 1
        if action == "up":
            return install_trial(ui, name, root=root, run_test=False, dry_run=False)
        if action == "down":
            where = trial.trial_root(name, root)
            if args.purge and not (
                ui.assume_yes or ui.confirm(f"Delete {where} and everything in it?", default=False)
            ):
                args.purge = False
            trial.stop(name, root, purge=args.purge)
            ui.status("ok", f"'{name}' stopped" + (f"; removed {where}" if args.purge else ""))
            return 0
        env = trial.stored_env(name, root)
        where = trial.trial_root(name, root)
        if action == "selftest":
            return 0 if _show_selftest(ui, env, where) else 1
        if action == "report":
            return _show_report(ui, env, where)
        done = subprocess.run(  # action == "run"
            [sys.executable, "-m", "ovid2.cli", *args.command], cwd=where, env=env, check=False
        )
        return done.returncode
    except trial.TrialError as exc:
        ui.status("error", str(exc))
        return 1


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------


def _place(answers: dict[str, Any], args: argparse.Namespace) -> instance.Place:
    """Return the installation the answers (and ``--root``) point at."""
    if args.root:
        return instance.Place(str(answers["name"]), Path(args.root).expanduser())
    if answers.get("location") == "folder":
        return instance.Place(str(answers["name"]), Path(str(answers["root"])).expanduser())
    return instance.Place(str(answers["name"]))


def _promoted(trial_name: str, answers: dict[str, Any]) -> dict[str, Any]:
    """Return the workspaces a quick test hands over, with the secrets they name.

    The quick test's own engine is left behind; its sample resources come over
    only when the new installation keeps the samples (the installer adds them
    itself). Returns ``{"workspaces": …, "secrets": {name: path}}``.
    """
    from ovid2.installer import samples
    from ovid2.profiles import yamlio

    root: Path | None = None
    if "/" in trial_name:  # a quick test that lives in a folder given with --root
        root = Path(trial_name).expanduser()
        trial_name = str(dev.read_meta(root).get("name") or root.name)
    root = trial.trial_root(trial_name, root)
    export = "handover"
    stored = root / "config" / "ovid2" / "profiles" / f"{export}.yaml"
    done = trial.run_cli(
        trial.stored_env(trial_name, root), root, "profile", "capture", export, "--force"
    )
    if done.returncode != 0 or not stored.is_file():
        raise trial.TrialError(f"Could not read the settings of quick test '{trial_name}'.")
    doc, _issues = yamlio.parse(stored.read_text(encoding="utf-8"))
    skip = {samples.CONNECTION, samples.INPUT_ADDRESS, samples.OUTPUT_ADDRESS, trial.ENGINE}
    workspaces: dict[str, Any] = {}
    wanted: dict[str, Path] = {}
    for slug, kinds in ((doc or {}).get("workspaces") or {}).items():
        for kind, items in (kinds or {}).items():
            for name, body in (items or {}).items():
                if name in skip or (body or {}).get("connection") in skip:
                    continue
                workspaces.setdefault(slug, {}).setdefault(kind, {})[name] = body
                ref = (body or {}).get("secret_ref")
                source = root / "config" / "ovid2" / "secrets.d" / f"{ref}.json"
                if ref and source.is_file():
                    wanted[str(ref)] = source
    return {"workspaces": workspaces, "secrets": wanted}


def _copy_secrets(place: instance.Place, sources: dict[str, Path], ui: PlainUI) -> None:
    """Copy secrets files (0600) the promoted resources name; never overwrite one."""
    import shutil

    target = place.config_dir / "secrets.d"
    target.mkdir(parents=True, exist_ok=True)
    os.chmod(target, 0o700)
    for name, source in sorted(sources.items()):
        destination = target / f"{name}.json"
        if destination.exists():
            ui.status("ok", f"secret '{name}' already exists here; kept")
            continue
        shutil.copyfile(source, destination)
        os.chmod(destination, 0o600)
        ui.status("ok", f"secret '{name}' brought over from the quick test")


def _build_image(ui: PlainUI, place: instance.Place) -> bool:
    ui.status("working", "building the image — this takes several minutes")
    done = trial.run_cli(place.env(), place.cwd, "image", "build", "--tag", "ovid2:latest",
                         timeout=3600)  # fmt: skip
    if done.returncode != 0:
        ui.status("error", "The image build failed. Run `ovid2 image build` to see why.")
        ui.note((done.stdout + done.stderr).strip()[-600:])
        return False
    ui.status("ok", "image ovid2:latest built")
    return True


def _closing_user(ui: PlainUI, status: instance.InstanceStatus, password: str | None) -> None:
    place = status.place
    where = f" --root {place.root}" if place.root is not None else ""
    ui.write()
    ui.write(ui.paint("Ovid2 is running", "ok", bold=True))
    ui.write(f"  Open      {status.url}")
    if password:
        ui.write(f"  Sign in   choose the break-glass sign-in and enter:  {password}")
        ui.note("This password is shown once and stored nowhere. Keep it.")
    else:
        ui.write("  Sign in   with the administrator this installation already has")
    ui.write(f"  Lives in  {place.label}")
    ui.write(f"  Stop      ovid2 launch down{where}")
    ui.write(f"  Start     ovid2 launch{where}")
    ui.write(
        f"  Settings  ovid2 profile edit {place.name}   (then: ovid2 profile apply {place.name})"
    )
    inside = f"ovid2 launch{where} run -- " if where else "ovid2 "
    ui.write(f"  Report    {inside}doctor --full")
    ui.note("Storage accounts, engines and people are added in the panel, under Configure.")


def install_user(
    ui: PlainUI, answers: dict[str, Any], args: argparse.Namespace, *, dry_run: bool
) -> int:
    """Set up, start and verify a single-user installation."""
    spec = deployments.get(str(answers["deployment"]))
    place = _place(answers, args)
    profile = instance.build_profile(place, answers)
    promoted: dict[str, Any] = {"workspaces": {}, "secrets": {}}
    if args.from_trial:
        try:
            promoted = _promoted(args.from_trial, answers)
        except trial.TrialError as exc:
            ui.status("error", str(exc))
            return 1
        for slug, kinds in promoted["workspaces"].items():
            for kind, items in kinds.items():
                profile["workspaces"].setdefault(slug, {}).setdefault(kind, {}).update(items)
    in_process = profile["runtime"]["execution_mode"] == "inprocess"
    run_test = bool(answers.get("run_selftest")) and "paths" in profile["runtime"]
    build = answers.get("image") == "build"
    existing = instance.status(place)
    plan = [
        "Check this machine",
        f"Create the installation in {place.label}"
        if not existing.exists
        else f"Update the installation in {place.label}",
        *(["Build the Ovid2 image"] if build else []),
        "Apply the settings profile",
        "Start the web panel and the worker",
        *(["Run the true test (sample pipeline, for real)"] if run_test else []),
        "Show the system report",
    ]
    ui.write()
    ui.write(ui.paint("What will happen", "installer", bold=True))
    for number, planned in enumerate(plan, start=1):
        ui.write(f"  {number}. {planned}")
    if args.from_trial:
        count = sum(len(i) for k in promoted["workspaces"].values() for i in k.values())
        ui.note(f"Brings over {count} item(s) and {len(promoted['secrets'])} secret(s) "
                f"from quick test '{args.from_trial}'.")  # fmt: skip
    ui.write(ui.paint("Good to know", "installer", bold=True))
    for limit in spec.limits:
        ui.note(limit)
    if dry_run:
        from ovid2.profiles import yamlio

        ui.write()
        ui.write(ui.paint("Settings profile that would be applied", "dim"))
        ui.write(yamlio.dump(profile))
        return 0
    ui.write()
    if not ui.confirm("Proceed?", default=True):
        raise Cancelled

    total = len(plan)
    step = 0

    def begin(title: str) -> None:
        nonlocal step
        step += 1
        ui.write()
        ui.heading(title, step, total)

    try:
        begin("Check this machine")
        if not _preflight(ui):
            return 2
        host, _, port = str(profile["runtime"]["web"]["bind"]).rpartition(":")
        if existing.running:
            ui.status("ok", "the installation is running; it will be restarted")
            instance.stop(place)
        if not instance.port_is_free(host, int(port)):
            ui.status("error", f"{host}:{port} is already in use — choose another port")
            return 2
        ui.status("ok", f"{host}:{port} is free")
        if not in_process:
            ui.status("ok", "Docker found")
        begin("Create the installation" if not existing.exists else "Update the installation")
        password = instance.provision(place)
        ui.status("ok", f"directories ready in {place.label}")
        if password:
            ui.status("ok", "sign-in is on; a first-admin password was generated")
        else:
            ui.status("ok", "sign-in is on; the existing administrator is kept")
        if promoted["secrets"]:
            _copy_secrets(place, promoted["secrets"], ui)
        if build:
            begin("Build the Ovid2 image")
            if not _build_image(ui, place):
                return 1
        begin("Apply the settings profile")
        for line in instance.configure(place, profile):
            if line.strip().startswith(("wrote", "Profile")):
                ui.status("ok", line.strip())
        begin("Start the web panel and the worker")
        status = instance.start(place)
        ui.status("ok", f"web panel answering at {status.url}")
        ui.status("ok", f"worker running (pid {status.pids.get('worker', '?')})")
        tested = True
        if run_test:
            begin("True test")
            tested = _show_selftest(ui, place.env(), place.cwd)
        begin("System report")
        code = _show_report(ui, place.env(), place.cwd)
    except (instance.InstanceError, trial.TrialError) as exc:
        ui.status("error", str(exc))
        return 1
    _closing_user(ui, status, password)
    _state_path().unlink(missing_ok=True)
    return 0 if tested and code < 2 else 1


def _plan_paths() -> tuple[Path, Path]:
    """Return where the system plan and its shell-script form are written."""
    from ovid2.config import paths

    folder = Path(paths.state_dir()) / "install"
    return folder / "system-plan.json", folder / "system-plan.sh"


def install_system(
    ui: PlainUI, answers: dict[str, Any], args: argparse.Namespace, *, dry_run: bool
) -> int:
    """Prepare a system installation: the profile and the plan root carries out."""
    import shutil

    from ovid2.installer import units
    from ovid2.profiles import envfile, yamlio

    spec = deployments.get(str(answers["deployment"]))
    name, user = str(answers["name"]), str(answers["service_user"])
    profile = instance.build_profile(instance.Place(name), {**answers, "samples": False})
    profile["description"] = "System installation, written by the installer."
    profile["install"] = {"deployment": spec.id, "service_user": user}
    beside = Path(sys.executable).parent / "ovid2"  # the install that is running now
    program = str(beside) if beside.is_file() else (shutil.which("ovid2") or "/usr/bin/ovid2")
    plan = units.system_plan(
        user=user,
        ovid2_bin=program,
        services=("web", "worker"),
        profile_name=name,
        profile_yaml=yamlio.dump(profile),
        env_text=envfile.render_env(profile["runtime"]),
    )
    digest = units.plan_sha256(plan)
    if args.print_sudo_plan:
        ui.write(units.plan_script(plan))
        return 0
    ui.write()
    ui.write(ui.paint("What root will do — every step", "installer", bold=True))
    for number, op in enumerate(plan.ops, start=1):
        what = " ".join(part for part in (op.kind, op.target, *op.args) if part)
        owner = f"  [{op.owner or 'root'} {op.mode}]" if op.mode else ""
        ui.write(f"  {number:>2}. {what}{owner}")
        if op.note:
            ui.note(f"    {op.note}")
    ui.write(ui.paint("Good to know", "installer", bold=True))
    for limit in spec.limits:
        ui.note(limit)
    if program.startswith(("/home/", "/root/")):
        ui.status("warning", f"{program} is under a home directory: the account '{user}' "
                  "must be able to read it. /opt is the usual place for a shared install.")  # fmt: skip
    if dry_run:
        ui.write()
        ui.write(ui.paint("Settings profile the plan applies", "dim"))
        ui.write(yamlio.dump(profile))
        return 0
    plan_file, script_file = _plan_paths()
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    for path, text in ((plan_file, json.dumps(plan.as_dict(), indent=2)),
                       (script_file, units.plan_script(plan))):  # fmt: skip
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    command = ["sudo", program, "install", "apply-system", "--plan", str(plan_file),
               "--sha256", digest]  # fmt: skip
    ui.write()
    ui.status("ok", f"plan written to {plan_file}")
    ui.status("ok", f"the same as a shell script: {script_file}")
    ui.write(ui.paint("Run this as an administrator:", "installer", bold=True))
    ui.write("  " + " ".join(command))
    _state_path().unlink(missing_ok=True)
    interactive = sys.stdin.isatty() and getattr(ui, "can_run_privileged", True)
    if ui.assume_yes or not interactive or not ui.confirm("Run it now with sudo?", default=False):
        ui.note("Nothing was changed on the system. The plan is ready when you are.")
        return 0
    done = subprocess.run(command, check=False)
    if done.returncode != 0:
        ui.status("error", "The plan did not complete. Nothing is hidden: read the output above.")
        return 1
    host, _, port = str(profile["runtime"]["web"]["bind"]).rpartition(":")
    ui.status("ok", f"services installed; the panel answers on {host}:{port}")
    ui.note("Check them: systemctl status ovid2-web.service ovid2-web-worker.service")
    return 0


def _apply_system_entry(args: argparse.Namespace, ui: PlainUI) -> int:
    """``ovid2 install apply-system`` — carry out a plan, as root."""
    from ovid2.installer import units

    try:
        doc = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        ui.status("error", f"Cannot read the plan: {exc}")
        return 2
    try:
        if units.plan_sha256(doc) != args.sha256:
            raise units.PlanError("The plan does not match --sha256: it was changed. Not applied.")
        plan = units.validate_plan(doc)
        for line in units.apply_plan(plan, dry_run=args.dry_run):
            ui.status("ok", line)
    except units.PlanError as exc:
        ui.status("error", str(exc))
        return 1
    return 0


def _state_path() -> Path:
    """Return where unfinished answers are kept for ``--resume``."""
    from ovid2.config import paths

    return Path(paths.state_dir()) / "install" / "answers.json"


def _save_state(answers: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(answers, handle, indent=2)


def _load_state() -> dict[str, Any]:
    try:
        loaded = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _preset(args: argparse.Namespace) -> dict[str, Any]:
    preset: dict[str, Any] = _load_state() if args.resume else {}
    if args.from_trial and not args.deployment:
        preset.setdefault("deployment", "user")
    if args.deployment:
        preset["deployment"] = args.deployment
    if args.name:
        preset["name"] = args.name
    if args.skip_test:
        preset["run_selftest"] = False
    kinds = {question.id: question.kind for question in QUESTIONS}
    for item in args.set or []:
        key, _, value = item.partition("=")
        if key not in kinds:
            raise SystemExit(f"ovid2 install: --set {key}: no such question ({', '.join(kinds)})")
        preset[key] = (
            value.lower() in {"1", "true", "yes", "y"} if kinds[key] == "confirm" else value
        )
    return preset


def _install_entry(args: argparse.Namespace, ui: PlainUI) -> int:
    if args.verify:
        done = subprocess.run(
            [sys.executable, "-m", "ovid2.cli", "doctor", "--full", "--self-test"], check=False
        )
        return done.returncode
    if not args.print_sudo_plan:
        ui.banner()
    preset = _preset(args)
    if args.resume:
        ui.note(f"Resuming: {len(preset)} answer(s) kept." if preset else "Nothing to resume.")
    engine = FlowEngine(answers=preset)
    try:
        answers = ui.run_flow(engine)
    finally:
        if engine.answers and not args.dry_run:
            _save_state(dict(engine.answers))
    spec = deployments.get(str(answers["deployment"]))
    if "handoff_dev" in spec.flags:
        from ovid2.installer.dev_install import install_dev

        code = install_dev(ui, answers, args, dry_run=args.dry_run)
        if code == 0 and not args.dry_run:
            _state_path().unlink(missing_ok=True)
        return code
    if "privileged" in spec.flags:
        return install_system(ui, answers, args, dry_run=args.dry_run)
    if "samples" not in spec.flags:
        return install_user(ui, answers, args, dry_run=args.dry_run)
    _state_path().unlink(missing_ok=True)
    root = Path(args.root).expanduser() if args.root else None
    return install_trial(
        ui,
        str(answers["name"]),
        root=root,
        run_test=bool(answers.get("run_selftest", True)),
        dry_run=args.dry_run,
    )


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``install`` subcommand."""
    parser = subparsers.add_parser(
        "install",
        help="Assisted installer and launcher (quick test, and more).",
        description=(
            "Set Ovid2 up with a short series of questions, then verify it. "
            "`ovid2 install trial …` manages quick-test installations."
        ),
    )
    parser.add_argument(
        "--deployment",
        choices=deployments.ids(),
        default=None,
        help="Deployment type (asked otherwise).",
    )
    parser.add_argument("--name", default=None, help="Name of the installation.")
    parser.add_argument("--root", default=None, help="Folder to install into.")
    parser.add_argument(
        "--from-trial",
        default=None,
        metavar="NAME",
        help=(
            "Start from quick test NAME (or its folder): bring its storage accounts, "
            "addresses and their secrets over."
        ),
    )
    parser.add_argument(
        "--set",
        action="append",
        metavar="QUESTION=ANSWER",
        help="Answer a question in advance (repeatable), e.g. --set execution=inprocess.",
    )
    parser.add_argument(
        "--resume", action="store_true", help="Keep the answers of an unfinished run."
    )
    parser.add_argument("--yes", action="store_true", help="Take every default; ask nothing.")
    parser.add_argument("--skip-test", action="store_true", help="Do not run the true test.")
    parser.add_argument("--dry-run", action="store_true", help="Show the plan; change nothing.")
    parser.add_argument(
        "--verify", action="store_true", help="Only run the system report with the true test."
    )
    parser.add_argument(
        "--plain", action="store_true", help="Line mode instead of the full-screen interface."
    )
    parser.add_argument("--no-color", action="store_true", help="No colour.")
    parser.add_argument("--no-motion", action="store_true", help="No animation.")
    parser.add_argument(
        "--print-sudo-plan",
        action="store_true",
        help="System service: print the privileged steps as a shell script and stop.",
    )
    sub = parser.add_subparsers(dest="install_action", metavar="<action>")
    privileged = sub.add_parser(
        "apply-system",
        help="Carry out a system-installation plan (run with sudo).",
        description=(
            "Carry out the plan `ovid2 install` wrote for a system service. Only the "
            "operations Ovid2 defines are accepted, only under its own paths, and only "
            "when the plan still matches --sha256."
        ),
    )
    privileged.add_argument("--plan", required=True, help="The plan file.")
    privileged.add_argument("--sha256", required=True, help="Digest the installer printed.")
    privileged.add_argument(
        "--dry-run", action="store_true", help="List the steps; change nothing."
    )
    manage = sub.add_parser("trial", help="Manage quick-test installations.")
    manage.add_argument("trial_action", choices=_TRIAL_ACTIONS, metavar="<action>",
                        help=" | ".join(_TRIAL_ACTIONS))  # fmt: skip
    manage.add_argument("name", nargs="?", default=None, help="Installation name (default: trial).")
    manage.add_argument(
        "command",
        nargs="*",
        help="For `run`: the ovid2 command, after `--` (e.g. -- profile list).",
    )
    manage.add_argument("--purge", action="store_true", help="With `down`: delete the folder.")
    parser.set_defaults(_command="install", _entry=_entry)


def _full_screen(args: argparse.Namespace) -> bool:
    """Tell whether this run should use the full-screen interface."""
    if args.plain or args.yes or args.no_color or args.verify or args.dry_run:
        return False
    if args.print_sudo_plan or getattr(args, "install_action", None) is not None:
        return False
    from ovid2.installer import tui

    return tui.available()


def _entry(args: argparse.Namespace) -> int:
    if _full_screen(args):
        from ovid2.installer.tui.app import run_installer

        return run_installer(
            lambda screen: _install_entry(args, screen),
            motion=theme.motion_enabled(no_motion=args.no_motion),
        )
    ui = PlainUI(depth=theme.detect_depth(no_color=args.no_color), assume_yes=args.yes)
    try:
        if getattr(args, "install_action", None) == "trial":
            return _trial_entry(args, ui)
        if getattr(args, "install_action", None) == "apply-system":
            return _apply_system_entry(args, ui)
        return _install_entry(args, ui)
    except Cancelled:
        ui.write()
        ui.note("Stopped. Nothing further was changed.")
        return 130


if __name__ == "__main__":
    raise SystemExit("Run `ovid2 install`.")
