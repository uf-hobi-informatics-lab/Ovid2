"""``ovid2 profile`` — save, inspect, compare and apply settings profiles.

A profile is one YAML document for the whole installation (see
:mod:`ovid2.profiles`). Reading commands (``list``, ``show``, ``capture``,
``validate``, ``diff``, ``schema``) need nothing beyond the base install;
``apply`` writes through the stores' own services and needs the ``[web]``
extra.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from ovid2.profiles import apply as _apply
from ovid2.profiles import capture as _capture
from ovid2.profiles import checks, store, yamlio
from ovid2.profiles.model import Change, Issue, ProfileError
from ovid2.profiles.schema import SCHEMA_FILE, render_schema, validate_doc

_MARK = {"add": "+", "change": "~", "remove": "-"}


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``profile`` subcommand."""
    parser = subparsers.add_parser(
        "profile",
        help="Save, compare and apply whole-installation settings profiles.",
        description=__doc__,
    )
    actions = parser.add_subparsers(dest="profile_action", metavar="<action>")

    actions.add_parser("list", help="List stored profiles.")

    show = actions.add_parser("show", help="Print a stored profile.")
    show.add_argument("name")
    show.add_argument("--format", choices=("yaml", "json"), default="yaml")

    cap = actions.add_parser("capture", help="Save the live installation as a profile.")
    cap.add_argument("name")
    cap.add_argument("--description", default="")
    cap.add_argument("--no-runtime", action="store_true", help="Leave out environment settings.")
    cap.add_argument("--force", action="store_true", help="Replace an existing profile.")

    val = actions.add_parser("validate", help="Check a stored profile or a YAML file.")
    val.add_argument("target", help="A profile name or a path to a YAML file.")

    dif = actions.add_parser("diff", help="Show what applying a profile would change.")
    dif.add_argument("target", help="A profile name or a path to a YAML file.")
    dif.add_argument("--json", action="store_true", help="Machine-readable output.")

    app = actions.add_parser("apply", help="Apply a profile to this installation.")
    app.add_argument("target", help="A profile name or a path to a YAML file.")
    app.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")
    app.add_argument(
        "--allow-auth-off",
        action="store_true",
        help="Allow a profile that switches sign-in off (still asks; refused with --yes).",
    )

    edit = actions.add_parser(
        "edit",
        help="Edit a stored profile as a form or as YAML.",
        description=(
            "Edit a stored profile full screen: a form drawn from the schema (lists "
            "where a value must come from a list) or the YAML text, with findings as "
            "you type. Ctrl+S saves, F1 opens the manual, Ctrl+Q leaves. Editing "
            "changes nothing on the installation: run `ovid2 profile apply` for that. "
            "Without a full-screen terminal, --editor opens $VISUAL / $EDITOR instead."
        ),
    )
    edit.add_argument("name")
    edit.add_argument(
        "--editor", action="store_true", help="Use $VISUAL / $EDITOR on the YAML text."
    )

    dele = actions.add_parser("delete", help="Delete a stored profile.")
    dele.add_argument("name")
    dele.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")

    sch = actions.add_parser("schema", help="Print the profile JSON schema.")
    sch.add_argument("--write", action="store_true", help="Regenerate the checked-in schema file.")
    sch.add_argument("--check", action="store_true", help="Exit 1 when the file is stale.")

    parser.set_defaults(_entry=_entry, _parser=parser)


def _actor() -> str:
    return f"cli:{os.environ.get('USER') or os.environ.get('LOGNAME') or 'unknown'}"


def _resource_check() -> Any:
    """Return the per-resource validator when the web extra is installed, else ``None``."""
    try:
        from ovid2.web.services import profiles_svc
    except ImportError:
        return None
    return profiles_svc.SvcWriters().check_resource


def _load_target(target: str) -> tuple[str, str, dict[str, Any] | None, list[Issue]]:
    """Return ``(name, text, doc, parse issues)`` for a profile name or a file path."""
    path = Path(target)
    if path.suffix in (".yaml", ".yml") or path.is_file():
        if not path.is_file():
            raise ProfileError(f"No such file: {target}")
        text = path.read_text(encoding="utf-8")
        doc, issues = yamlio.parse(text)
        name = str((doc or {}).get("name") or path.stem)
        return name, text, doc, issues
    stored = store.read_profile(target)
    doc, issues = yamlio.parse(stored.text)
    return target, stored.text, doc, issues


def _print_issues(issues: list[Issue]) -> None:
    for issue in issues:
        print(f"  [{issue.severity:7}] {issue.path}: {issue.message}")


