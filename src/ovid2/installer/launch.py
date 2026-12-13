"""``ovid2 launch`` — start, stop and look at an installed Ovid2.

The installer starts what it sets up; this is how to do it again later::

    ovid2 launch                 # start the installation of this account
    ovid2 launch status
    ovid2 launch down
    ovid2 launch --root ~/ovid2-main          # one that lives in its own folder
    ovid2 launch --profile staging            # apply a stored profile, then start
    ovid2 launch --trial demo                 # a quick test
    ovid2 launch --root ~/ovid2-main run -- doctor --full   # any command, inside it
    ovid2 launch --systemd       # as `systemctl --user` units: restarted when they fail

What is started — the bind, the execution mode, the paths — is what the applied
settings profile says. ``ovid2 web`` itself refuses a network bind without
sign-in, so the launcher cannot open an unprotected panel.
"""

from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

from ovid2.cli import dev
from ovid2.installer import instance, theme, trial, units
from ovid2.installer.plain import PlainUI

_ACTIONS = ("up", "down", "restart", "status", "run")


def _place(args: argparse.Namespace) -> instance.Place:
    root = Path(args.root).expanduser() if args.root else None
    probe = instance.Place("main", root)
    name = str(dev.read_meta(probe.control_dir).get("name") or "") or _active_name(probe) or "main"
    return instance.Place(name, root)


