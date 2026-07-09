"""CLI entry point for trade-core.

Provides ``--version`` and ``status`` (stub) subcommands.
Full subcommands (intent, runtime, context, etc.) will be added in later WPs.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__


def _cmd_version() -> int:
    print(__version__)
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    # Stub: WP5/WP7 will wire this to the ledger
    status = {
        "version": __version__,
        "system": "not_initialized",
        "loops_completed": 0,
        "pending_intents": 0,
        "open_positions": 0,
        "paused": False,
        "consecutive_no_change": 0,
    }
    print(json.dumps(status, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trade-core", description="trade-core CLI")
    parser.add_argument(
        "--version", action="store_true", help="Print version and exit"
    )
    sub = parser.add_subparsers(dest="command")

    sub_status = sub.add_parser("status", help="Show current system status")
    sub_status.set_defaults(func=_cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()

    if argv is not None:
        args, _ = parser.parse_known_args(argv)
    else:
        args, _ = parser.parse_known_args()

    if args.version:
        return _cmd_version()

    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return 1

    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