def _short(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= 70 else text[:67] + "..."


def _print_changes(changes: list[Change]) -> None:
    for change in changes:
        if change.op == "add":
            detail = _short(change.after)
        elif change.op == "remove":
            detail = f"{_short(change.before)} -> (default)"
        else:
            detail = f"{_short(change.before)} -> {_short(change.after)}"
        restart = f"   [restart {', '.join(change.restart)}]" if change.restart else ""
        print(f"  {_MARK[change.op]} {change.path}: {detail}{restart}")


def _cmd_list(_args: argparse.Namespace) -> int:
    names = store.list_profiles()
    active = store.get_active()
    if not names:
        print(f"No profiles yet in {store.profiles_dir()}. Save one: ovid2 profile capture <name>")
        return 0
    drift = _apply.drifted() if active else None
    for name in names:
        flag = ""
        if active and active.name == name:
            flag = "  (active, modified since applied)" if drift else "  (active)"
        print(f"{name}{flag}")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    stored = store.read_profile(args.name)
    if args.format == "json":
        print(json.dumps(stored.doc, indent=2, sort_keys=True, default=str))
    else:
        sys.stdout.write(stored.text)
    return 0


def _cmd_capture(args: argparse.Namespace) -> int:
    store.validate_name(args.name)
    if args.name in store.list_profiles() and not args.force:
        print(f"Profile '{args.name}' exists. Pass --force to replace it.", file=sys.stderr)
        return 2
    doc = _capture.capture(include_runtime=not args.no_runtime)
    doc["name"] = args.name
    if args.description:
        doc["description"] = args.description
    path = store.write_profile(args.name, yamlio.dump(doc))
    print(f"Saved the live installation as profile '{args.name}' ({path}).")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    name, _text, doc, issues = _load_target(args.target)
    if doc is not None and not issues:
        issues = validate_doc(doc)
    if doc is not None and not issues:
        issues = _apply.preview(
            doc, known_secret_names=checks.visible_secret_names(), resource_check=_resource_check()
        ).issues
    if not issues:
        print(f"Profile '{name}' is valid.")
        return 0
    print(f"Profile '{name}': {len(issues)} finding(s).")
    _print_issues(issues)
    return 1 if checks.blocking(issues) else 0


def _cmd_diff(args: argparse.Namespace) -> int:
    name, _text, doc, issues = _load_target(args.target)
    if issues or doc is None:
        _print_issues(issues)
        return 1
    pre = _apply.preview(
        doc, known_secret_names=checks.visible_secret_names(), resource_check=_resource_check()
    )
    if args.json:
        payload = {
            "profile": name,
            "preview_sha": pre.sha,
            "requires_auth_confirm": pre.requires_auth_confirm,
            "changes": [c.as_dict() for c in pre.changes],
            "issues": [i.as_dict() for i in pre.issues],
        }
        print(json.dumps(payload, indent=2, sort_keys=True, default=str))
        return 1 if pre.blocking else 0
    if pre.issues:
        print(f"Profile '{name}': {len(pre.issues)} finding(s).")
        _print_issues(pre.issues)
    if not pre.changes:
        print(f"Profile '{name}' matches this installation. Nothing to change.")
    else:
        print(f"Applying '{name}' would make {len(pre.changes)} change(s):")
        _print_changes(pre.changes)
    if pre.requires_auth_confirm:
        print("  ! This profile switches sign-in OFF.")
    return 1 if pre.blocking else 0


def _confirm(prompt: str, expect: str = "y") -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(prompt).strip()
    except EOFError:
        return False
    return answer.lower() == expect.lower()


def _cmd_apply(args: argparse.Namespace) -> int:
    name, text, doc, issues = _load_target(args.target)
    if issues or doc is None:
        _print_issues(issues)
        return 1
    try:
        from ovid2.web.services import profiles_svc
    except ImportError as exc:
        print(
            f"Applying a profile needs the web extra (pip install 'ovid2[web]'): {exc}",
            file=sys.stderr,
        )
        return 2
    secrets = checks.visible_secret_names()
    writers = profiles_svc.SvcWriters()
    pre = _apply.preview(doc, known_secret_names=secrets, resource_check=writers.check_resource)
    if pre.issues:
        print(f"Profile '{name}': {len(pre.issues)} finding(s).")
        _print_issues(pre.issues)
    if pre.blocking:
        print("Nothing was changed.")
        return 1
    if not pre.changes:
        print(f"Profile '{name}' already matches this installation.")
    else:
        print(f"Applying '{name}' will make {len(pre.changes)} change(s):")
        _print_changes(pre.changes)

    confirm_auth = False
    if pre.requires_auth_confirm:
        print("\n  ! This profile switches sign-in OFF. Anyone who can reach the panel becomes")
        print("    an administrator.")
        if not args.allow_auth_off:
            print("Refused. Pass --allow-auth-off to be asked to confirm.", file=sys.stderr)
            return 1
        if not _confirm("Type 'turn sign-in off' to confirm: ", "turn sign-in off"):
            print("Not confirmed. Nothing was changed.", file=sys.stderr)
            return 1
        confirm_auth = True
    elif pre.changes and not args.yes and not _confirm("Apply these changes? [y/N] "):
        print("Not confirmed. Nothing was changed.")
        return 1

    if name not in store.list_profiles() or store.read_profile(name).text != text:
        store.write_profile(name, text)
    result = _apply.apply(
        name,
        doc,
        writers=writers,
        known_secret_names=secrets,
        actor=_actor(),
        confirm_auth_off=confirm_auth,
        expected_preview_sha=pre.sha,
    )
    if not result.applied:
        if result.error:
            print(f"Apply failed: {result.error}", file=sys.stderr)
            state = "restored" if result.rolled_back else "NOT restored"
            print(
                f"The previous state was {state} (snapshot '{result.snapshot}').", file=sys.stderr
            )
        else:
            _print_issues(checks.blocking(result.issues))
            print("Nothing was changed.")
        return 1
    for item in result.written:
        print(f"  wrote {item}")
    print(f"Profile '{name}' is now active.")
    if result.snapshot:
        print(f"Previous state saved as '{result.snapshot}'.")
    if result.restart:
        print(f"Restart to take effect: {', '.join(result.restart)}.")
    return 0


def _check_text(text: str) -> tuple[dict[str, Any] | None, list[Issue]]:
    """Check YAML text as a profile: syntax, schema, then the semantic rules."""
    doc, issues = yamlio.parse(text)
    if doc is not None and not issues:
        issues = validate_doc(doc)
    if doc is not None and not issues:
        issues = _apply.preview(
            doc, known_secret_names=checks.visible_secret_names(), resource_check=_resource_check()
        ).issues
    return doc, issues


def _edit_in_editor(name: str, text: str) -> int:
    """Edit the YAML in ``$VISUAL`` / ``$EDITOR`` until it can be read, then store it."""
    import shlex
    import subprocess
    import tempfile

    command = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if not command or not sys.stdin.isatty():
        print(
            "ovid2 profile edit: this needs a terminal of at least 80 x 24, or $EDITOR. "
            f"The file is {store.read_profile(name).path}; check it with "
            f"`ovid2 profile validate {name}`.",
            file=sys.stderr,
        )
        return 2
    with tempfile.TemporaryDirectory(prefix="ovid2-profile-") as folder:
        path = Path(folder) / f"{name}.yaml"
        path.write_text(text, encoding="utf-8")
        while True:
            subprocess.run([*shlex.split(command), str(path)], check=False)
            edited = path.read_text(encoding="utf-8")
            if edited == text:
                print("No changes.")
                return 0
            doc, issues = _check_text(edited)
            _print_issues(issues)
            if doc is not None:
                break
            if not _confirm("The YAML cannot be read. Edit again? [y/N] "):
                print("Not saved.")
                return 1
    store.write_profile(name, edited)
    print(f"Saved profile '{name}'" + (f" with {len(issues)} finding(s)." if issues else "."))
    return 0


def _cmd_edit(args: argparse.Namespace) -> int:
    stored = store.read_profile(args.name)
    from ovid2.installer import tui

    if args.editor or not tui.available():
        return _edit_in_editor(args.name, stored.text)
    from ovid2.installer.tui.profile_editor import ProfileEditorApp
    from ovid2.profiles.choices import collect_lists
    from ovid2.profiles.schema import load_schema

    def save(text: str) -> None:
        store.write_profile(args.name, text)

    app = ProfileEditorApp(
        args.name,
        stored.text,
        load_schema(),
        collect_lists(),
        check=_check_text,
        save=save,
    )
    saved = app.run()
    print(f"Saved profile '{args.name}'." if saved else "Nothing saved.")
    if saved:
        print(f"Apply it with: ovid2 profile apply {args.name}")
    return 0


def _cmd_delete(args: argparse.Namespace) -> int:
    store.read_profile(args.name)
    if not args.yes and not _confirm(f"Delete profile '{args.name}'? [y/N] "):
        print("Not confirmed. Nothing was deleted.")
        return 1
    store.delete_profile(args.name)
    print(f"Deleted profile '{args.name}'.")
    return 0


def _cmd_schema(args: argparse.Namespace) -> int:
    text = render_schema()
    if not (args.write or args.check):
        sys.stdout.write(text)
        return 0
    path = Path(__file__).resolve().parents[1] / "resources" / "schemas" / SCHEMA_FILE
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    if args.check:
        if current != text:
            print(f"{path} is stale. Run: ovid2 profile schema --write", file=sys.stderr)
            return 1
        print("Schema is up to date.")
        return 0
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o644)
    print(f"Wrote {path}.")
    return 0


_COMMANDS = {
    "list": _cmd_list,
    "show": _cmd_show,
    "capture": _cmd_capture,
    "validate": _cmd_validate,
    "diff": _cmd_diff,
    "apply": _cmd_apply,
    "edit": _cmd_edit,
    "delete": _cmd_delete,
    "schema": _cmd_schema,
}


def _entry(args: argparse.Namespace) -> int:
    action = getattr(args, "profile_action", None)
    if action is None:
        args._parser.print_help(sys.stderr)
        return 2
    try:
        return _COMMANDS[action](args)
    except ProfileError as exc:
        print(f"ovid2 profile: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    _p = argparse.ArgumentParser(prog="ovid2")
    register(_p.add_subparsers(dest="_command"))
    _a = _p.parse_args()
    raise SystemExit(_a._entry(_a) if hasattr(_a, "_entry") else 2)
