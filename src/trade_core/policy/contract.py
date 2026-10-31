"""Policy intents / holds の JSON Schema 検証、安全チェック、永続化。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import jsonschema

from trade_core.domain import (
    P2_NORMAL_SELL,
    P3_BUY,
    Deny,
    Intent,
    OrderStyle,
    PortfolioSnapshot,
    Side,
    max_qty_for_buy,
    normalize_symbol,
    precheck_intent,
)
from trade_core.ledger.repository import LedgerRepository
from trade_core.runtime.settings import RuntimeSettings

_SCHEMA_PATH = Path(__file__).parent / "schemas" / "intents.v1.json"


@dataclass
class WriteResult:
    """write_intents の実行結果。"""

    inserted: int = 0
    holds: int = 0
    clamped: int = 0
    skipped: list[dict[str, str]] = field(default_factory=list)
    job_run_id: int | None = None


def _load_schema() -> dict[str, Any]:
    with open(_SCHEMA_PATH) as f:
        return json.load(f)


def validate_intents_payload(data: dict[str, Any]) -> None:
    """jsonschema で intents/holds 構造を検証する。不正な場合は ValidationError を送出する。"""
    jsonschema.validate(instance=data, schema=_load_schema())


def write_intents(
    repo: LedgerRepository,
    trade_date: str,
    data: dict[str, Any],
    settings: RuntimeSettings,
    account_snapshot: dict[str, Any] | None,
    run_id: str = "",
) -> WriteResult:
    """検証、クランプ、保存のフルパイプラインを実行する。

    全ての hold/intent 処理は単一トランザクション内で行う。
    job_run の開始・終了記録はトランザクション外で管理する。
    """
    job_run_id = repo.start_job_run("policy", run_id)

    try:
        validate_intents_payload(data)
    except jsonschema.ValidationError as exc:
        repo.finish_job_run(job_run_id, "failed", json.dumps({"error": str(exc)}))
        raise

    result = WriteResult(job_run_id=job_run_id)

    try:
        repo.conn.execute("BEGIN IMMEDIATE")
        _process_holds(repo, trade_date, data.get("holds", []), result)
        _process_intents(
            repo,
            trade_date,
            data.get("intents", []),
            settings,
            account_snapshot,
            result,
        )
        repo.conn.execute("COMMIT")
    except Exception as exc:
        repo.conn.execute("ROLLBACK")
        repo.finish_job_run(job_run_id, "failed", json.dumps({"error": str(exc)}))
        raise

    repo.finish_job_run(job_run_id, "success")
    # Decide: Intent または HOLD 記録があれば decide_ok を 1 にする
    if result.inserted > 0 or result.holds > 0:
        repo.update_loop_step(trade_date, "decide_ok", True)
    return result


def _process_holds(
    repo: LedgerRepository,
    trade_date: str,
    holds: list[dict[str, Any]],
    result: WriteResult,
) -> None:
    """hold 決定を処理して Ledger へ保存する。"""
    for hold in holds:
        policy_id = hold.get("policy_id")
        if policy_id is not None:
            version_info = repo.get_active_policy_version(policy_id)
            if version_info is None:
                result.skipped.append(
                    {"symbol": policy_id, "side": "HOLD", "reason": "policy not active"}
                )
                continue
        repo.insert_hold_decision(
            trade_date=trade_date,
            reason_code=hold.get("reason_code", ""),
            policy_id=policy_id,
            context_json=json.dumps(hold, sort_keys=True),
        )
        result.holds += 1


def _process_intents(
    repo: LedgerRepository,
    trade_date: str,
    intents: list[dict[str, Any]],
    settings: RuntimeSettings,
    account_snapshot: dict[str, Any] | None,
    result: WriteResult,
) -> None:
    """各インテントを検証、クランプ、保存する。"""
    blocklist = set(settings.blocklist)

    open_positions = repo.get_open_positions()
    batch_positions: dict[str, int] = {
        str(row["symbol"]): int(row["qty"]) for row in open_positions
    }
    universe_symbols = {str(row["symbol"]) for row in repo.list_active_universe()}
    open_position_symbols = set(batch_positions.keys())

    for raw in intents:
        _process_single_intent(
            repo,
            trade_date,
            raw,
            settings,
            account_snapshot,
            result,
            blocklist,
            batch_positions,
            universe_symbols,
            open_position_symbols,
        )


def _process_single_intent(
    repo: LedgerRepository,
    trade_date: str,
    raw: dict[str, Any],
    settings: RuntimeSettings,
    account_snapshot: dict[str, Any] | None,
    result: WriteResult,
    blocklist: set[str],
    batch_positions: dict[str, int],
    universe_symbols: set[str],
    open_position_symbols: set[str],
) -> None:
    """単一インテントの検証、クランプ、保存を行う。"""
    symbol = raw.get("symbol", "")
    side = raw.get("side", "")
    qty = int(raw.get("qty", 0))
    limit_price = raw.get("limit_price")
    order_style = raw.get("order_style", "")
    reason_code = raw.get("reason_code", "")
    policy_id = raw.get("policy_id")

    def skip(reason: str) -> None:
        result.skipped.append({"symbol": symbol, "side": side, "reason": reason})

    try:
        symbol = normalize_symbol(symbol)
    except ValueError as exc:
        skip(f"invalid symbol: {exc}")
        return

    if side == Side.BUY and order_style != OrderStyle.LIMIT:
        skip("BUY must be LIMIT")
        return
    if side == Side.BUY and (limit_price is None or limit_price <= 0):
        skip("BUY requires positive limit_price")
        return
    if side == Side.SELL and order_style not in (
        OrderStyle.LIMIT,
        OrderStyle.MARKETISH,
    ):
        skip("SELL order_style must be LIMIT or MARKETISH")
        return
    if (
        side == Side.SELL
        and order_style == OrderStyle.LIMIT
        and (limit_price is None or limit_price <= 0)
    ):
        skip("SELL LIMIT requires positive limit_price")
        return
    if (
        side == Side.SELL
        and order_style == OrderStyle.MARKETISH
        and limit_price is not None
    ):
        # MARKETISH に limit_price を同梱すると queue_drain が limit を無視して
        # last*(1-slip) を計算する。LLM 指定価格がサイレントに捨てられる事故
        # (2026-10-30 NVDA: LIMIT 206.0 指定が MARKETISH として発火) を防ぐ。
        # LLM の意思を尊重し LIMIT に解決し、Slack 報告に明示する。
        order_style = OrderStyle.LIMIT
        result.clamped += 1
        result.skipped.append(
            {
                "symbol": symbol,
                "side": side,
                "reason": f"order_style MARKETISH+limit_price {limit_price} resolved to LIMIT",
            }
        )

    if (
        side == Side.BUY
        and symbol not in universe_symbols
        and symbol not in open_position_symbols
    ):
        skip("symbol not in universe or positions")
        return

    if policy_id is not None:
        version_info = repo.get_active_policy_version(policy_id)
        if version_info is None:
            skip("policy not active")
            return
        policy_version = version_info[0]
    else:
        policy_version = None

    if side == Side.BUY:
        owner = repo.get_symbol_owner(symbol)
        if owner is not None and owner != (policy_id, policy_version):
            skip(f"position belongs to policy {owner[0]}@{owner[1]}")
            return

    priority = P3_BUY if side == Side.BUY else P2_NORMAL_SELL
    intent = Intent(
        intent_id="",
        trade_date=trade_date,
        symbol=symbol,
        side=side,
        qty=qty,
        priority=priority,
        order_style=order_style,
        limit_price=limit_price,
        reason_code=reason_code,
        policy_id=policy_id,
        policy_version=policy_version,
    )
    portfolio_snapshot = PortfolioSnapshot(
        positions=dict(batch_positions),
        cash=float(account_snapshot.get("cash", 0.0)) if account_snapshot else 0.0,
        portfolio_value=(
            float(account_snapshot.get("portfolio_value", 0.0))
            if account_snapshot
            else 0.0
        ),
        max_positions=settings.max_positions,
    )

    decision = precheck_intent(intent, portfolio_snapshot, blocklist)
    if isinstance(decision, Deny):
        skip(decision.reason)
        return

    if side == Side.BUY:
        clamped_qty = _clamp_buy_qty(
            repo,
            qty,
            limit_price,
            settings,
            account_snapshot,
            policy_id,
            policy_version,
        )
        if clamped_qty is not None and clamped_qty <= 0:
            skip("BUY size limit is zero")
            return
        if clamped_qty is not None and clamped_qty < qty:
            result.clamped += 1
            qty = clamped_qty

    intent_id = str(uuid4())
    try:
        repo.insert_intent(
            intent_id=intent_id,
            trade_date=trade_date,
            symbol=symbol,
            side=side,
            qty=qty,
            priority=priority,
            order_style=order_style,
            limit_price=limit_price,
            reason_code=reason_code,
            policy_id=policy_id,
            policy_version=policy_version,
        )
    except sqlite3.IntegrityError:
        skip("duplicate intent (dedup constraint)")
        return

    batch_positions[symbol] = batch_positions.get(symbol, 0) + qty
    result.inserted += 1


def _clamp_buy_qty(
    repo: LedgerRepository,
    qty: int,
    limit_price: float | None,
    settings: RuntimeSettings,
    account_snapshot: dict[str, Any] | None,
    policy_id: str | None,
    policy_version: int | None,
) -> int | None:
    """account_snapshot がある場合、BUY 数量をクランプする。

    account_snapshot が None の場合は fail-open（None を返し、クランプしない）。
    """
    if account_snapshot is None:
        return None
    if "cash" not in account_snapshot or "portfolio_value" not in account_snapshot:
        return None

    capital_share = repo.get_policy_capital_share(policy_id, policy_version)
    max_qty = max_qty_for_buy(
        portfolio_value=float(account_snapshot["portfolio_value"]),
        cash=float(account_snapshot["cash"]),
        entry_price=limit_price or 0.0,
        one_trade_cap=settings.one_trade_cap,
        hard_dd=settings.hard_dd,
        capital_share=capital_share,
    )
    return max_qty