def _active_name(place: instance.Place) -> str:
    """Return the name of the profile last applied to ``place`` (empty when none)."""
    import json

    try:
        active = json.loads((place.config_dir / "profiles" / ".active.json").read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return str(active.get("name") or "") if isinstance(active, dict) else ""


def probe(url: str, *, timeout: float = 5.0) -> tuple[bool, str]:
    """Ask the panel whether it answers. Returns ``(ok, what it said)``."""
    if not url:
        return False, "no address configured"
    try:
        with urllib.request.urlopen(f"{url}/login", timeout=timeout) as reply:  # noqa: S310
            return True, f"answers ({reply.status})"
    except urllib.error.HTTPError as exc:
        return exc.code < 500, f"answers ({exc.code})"
    except (OSError, ValueError) as exc:
        return False, f"does not answer ({exc.__class__.__name__})"


def show_status(ui: PlainUI, status: instance.InstanceStatus) -> int:
    """Print the status panel. Returns 0 when the panel runs and answers."""
    place = status.place
    ui.write(ui.paint(f"Ovid2 — {place.name}", "installer", bold=True))
    ui.write(f"  Lives in  {place.label}")
    if not status.exists:
        ui.status("warning", "nothing is installed here yet — run `ovid2 install`")
        return 1
    ui.write(f"  Address   {status.url or '—'}   (bind {status.bind or '—'})")
    managed = units.user_units_active(place.name)
    for process in ("web", "worker"):
        pid = status.pids.get(process)
        if process in managed:
            active = managed[process] == "active"
            unit = units.user_unit_name(process, place.name)
            ui.status("ok" if active else "warning", f"{process:<7} {managed[process]} ({unit})")
        else:
            state, text = ("ok", f"running (pid {pid})") if pid else ("warning", "stopped")
            ui.status(state, f"{process:<7} {text}")
    if not status.running and managed.get("web") != "active":
        return 1
    ok, said = probe(status.url)
    ui.status("ok" if ok else "error", f"panel   {said}")
    if managed:
        ui.note(f"Logs: journalctl --user -u {units.user_unit_name('web', place.name)}")
    else:
        logs = place.control_dir / "logs"
        ui.note(f"Logs: {logs}/web.log, {logs}/worker.log")
    return 0 if ok else 1


def _trial(args: argparse.Namespace, ui: PlainUI) -> int:
    name = args.trial
    if args.action in {"down", "restart"}:
        trial.stop(name)
        ui.status("ok", f"quick test '{name}' stopped")
        if args.action == "down":
            return 0
    current = trial.status(name)
    if args.action in {"up", "restart"} and not current.running:
        lease, env = trial.reserve(name)
        current = trial.start(name, lease, env)
    ui.write(ui.paint(f"Quick test — {name}", "installer", bold=True))
    ui.write(f"  Address   {current.url or '—'}")
    ui.status("ok" if current.running else "warning", "running" if current.running else "stopped")
    return 0 if current.running or args.action == "down" else 1


def _apply_profile(ui: PlainUI, place: instance.Place, name: str) -> bool:
    done = trial.run_cli(place.base_env(), place.cwd, "profile", "diff", name)
    for line in done.stdout.splitlines():
        ui.write(f"  {line}")
    if done.returncode not in (0, 1):
        ui.status("error", (done.stderr or done.stdout).strip()[-400:])
        return False
    if not ui.confirm(f"Apply profile '{name}' and start with it?", default=True):
        return False
    done = trial.run_cli(place.base_env(), place.cwd, "profile", "apply", name, "--yes")
    if done.returncode != 0:
        ui.status("error", f"The profile was refused:\n{done.stdout}{done.stderr}".strip())
        return False
    ui.status("ok", f"profile '{name}' applied")
    return True


def _start_units(ui: PlainUI, place: instance.Place, services: tuple[str, ...]) -> int:
    """Start ``place`` as per-user systemd units and wait for the panel."""
    import time

    current = instance.status(place)
    if not current.bind:
        raise instance.InstanceError(
            f"No settings profile has been applied to {place.label} yet. Run `ovid2 install`."
        )
    instance.stop(place)  # plain processes would hold the port
    try:
        names = units.install_user_units(place, services)
    except units.PlanError as exc:
        raise instance.InstanceError(str(exc)) from exc
    ui.status("ok", f"started {', '.join(names)}")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not probe(current.url, timeout=2)[0]:
        time.sleep(1)
    code = show_status(ui, instance.status(place))
    ui.note("To keep them running after you log out: loginctl enable-linger")
    return code


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``launch`` subcommand."""
    parser = subparsers.add_parser(
        "launch",
        help="Start, stop or look at an installed Ovid2 (web panel and worker).",
        description=(
            "Start the web panel and the worker of an installation in the background, "
            "stop them, or show whether they run and answer. What is started is what the "
            "applied settings profile says; --profile applies a stored profile first. "
            "For a server that must survive reboots, use the system service instead."
        ),
    )
    parser.add_argument("action", nargs="?", choices=_ACTIONS, default="up", help="Default: up.")
    parser.add_argument(
        "command",
        nargs="*",
        help="For `run`: the ovid2 command, after `--` (e.g. -- doctor --full).",
    )
    parser.add_argument("--root", default=None, help="An installation in a folder of its own.")
    parser.add_argument("--trial", default=None, metavar="NAME", help="A quick test instead.")
    parser.add_argument(
        "--profile", default=None, metavar="NAME", help="Apply this stored profile first."
    )
    parser.add_argument(
        "--only", choices=("web", "worker"), default=None, help="Start just one of the two."
    )
    parser.add_argument(
        "--systemd",
        action="store_true",
        help="Run as `systemctl --user` units (restarted on failure) instead of plain processes.",
    )
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")
    parser.add_argument("--no-color", action="store_true", help="No colour.")
    parser.set_defaults(_command="launch", _entry=_entry)


def _entry(args: argparse.Namespace) -> int:
    ui = PlainUI(depth=theme.detect_depth(no_color=args.no_color), assume_yes=args.yes)
    try:
        if args.trial:
            return _trial(args, ui)
        place = _place(args)
        if args.action == "status":
            return show_status(ui, instance.status(place))
        if args.action == "run":
            import subprocess

            if not args.command:
                ui.status("error", "Give the command after `--`, e.g. ovid2 launch run -- doctor")
                return 2
            done = subprocess.run(
                [sys.executable, "-m", "ovid2.cli", *args.command],
                cwd=place.cwd,
                env=place.env(),
                check=False,
            )
            return done.returncode
        managed = bool(units.user_units_active(place.name))
        if args.action in {"down", "restart"} or args.profile:
            instance.stop(place)
            if args.action == "down":
                removed = units.remove_user_units(place.name)
                if removed:
                    ui.status("ok", f"removed {', '.join(removed)}")
                ui.status("ok", f"'{place.name}' stopped")
                return 0
        if args.profile and not _apply_profile(ui, place, args.profile):
            return 1
        services = (args.only,) if args.only else ("web", "worker")
        if args.systemd or managed:
            return _start_units(ui, place, services)
        return show_status(ui, instance.start(place, services=services))
    except (instance.InstanceError, trial.TrialError) as exc:
        ui.status("error", str(exc))
        return 1


if __name__ == "__main__":
    print("Run `ovid2 launch`.", file=sys.stderr)
    raise SystemExit(2)
