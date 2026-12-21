"""``ovid2 demo``: set up and reset the rehearsed demos.

``ovid2 demo voice reset`` puts the voice + generative-UI demo back to its
starting state (package, broken fixer chain, synthetic data, addresses,
workflow, empty output); run it before every rehearsal. It is idempotent.
See ``docs/demo-voice.md`` and :mod:`ovid2.demo.voice_reset`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

__all__ = ["register"]


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``ovid2 demo …``."""
    parser = subparsers.add_parser(
        "demo",
        help="Set up and reset the rehearsed demos (voice).",
        description=__doc__,
    )
    demos = parser.add_subparsers(dest="demo_name", metavar="<demo>")
    voice = demos.add_parser("voice", help="The voice + generative-UI demo.")
    actions = voice.add_subparsers(dest="demo_action", metavar="<action>")
    reset = actions.add_parser("reset", help="Put the voice demo back to its starting state.")
    reset.add_argument("--root", type=Path, help="Demo storage root (default: state dir).")
    reset.add_argument("--engine", default=None, help="Engine config the runs use.")
    reset.add_argument("--json", action="store_true", help="Print the result as JSON.")
    reset.set_defaults(_command="demo", _entry=_cmd_voice_reset)
    parser.set_defaults(_command="demo", _entry=lambda _a: _usage(parser))
    voice.set_defaults(_command="demo", _entry=lambda _a: _usage(voice))


def _usage(parser: argparse.ArgumentParser) -> int:
    parser.print_help(sys.stderr)
    return 2


def _cmd_voice_reset(args: argparse.Namespace) -> int:
    from ovid2.demo import voice_reset

    kwargs: dict[str, object] = {"root": args.root}
    if args.engine:
        kwargs["engine"] = args.engine
    try:
        result = voice_reset.reset(**kwargs)  # type: ignore[arg-type]
    except voice_reset.ResetError as exc:
        print(f"voice-demo reset failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result.as_dict(), indent=2))
        return 0
    print(f"Voice demo reset in workspace '{result.workspace}'.")
    for line in result.changed or ["nothing to change (already reset)"]:
        print(f"  - {line}")
    print(f"Run workflow '{result.workflow}'; output folder {result.output_dir} is empty.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("Run through the ovid2 CLI: ovid2 demo voice reset")
