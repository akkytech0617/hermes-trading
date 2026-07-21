"""trade-core の CLI エントリポイント。

``--version``、``status``（スタブ）、``ledger init``、``runtime run`` を提供する。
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
    # スタブ: WP5/WP7 で ledger への接続を実装する
    status = {
        "version": __version__,
        "system": "not_initialized",
        "loops_completed": 0,
        "pending_intents": 0,
        "open_positions": 0,
        "consecutive_no_change": 0,
    }
    print(json.dumps(status, indent=2))
    return 0


def _cmd_ledger_init(args: argparse.Namespace) -> int:
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection

    cfg = load_config()
    db_path = cfg["ledger"]["db_path"]
    conn = get_connection(db_path)
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn.close()
    print(f"Ledger initialized at {db_path} (schema version {version})")
    return 0


def _cmd_runtime_run(args: argparse.Namespace) -> int:
    from trade_core.broker import make_opend_broker
    from trade_core.config import load_blocklist, load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.runtime import RuntimeSettings, TradingRuntime
    from trade_core.util.log_config import setup_logging

    setup_logging()
    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        runtime = TradingRuntime(
            repo=LedgerRepository(conn),
            broker=make_opend_broker(cfg),
            settings=RuntimeSettings.from_config(cfg, load_blocklist()),
        )
        runtime.run_forever()
    finally:
        conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trade-core", description="trade-core CLI")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    sub = parser.add_subparsers(dest="command")

    sub_status = sub.add_parser("status", help="Show current system status")
    sub_status.set_defaults(func=_cmd_status)

    sub_ledger = sub.add_parser("ledger", help="Ledger database operations")
    sub_ledger_sub = sub_ledger.add_subparsers(dest="ledger_command")
    sub_ledger_init = sub_ledger_sub.add_parser(
        "init", help="Create/migrate the ledger database"
    )
    sub_ledger_init.set_defaults(func=_cmd_ledger_init)

    sub_runtime = sub.add_parser("runtime", help="Resident runtime operations")
    sub_runtime_sub = sub_runtime.add_subparsers(dest="runtime_command")
    sub_runtime_run = sub_runtime_sub.add_parser(
        "run",
        help="Run the resident AI-free execution loop",
    )
    sub_runtime_run.set_defaults(func=_cmd_runtime_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        return _cmd_version()

    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return 1

    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return 1

    return func(args)


if __name__ == "__main__":
    raise SystemExit(main())
