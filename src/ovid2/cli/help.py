"""``ovid2 help [topic]`` — look something up in the Ovid2 Manual.

The short way into the terminal manual reader: the same command as
``ovid2 manual read`` (:func:`ovid2.cli.manual.run_reader`).
"""

from __future__ import annotations

import argparse

from ovid2.cli.manual import READER_DESCRIPTION, add_reader_arguments, run_reader


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``help`` subcommand."""
    parser = subparsers.add_parser(
        "help",
        help="Look something up in the Ovid2 Manual, in the terminal.",
        description=READER_DESCRIPTION,
    )
    add_reader_arguments(parser)
    parser.set_defaults(_command="help", _entry=run_reader)


if __name__ == "__main__":
    _parser = argparse.ArgumentParser(prog="ovid2")
    register(_parser.add_subparsers(dest="command"))
    _ns = _parser.parse_args()
    raise SystemExit(_ns._entry(_ns))
