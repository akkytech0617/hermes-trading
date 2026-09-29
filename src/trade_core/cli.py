"""trade-core の CLI エントリポイント。

``--version``、``status``、``ledger init``、``runtime run``、
``context research``、``context policy``、``observation write``、
``intents write`` を提供する。
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__

# ポリシー / ユニバース管理で許可する status 値（DB スキーマ準拠）
_POLICY_STATUSES = {"proposed", "active", "paused", "rejected", "superseded"}
_UNIVERSE_STATUSES = {"active", "blocked"}


def _cmd_version() -> int:
    print(__version__)
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    """trade-core の状態サマリを ledger から組み立てて返す。

    WP5 で Runtime が書き込む last_heartbeat / account_snapshot と、
    loop_runs / pending_intents / open_positions / trades を統合して返す。
    """
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.util.timebase import current_trade_date, now_jst

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        today = current_trade_date(now_jst())
        run = repo.get_loop_run(today) if today else None
        open_pos = repo.get_open_positions()
        pending = repo.list_pending_intents()
        recent_trades = repo.get_recent_trades(n=5)
        no_change = repo.get_consecutive_no_change()
        heartbeat = repo.get_runtime_state("last_heartbeat")
        account = repo.get_runtime_state("account_snapshot")
        drifted = repo.get_runtime_state("reconcile_drift_symbols")
        snapshot = json.loads(account) if account else None
        heartbeat_obj = json.loads(heartbeat) if heartbeat else None
        drift_list: list[str] = []
        if drifted:
            try:
                drift_obj = json.loads(drifted)
                if isinstance(drift_obj, list):
                    drift_list = [str(s) for s in drift_obj]
                elif isinstance(drift_obj, dict):
                    drift_list = [str(s) for s in drift_obj.get("symbols", [])]
            except (ValueError, json.JSONDecodeError):
                drift_list = []

        status = {
            "version": __version__,
            "trade_date": today,
            "loops_completed": int(run["completed"]) if run else 0,
            "loop_run": _row_to_dict(run) if run else None,
            "pending_intents": len(pending),
            "open_positions": len(open_pos),
            "consecutive_no_change": no_change,
            "recent_trades": [_row_to_dict(t) for t in recent_trades],
            "last_heartbeat": heartbeat_obj,
            "account_snapshot": snapshot,
            "reconcile_drift_symbols": drift_list,
        }
        print(json.dumps(status, indent=2, default=str))
        return 0
    finally:
        conn.close()


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    return dict(row)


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


def _cmd_reconcile_check(args: argparse.Namespace) -> int:
    """Broker positions と Ledger positions を比較し、差異を JSON で出力する。

    Runtime を起動せずに pre-flight check ができる。
    差異がない場合は exit 0、差異がある場合は exit 0 で drift 情報を返す
    （Runtime が起動すると reconcile gate が BUY をブロックする）。
    """
    from trade_core.broker import make_opend_broker
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.runtime.reconcile import reconcile_positions

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        broker = make_opend_broker(cfg)
        try:
            broker_positions = broker.positions()
        except Exception as e:
            print(
                json.dumps({"error": f"broker.positions() failed: {e}"}),
                file=sys.stderr,
            )
            return 1

        drift_symbols = reconcile_positions(repo, broker_positions)
        ledger_positions = [
            {
                "symbol": str(row["symbol"]),
                "qty": int(row["qty"]),
                "avg_cost": float(row["avg_cost"]),
            }
            for row in repo.get_open_positions()
        ]
        result = {
            "ledger_positions": ledger_positions,
            "broker_positions": [
                {"symbol": p.symbol, "qty": p.qty, "avg_cost": p.avg_cost}
                for p in broker_positions
            ],
            "drift_symbols": sorted(drift_symbols),
            "drift_count": len(drift_symbols),
        }
        print(json.dumps(result, indent=2, default=str))
        return 0
    finally:
        conn.close()


# ── 共通ヘルパー ───────────────────────────────────────────────────────


def _resolve_trade_date(trade_date_arg: str) -> str | None:
    """--trade-date AUTO または明示的日付を解決する。

    AUTO の場合は ``current_trade_date(now_jst())`` を呼び出す。
    コアセッション外で None になる場合はエラーメッセージを出力して None を返す。
    """
    if trade_date_arg == "AUTO":
        from trade_core.util.timebase import current_trade_date, now_jst

        td = current_trade_date(now_jst())
        if td is None:
            print(
                "ERROR: AUTO trade_date resolved to None (outside core session "
                "21:00-06:00 JST). Specify --trade-date YYYY-MM-DD explicitly.",
                file=sys.stderr,
            )
            return None
        return td
    return trade_date_arg


def _load_payload(path: str) -> dict[str, Any]:
    """--file 引数から JSON ペイロードを読み込む。``-`` は stdin。"""
    if path == "-":
        return json.load(sys.stdin)
    with open(path) as f:
        return json.load(f)


def _rows_to_dicts(rows: Any) -> list[dict[str, Any]]:
    """sqlite3.Row のリストを dict のリストに変換する。"""
    return [dict(row) for row in rows]


# ── policy サブコマンド ───────────────────────────────────────────────


def _cmd_policy_upsert(args: argparse.Namespace) -> int:
    """policy を upsert する。"""
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    file_data: dict[str, Any] = {}
    if args.file is not None:
        try:
            file_data = _load_payload(args.file)
        except (json.JSONDecodeError, OSError) as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1

    policy_id = args.policy_id or file_data.get("policy_id")
    version = (
        args.policy_version
        if args.policy_version is not None
        else file_data.get("version")
    )
    status = args.status or file_data.get("status")
    hypothesis = args.hypothesis if args.hypothesis else file_data.get("hypothesis", "")
    capital_share = (
        args.capital_share
        if args.capital_share is not None
        else file_data.get("capital_share", 0.0)
    )
    parent_version = (
        args.parent_version
        if args.parent_version is not None
        else file_data.get("parent_version")
    )

    if policy_id is None or version is None or status is None:
        print(
            json.dumps(
                {
                    "error": "policy_id, version, status are required "
                    "(via args or --file)"
                }
            ),
            file=sys.stderr,
        )
        return 1

    if status not in _POLICY_STATUSES:
        print(
            json.dumps(
                {
                    "error": f"invalid status: {status!r}; "
                    f"must be one of {sorted(_POLICY_STATUSES)}"
                }
            ),
            file=sys.stderr,
        )
        return 1

    params: dict[str, Any]
    if args.params is not None and args.params_file is not None:
        print(
            json.dumps({"error": "--params and --params-file are mutually exclusive"}),
            file=sys.stderr,
        )
        return 1
    if args.params_file is not None:
        try:
            params = _load_payload(args.params_file)
        except (json.JSONDecodeError, OSError) as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
    elif args.params is not None:
        try:
            params = json.loads(args.params)
        except json.JSONDecodeError as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
    else:
        params = file_data.get("params", {})
        if not isinstance(params, dict):
            params = {}

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        repo.upsert_policy(
            policy_id=policy_id,
            version=int(version),
            status=status,
            hypothesis=hypothesis or "",
            params_json=json.dumps(params, sort_keys=True),
            capital_share=float(capital_share),
            parent_version=int(parent_version) if parent_version is not None else None,
        )
        print(
            json.dumps(
                {
                    "policy_id": policy_id,
                    "version": int(version),
                    "status": status,
                    "capital_share": float(capital_share),
                },
                indent=2,
            )
        )
        return 0
    finally:
        conn.close()


def _cmd_policy_list(args: argparse.Namespace) -> int:
    """全ポリシーを JSON リストで返す。"""
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        policies = _rows_to_dicts(repo.list_policies())
        print(json.dumps({"policies": policies}, indent=2, default=str))
        return 0
    finally:
        conn.close()


# ── universe サブコマンド ─────────────────────────────────────────────


def _cmd_universe_add(args: argparse.Namespace) -> int:
    """ユニバースに銘柄を追加する。ブロックリスト銘柄は拒否する。"""
    from trade_core.config import load_blocklist, load_config
    from trade_core.domain import normalize_symbol, ticker_root
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    if args.status not in _UNIVERSE_STATUSES:
        print(
            json.dumps(
                {
                    "error": f"invalid status: {args.status!r}; "
                    f"must be one of {sorted(_UNIVERSE_STATUSES)}"
                }
            ),
            file=sys.stderr,
        )
        return 1

    blocklist = load_blocklist()
    normalized: list[str] = []
    for raw in args.symbols:
        try:
            sym = normalize_symbol(raw)
        except ValueError as e:
            print(
                json.dumps({"error": f"invalid symbol {raw!r}: {e}"}),
                file=sys.stderr,
            )
            return 1
        if ticker_root(sym) in blocklist:
            print(
                json.dumps(
                    {
                        "error": f"symbol {sym} is in the blocklist",
                        "symbol": sym,
                    }
                ),
                file=sys.stderr,
            )
            return 1
        normalized.append(sym)

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        for sym in normalized:
            repo.upsert_universe_symbol(
                symbol=sym,
                kind=args.kind,
                status=args.status,
                reason=args.reason or "",
                added_by=args.added_by or "cli",
            )
        print(
            json.dumps(
                {
                    "added": normalized,
                    "kind": args.kind,
                    "status": args.status,
                },
                indent=2,
            )
        )
        return 0
    finally:
        conn.close()


def _cmd_universe_remove(args: argparse.Namespace) -> int:
    """ユニバース銘柄を blocked に遷移して監査履歴を残す。"""
    from trade_core.config import load_config
    from trade_core.domain import normalize_symbol
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    try:
        sym = normalize_symbol(args.symbol)
    except ValueError as e:
        print(
            json.dumps({"error": f"invalid symbol {args.symbol!r}: {e}"}),
            file=sys.stderr,
        )
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        repo.upsert_universe_symbol(
            symbol=sym,
            kind=args.kind or "stock",
            status="blocked",
            reason=args.reason or "cli_remove",
            added_by=args.added_by or "cli",
        )
        print(json.dumps({"removed": sym, "status": "blocked"}, indent=2))
        return 0
    finally:
        conn.close()


def _cmd_universe_list(args: argparse.Namespace) -> int:
    """全ユニバース銘柄を JSON リストで返す。protected は出力しない。"""
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        rows = _rows_to_dicts(repo.list_universe())
        for row in rows:
            row.pop("protected", None)
        print(json.dumps({"universe": rows}, indent=2, default=str))
        return 0
    finally:
        conn.close()


# ── context サブコマンド ──────────────────────────────────────────────


def _cmd_context_research(args: argparse.Namespace) -> int:
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.util.timebase import get_market_status, now_jst

    trade_date = _resolve_trade_date(args.trade_date)
    if trade_date is None:
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        output = {
            "trade_date": trade_date,
            "market_status": get_market_status(now_jst()).value,
            "universe": _rows_to_dicts(repo.list_active_universe()),
            "recent_observations": _rows_to_dicts(repo.list_observations(trade_date)),
            "market_flags": _rows_to_dicts(repo.list_recent_market_flags()),
        }
        print(json.dumps(output, indent=2, default=str))
        return 0
    finally:
        conn.close()


def _cmd_context_policy(args: argparse.Namespace) -> int:
    from trade_core.config import load_blocklist, load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.runtime.settings import RuntimeSettings

    trade_date = _resolve_trade_date(args.trade_date)
    if trade_date is None:
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        settings = RuntimeSettings.from_config(cfg, load_blocklist())

        # account_snapshot を runtime_state から取得
        snapshot_json = repo.get_runtime_state("account_snapshot")
        account = json.loads(snapshot_json) if snapshot_json else None

        positions = repo.get_open_positions()
        open_slots = settings.max_positions - len(positions)

        output = {
            "trade_date": trade_date,
            "active_policies": _rows_to_dicts(repo.list_active_policies()),
            "positions": _rows_to_dicts(positions),
            "account": account,
            "open_slots": open_slots,
            "observations": _rows_to_dicts(repo.list_observations(trade_date)),
            "market_flags": _rows_to_dicts(repo.list_recent_market_flags()),
            "risk": {
                "max_positions": settings.max_positions,
                "one_trade_cap": settings.one_trade_cap,
                "forced_dd_pct": settings.forced_dd_pct,
            },
        }
        print(json.dumps(output, indent=2, default=str))
        return 0
    finally:
        conn.close()


# ── observation write サブコマンド ────────────────────────────────────


def _cmd_observation_write(args: argparse.Namespace) -> int:
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.research.contract import save_observation

    trade_date = _resolve_trade_date(args.trade_date)
    if trade_date is None:
        return 1

    try:
        data = _load_payload(args.file)
    except (json.JSONDecodeError, OSError) as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        run_id = data.get("source_run_id", "")
        job_run_id = repo.start_job_run("research", run_id)
        try:
            obs_id = save_observation(repo, trade_date, data)
            repo.finish_job_run(job_run_id, "success")
            repo.update_loop_step(trade_date, "research_ok", True)
            print(
                json.dumps(
                    {"observation_id": obs_id, "job_run_id": job_run_id},
                    indent=2,
                )
            )
            return 0
        except Exception as e:
            repo.finish_job_run(job_run_id, "failed", json.dumps({"error": str(e)}))
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
    finally:
        conn.close()


# ── intents write サブコマンド ────────────────────────────────────────


def _cmd_intents_write(args: argparse.Namespace) -> int:
    from trade_core.config import load_blocklist, load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.policy.contract import WriteResult, write_intents
    from trade_core.runtime.settings import RuntimeSettings

    trade_date = _resolve_trade_date(args.trade_date)
    if trade_date is None:
        return 1

    try:
        data = _load_payload(args.file)
    except (json.JSONDecodeError, OSError) as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        settings = RuntimeSettings.from_config(cfg, load_blocklist())

        # account_snapshot を runtime_state から取得（BUY クランプ用）
        snapshot_json = repo.get_runtime_state("account_snapshot")
        account_snapshot = json.loads(snapshot_json) if snapshot_json else None

        run_id = data.get("source_run_id", "")
        try:
            result: WriteResult = write_intents(
                repo,
                trade_date=trade_date,
                data=data,
                settings=settings,
                account_snapshot=account_snapshot,
                run_id=run_id,
            )
            print(
                json.dumps(
                    {
                        "inserted": result.inserted,
                        "holds": result.holds,
                        "clamped": result.clamped,
                        "skipped": result.skipped,
                        "job_run_id": result.job_run_id,
                    },
                    indent=2,
                )
            )
            return 0
        except Exception as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
    finally:
        conn.close()


# ── measure run サブコマンド ────────────────────────────────────────────


def _cmd_measure_run(args: argparse.Namespace) -> int:
    """measure ジョブ: performance_snapshots を計算し loop_runs.measure_ok を更新する。

    1. journal の改善を全て ledger へ反映 (measure job_run)
    2. trade_date_close の trades から performance_snapshots を UPSERT
    3. act_ok を再評価 → 全て True なら measure_ok を 1 にして completed を自動再計算
    """
    from trade_core.config import load_config
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    trade_date = _resolve_trade_date(args.trade_date)
    if trade_date is None:
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        run_id = f"measure-{trade_date}"
        job_run_id = repo.start_job_run("measure", run_id)
        try:
            perfs = repo.compute_performance_for_day(trade_date)
            # act_ok を再評価して loop_runs に書き込み、
            # その後 measure_ok を act_ok の結果で設定する
            act_ok = repo.compute_act_ok(trade_date)
            repo.update_loop_step(trade_date, "act_ok", bool(act_ok))
            note = f"act_ok={act_ok}, snapshots={len(perfs)}"
            repo.update_loop_step(
                trade_date,
                "measure_ok",
                bool(act_ok),
                notes=note,
            )
            repo.finish_job_run(job_run_id, "success")
            print(
                json.dumps(
                    {
                        "trade_date": trade_date,
                        "snapshots": len(perfs),
                        "act_ok": act_ok,
                        "measure_ok": bool(act_ok),
                        "job_run_id": job_run_id,
                        "performance": _rows_to_dicts(perfs),
                    },
                    indent=2,
                    default=str,
                )
            )
            return 0
        except Exception as e:
            repo.finish_job_run(job_run_id, "failed", json.dumps({"error": str(e)}))
            repo.update_loop_step(
                trade_date,
                "measure_ok",
                False,
                notes=f"exception: {e}",
            )
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
    finally:
        conn.close()


# ── improve propose / apply / rollback サブコマンド ─────────────────────


def _cmd_improve_propose(args: argparse.Namespace) -> int:
    """improve ジョブ: performance_snapshot とactive policy を見て simple rule で
    ImprovementProposal を保存する。

    proposal payload は --proposal-file から読み込む（省略時は ``{"action":
    "no_change"}`` で no_change 提案のみを作成する）。
    """
    from trade_core.config import load_config
    from trade_core.improve.contract import propose_improvement
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository
    from trade_core.notify.notifier import NotifyEvent, default_notifier, safe_send

    trade_date = _resolve_trade_date(args.trade_date)
    if trade_date is None:
        return 1

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        run_id = f"improve-propose-{trade_date}"
        job_run_id = repo.start_job_run("improve", run_id)
        changes: dict[str, Any] | None = None
        analysis_text = ""
        if args.proposal_file:
            try:
                changes = _load_payload(args.proposal_file)
            except (json.JSONDecodeError, OSError) as e:
                repo.finish_job_run(job_run_id, "failed", json.dumps({"error": str(e)}))
                print(json.dumps({"error": str(e)}), file=sys.stderr)
                return 1
            # analysis は changes ではなく improvements.analysis 列へ記録する
            raw_analysis = changes.pop("analysis", "")
            if isinstance(raw_analysis, str):
                analysis_text = raw_analysis.strip()
        if not changes:
            changes = None
        try:
            action_name = (
                str(changes.get("action")) if changes else "no_change"
            )
            default_analysis = f"WP7 auto: {action_name}"
            proposal = propose_improvement(
                repo,
                trade_date=trade_date,
                changes=changes,
                analysis=analysis_text or default_analysis,
            )
            if proposal is None:
                repo.finish_job_run(job_run_id, "success")
                print(json.dumps({"proposal": None}, indent=2))
                return 0

            repo.finish_job_run(job_run_id, "success")
            # consecutive_no_change 5 で notify
            count = repo.get_consecutive_no_change()
            notifier = default_notifier()
            if proposal.change_class == "safe" and count >= 5:
                safe_send(
                    notifier,
                    NotifyEvent(
                        kind="no_change_5x",
                        severity="warning",
                        payload={"consecutive_no_change": count},
                    ),
                )
                # 通知を出したあとリセット
                repo.reset_consecutive_no_change()

            print(
                json.dumps(
                    {
                        "proposal_id": proposal.improvement_id,
                        "change_class": proposal.change_class,
                        "trade_date": proposal.trade_date,
                        "summary": proposal.summary,
                        "before": proposal.before,
                        "after": proposal.after,
                        "job_run_id": job_run_id,
                    },
                    indent=2,
                    default=str,
                )
            )
            return 0
        except Exception as e:
            repo.finish_job_run(job_run_id, "failed", json.dumps({"error": str(e)}))
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
    finally:
        conn.close()


def _cmd_improve_apply(args: argparse.Namespace) -> int:
    """safe improvement 提案を原子的に適用する。dangerous は exit 2、no-op 系は 1。"""
    from trade_core.config import load_config
    from trade_core.improve.contract import apply_improvement
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        try:
            outcome = apply_improvement(repo, int(args.proposal_id))
        except ValueError as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "proposal_id": outcome.improvement_id,
                    "change_class": outcome.change_class,
                    "status": outcome.status,
                    "notes": outcome.notes,
                },
                indent=2,
                default=str,
            )
        )
        if outcome.status == "skipped_non_safe":
            return 2
        if outcome.status != "applied":
            return 1
        return 0
    finally:
        conn.close()


def _cmd_improve_rollback(args: argparse.Namespace) -> int:
    """safe improvement を before_json の状態へロールバックする。"""
    from trade_core.config import load_config
    from trade_core.improve.contract import rollback_improvement
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    cfg = load_config()
    conn = get_connection(cfg["ledger"]["db_path"])
    try:
        repo = LedgerRepository(conn)
        try:
            outcome = rollback_improvement(repo, int(args.improvement_id))
        except ValueError as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "improvement_id": outcome.improvement_id,
                    "change_class": outcome.change_class,
                    "status": outcome.status,
                    "notes": outcome.notes,
                },
                indent=2,
                default=str,
            )
        )
        if outcome.status != "rolled_back":
            return 1
        return 0
    finally:
        conn.close()


# ── パーサー構築 ──────────────────────────────────────────────────────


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

    # reconcile サブコマンド群 (WP8)
    sub_reconcile = sub.add_parser(
        "reconcile", help="Broker/Ledger position reconciliation"
    )
    sub_reconcile_sub = sub_reconcile.add_subparsers(dest="reconcile_command")
    sub_reconcile_check = sub_reconcile_sub.add_parser(
        "check", help="Compare broker positions vs ledger positions (pre-flight check)"
    )
    sub_reconcile_check.set_defaults(func=_cmd_reconcile_check)

    # policy サブコマンド群（WP8.5-B）
    sub_policy = sub.add_parser("policy", help="Policy management")
    sub_policy_sub = sub_policy.add_subparsers(dest="policy_command")

    sub_policy_upsert = sub_policy_sub.add_parser(
        "upsert", help="Upsert a policy version"
    )
    sub_policy_upsert.add_argument(
        "--file",
        default=None,
        help="JSON file containing full policy fields (individual args override)",
    )
    sub_policy_upsert.add_argument("--policy-id", default=None, help="Policy ID")
    sub_policy_upsert.add_argument(
        "--policy-version",
        default=None,
        type=int,
        dest="policy_version",
        help="Policy version",
    )
    sub_policy_upsert.add_argument(
        "--status",
        default=None,
        help="Policy status (proposed|active|paused|rejected|superseded)",
    )
    sub_policy_upsert.add_argument(
        "--hypothesis", default="", help="Policy hypothesis text"
    )
    sub_policy_upsert.add_argument(
        "--params",
        default=None,
        help="JSON parameters string (mutually exclusive with --params-file)",
    )
    sub_policy_upsert.add_argument(
        "--params-file",
        default=None,
        help="JSON parameters file path (mutually exclusive with --params)",
    )
    sub_policy_upsert.add_argument(
        "--capital-share",
        default=None,
        type=float,
        help="Capital share allocation",
    )
    sub_policy_upsert.add_argument(
        "--parent-version",
        default=None,
        type=int,
        help="Parent policy version",
    )
    sub_policy_upsert.set_defaults(func=_cmd_policy_upsert)

    sub_policy_list = sub_policy_sub.add_parser("list", help="List all policy versions")
    sub_policy_list.set_defaults(func=_cmd_policy_list)

    # universe サブコマンド群（WP8.5-B）
    sub_universe = sub.add_parser("universe", help="Universe symbol management")
    sub_universe_sub = sub_universe.add_subparsers(dest="universe_command")

    sub_universe_add = sub_universe_sub.add_parser(
        "add", help="Add symbols to the universe"
    )
    sub_universe_add.add_argument(
        "symbols",
        nargs="+",
        help="Symbols to add (e.g. AAPL US.AAPL)",
    )
    sub_universe_add.add_argument(
        "--kind", default="stock", help="Symbol kind (stock|sector_etf)"
    )
    sub_universe_add.add_argument(
        "--status", default="active", help="Symbol status (active|blocked)"
    )
    sub_universe_add.add_argument("--reason", default="", help="Reason for adding")
    sub_universe_add.add_argument(
        "--added-by", default="cli", help="Who/what added the symbol"
    )
    sub_universe_add.set_defaults(func=_cmd_universe_add)

    sub_universe_remove = sub_universe_sub.add_parser(
        "remove", help="Remove a symbol from the active universe"
    )
    sub_universe_remove.add_argument(
        "symbol", help="Symbol to remove (e.g. AAPL US.AAPL)"
    )
    sub_universe_remove.add_argument(
        "--kind", default="stock", help="Symbol kind (stock|sector_etf)"
    )
    sub_universe_remove.add_argument(
        "--reason", default="cli_remove", help="Reason for removal"
    )
    sub_universe_remove.add_argument(
        "--added-by", default="cli", help="Who/what removed the symbol"
    )
    sub_universe_remove.set_defaults(func=_cmd_universe_remove)

    sub_universe_list = sub_universe_sub.add_parser(
        "list", help="List all universe symbols"
    )
    sub_universe_list.set_defaults(func=_cmd_universe_list)

    # context サブコマンド群
    sub_context = sub.add_parser("context", help="Context retrieval for job prompts")
    sub_context_sub = sub_context.add_subparsers(dest="context_command")

    sub_context_research = sub_context_sub.add_parser(
        "research", help="Show research context (universe, observations, flags)"
    )
    sub_context_research.add_argument(
        "--trade-date",
        default="AUTO",
        help="Trade date (YYYY-MM-DD) or AUTO (default)",
    )
    sub_context_research.set_defaults(func=_cmd_context_research)

    sub_context_policy = sub_context_sub.add_parser(
        "policy", help="Show policy context (policies, positions, risk)"
    )
    sub_context_policy.add_argument(
        "--trade-date",
        default="AUTO",
        help="Trade date (YYYY-MM-DD) or AUTO (default)",
    )
    sub_context_policy.set_defaults(func=_cmd_context_policy)

    # observation サブコマンド群
    sub_observation = sub.add_parser("observation", help="Observation operations")
    sub_observation_sub = sub_observation.add_subparsers(dest="observation_command")
    sub_observation_write = sub_observation_sub.add_parser(
        "write", help="Write a validated observation to the ledger"
    )
    sub_observation_write.add_argument(
        "--file",
        required=True,
        help="JSON file path, or - for stdin",
    )
    sub_observation_write.add_argument(
        "--trade-date",
        default="AUTO",
        help="Trade date (YYYY-MM-DD) or AUTO (default)",
    )
    sub_observation_write.set_defaults(func=_cmd_observation_write)

    # intents サブコマンド群
    sub_intents = sub.add_parser("intents", help="Policy intents operations")
    sub_intents_sub = sub_intents.add_subparsers(dest="intents_command")
    sub_intents_write = sub_intents_sub.add_parser(
        "write", help="Write validated policy intents to the ledger"
    )
    sub_intents_write.add_argument(
        "--file",
        required=True,
        help="JSON file path, or - for stdin",
    )
    sub_intents_write.add_argument(
        "--trade-date",
        default="AUTO",
        help="Trade date (YYYY-MM-DD) or AUTO (default)",
    )
    sub_intents_write.set_defaults(func=_cmd_intents_write)

    # measure サブコマンド群（WP7）
    sub_measure = sub.add_parser(
        "measure", help="Measure job (compute daily performance)"
    )
    sub_measure_sub = sub_measure.add_subparsers(dest="measure_command")
    sub_measure_run = sub_measure_sub.add_parser(
        "run", help="Compute performance snapshots for trade_date"
    )
    sub_measure_run.add_argument(
        "--trade-date",
        default="AUTO",
        help="Trade date (YYYY-MM-DD) or AUTO (default)",
    )
    sub_measure_run.set_defaults(func=_cmd_measure_run)

    # improve サブコマンド群（WP7）
    sub_improve = sub.add_parser("improve", help="Improve job (propose safe change)")
    sub_improve_sub = sub_improve.add_subparsers(dest="improve_command")
    sub_improve_propose = sub_improve_sub.add_parser(
        "propose", help="Propose an improvement proposal"
    )
    sub_improve_propose.add_argument(
        "--trade-date",
        default="AUTO",
        help="Trade date (YYYY-MM-DD) or AUTO (default)",
    )
    sub_improve_propose.add_argument(
        "--proposal-file",
        default=None,
        help="JSON proposal file path, or - for stdin (default: no_change)",
    )
    sub_improve_propose.set_defaults(func=_cmd_improve_propose)

    sub_improve_apply = sub_improve_sub.add_parser(
        "apply", help="Apply a safe improvement (atomic, exits 2 if dangerous)"
    )
    sub_improve_apply.add_argument(
        "--proposal-id",
        required=True,
        type=int,
        help="improvements.id of the proposal to apply",
    )
    sub_improve_apply.set_defaults(func=_cmd_improve_apply)

    sub_improve_rollback = sub_improve_sub.add_parser(
        "rollback", help="Roll back an applied safe improvement"
    )
    sub_improve_rollback.add_argument(
        "--improvement-id",
        required=True,
        type=int,
        help="improvements.id of the applied improvement to roll back",
    )
    sub_improve_rollback.set_defaults(func=_cmd_improve_rollback)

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
