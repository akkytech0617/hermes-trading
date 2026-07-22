"""Pending Intent の決定論的な drain と Order poll。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from trade_core.broker import (
    BrokerError,
    BrokerPort,
    FatalBrokerError,
    PlaceOrderRequest,
    Quote,
    TransientBrokerError,
)
from trade_core.domain import (
    Deny,
    Intent,
    IntentStatus,
    OrderStyle,
    PortfolioSnapshot,
    Side,
    max_qty_for_buy,
    precheck_intent,
)
from trade_core.ledger.repository import LedgerRepository
from trade_core.runtime.settings import RuntimeSettings


@dataclass(frozen=True)
class DrainResult:
    submitted: int = 0
    rejected: int = 0
    deferred: int = 0


@dataclass(frozen=True)
class PollResult:
    filled: int = 0
    terminal: int = 0
    deferred: int = 0


def _intent_from_row(row: object) -> Intent:
    return Intent(
        intent_id=row["intent_id"],  # type: ignore[index]
        trade_date=row["trade_date"],  # type: ignore[index]
        symbol=row["symbol"],  # type: ignore[index]
        side=row["side"],  # type: ignore[index]
        qty=int(row["qty"]),  # type: ignore[index]
        priority=int(row["priority"]),  # type: ignore[index]
        status=row["status"],  # type: ignore[index]
        order_style=row["order_style"],  # type: ignore[index]
        limit_price=row["limit_price"],  # type: ignore[index]
        reason_code=row["reason_code"],  # type: ignore[index]
        policy_id=row["policy_id"],  # type: ignore[index]
        policy_version=row["policy_version"],  # type: ignore[index]
    )


def _is_stale(ts: str, now: datetime, stale_after_sec: int) -> bool:
    """intent の生成時刻 ``ts`` から経過秒数が ``stale_after_sec`` 以上なら
    stale と判定する。tz naive/aware の混在に両対応する。"""
    created = datetime.fromisoformat(ts)
    if created.tzinfo is None:
        if now.tzinfo is not None:
            created = created.replace(tzinfo=now.tzinfo)
    else:
        if now.tzinfo is None:
            now = now.replace(tzinfo=created.tzinfo)
    return (now - created).total_seconds() >= stale_after_sec


def _portfolio_snapshot(
    repo: LedgerRepository,
    broker: BrokerPort,
    quotes: dict[str, Quote],
    max_positions: int,
) -> PortfolioSnapshot:
    positions = {
        str(row["symbol"]): int(row["qty"]) for row in repo.get_open_positions()
    }
    for symbol in repo.list_submitted_buy_symbols():
        positions.setdefault(symbol, 0)
    cash = float(broker.cash())
    market_value = 0.0
    for row in repo.get_open_positions():
        quote = quotes.get(str(row["symbol"]))
        mark = (
            quote.last
            if quote is not None and not quote.invalid and quote.last > 0
            else float(row["avg_cost"])
        )
        market_value += int(row["qty"]) * mark
    return PortfolioSnapshot(
        positions=positions,
        cash=cash,
        portfolio_value=cash + market_value,
        max_positions=max_positions,
    )


def _reject(repo: LedgerRepository, intent_id: str, reason: str) -> None:
    repo.update_intent_status(
        intent_id,
        IntentStatus.REJECTED,
        result_note=reason,
    )


def drain_pending_intents(
    repo: LedgerRepository,
    broker: BrokerPort,
    quotes: dict[str, Quote],
    settings: RuntimeSettings,
    reconcile_drift_symbols: set[str],
    now: datetime,
) -> DrainResult:
    """pending Intent を priority、timestamp 順に検証して Broker へ送信する。"""
    submitted = rejected = deferred = 0
    for row in repo.list_pending_intents():
        intent = _intent_from_row(row)
        if _is_stale(str(row["ts"]), now, settings.stale_intent_sec):
            repo.update_intent_status(
                intent.intent_id,
                IntentStatus.EXPIRED,
                result_note="stale pending intent",
            )
            rejected += 1
            continue

        quote = quotes.get(intent.symbol)
        if quote is None or quote.invalid or quote.last <= 0:
            repo.update_pending_intent_note(intent.intent_id, "invalid quote; deferred")
            deferred += 1
            continue
        if intent.side == Side.BUY and intent.symbol in reconcile_drift_symbols:
            repo.update_pending_intent_note(
                intent.intent_id,
                "reconcile drift unresolved; BUY deferred",
            )
            deferred += 1
            continue

        portfolio = _portfolio_snapshot(
            repo,
            broker,
            quotes,
            settings.max_positions,
        )
        decision = precheck_intent(intent, portfolio, set(settings.blocklist))
        if isinstance(decision, Deny):
            _reject(repo, intent.intent_id, decision.reason)
            rejected += 1
            continue

        owner = repo.get_symbol_owner(
            intent.symbol,
            exclude_intent_id=intent.intent_id,
        )
        requested_owner = (intent.policy_id, intent.policy_version)
        if intent.side == Side.BUY and owner is not None and owner != requested_owner:
            _reject(
                repo,
                intent.intent_id,
                f"position belongs to policy {owner[0]}@{owner[1]}",
            )
            rejected += 1
            continue

        qty = intent.qty
        entry_price = (
            float(intent.limit_price)
            if intent.order_style == OrderStyle.LIMIT and intent.limit_price is not None
            else quote.last
        )
        if intent.side == Side.BUY:
            capital_share = repo.get_policy_capital_share(
                intent.policy_id,
                intent.policy_version,
            )
            max_qty = max_qty_for_buy(
                portfolio_value=portfolio.portfolio_value,
                cash=portfolio.cash,
                entry_price=entry_price,
                one_trade_cap=settings.one_trade_cap,
                hard_dd=settings.hard_dd,
                capital_share=capital_share,
            )
            if max_qty <= 0:
                _reject(repo, intent.intent_id, "BUY size limit is zero")
                rejected += 1
                continue
            if qty > max_qty:
                qty = max_qty
                note = f"qty clamped from {intent.qty} to {qty}"
                repo.update_pending_intent_qty(intent.intent_id, qty, note)

        request = PlaceOrderRequest(
            symbol=intent.symbol,
            side=intent.side,
            qty=qty,
            order_style=intent.order_style,
            limit_price=intent.limit_price,
            reason_code=intent.reason_code,
            intent_id=intent.intent_id,
        )
        try:
            result = broker.place(request)
        except TransientBrokerError as exc:
            repo.update_pending_intent_note(intent.intent_id, f"deferred: {exc}")
            deferred += 1
            continue
        except FatalBrokerError as exc:
            _reject(repo, intent.intent_id, str(exc))
            rejected += 1
            continue
        except BrokerError as exc:
            repo.update_pending_intent_note(intent.intent_id, f"broker error: {exc}")
            deferred += 1
            continue

        order_id = repo.record_submission(
            intent_id=intent.intent_id,
            broker_order_id=result.broker_order_id,
            symbol=intent.symbol,
            side=intent.side,
            qty=qty,
            px=entry_price,
            note=result.note,
        )
        submitted += 1
        if result.status == IntentStatus.REJECTED:
            repo.record_order_terminal(
                order_id,
                intent.intent_id,
                IntentStatus.REJECTED,
                result.note,
            )
            rejected += 1
    return DrainResult(submitted=submitted, rejected=rejected, deferred=deferred)


def poll_inflight_orders(
    repo: LedgerRepository,
    broker: BrokerPort,
) -> PollResult:
    """submitted Order を poll し、新規 Fill または terminal state を保存する。"""
    filled = terminal = deferred = 0
    for order in repo.list_inflight_orders():
        try:
            status = broker.poll_order(str(order["broker_order_id"]))
        except BrokerError as exc:
            repo.insert_market_flag(
                "order_poll_failed",
                severity="warning",
                symbol=order["symbol"],
                payload_json=json.dumps(
                    {
                        "broker_order_id": order["broker_order_id"],
                        "error": str(exc),
                    },
                    sort_keys=True,
                ),
            )
            deferred += 1
            continue

        previous_qty, previous_notional = repo.get_fill_totals(str(order["intent_id"]))
        delta_qty = status.filled_qty - previous_qty
        if delta_qty < 0:
            repo.insert_market_flag(
                "order_fill_regression",
                severity="error",
                symbol=order["symbol"],
                payload_json=json.dumps(
                    {
                        "broker_order_id": status.broker_order_id,
                        "ledger_qty": previous_qty,
                        "broker_qty": status.filled_qty,
                    },
                    sort_keys=True,
                ),
            )
            deferred += 1
            continue
        if delta_qty > 0:
            if status.avg_px is None or status.avg_px <= 0:
                repo.insert_market_flag(
                    "order_fill_price_missing",
                    severity="error",
                    symbol=order["symbol"],
                    payload_json=json.dumps(
                        {"broker_order_id": status.broker_order_id},
                        sort_keys=True,
                    ),
                )
                deferred += 1
                continue
            delta_notional = status.avg_px * status.filled_qty - previous_notional
            repo.record_fill(
                int(order["id"]),
                delta_qty,
                delta_notional / delta_qty,
            )
            filled += 1

        if status.status in {
            IntentStatus.REJECTED,
            IntentStatus.CANCELLED,
            IntentStatus.EXPIRED,
        }:
            repo.record_order_terminal(
                int(order["id"]),
                str(order["intent_id"]),
                status.status,
                status.note,
            )
            terminal += 1
        elif status.status not in {
            IntentStatus.SUBMITTED,
            "partially_filled",
            IntentStatus.FILLED,
        }:
            repo.insert_market_flag(
                "order_status_unknown",
                severity="warning",
                symbol=order["symbol"],
                payload_json=json.dumps(
                    {
                        "broker_order_id": status.broker_order_id,
                        "status": status.status,
                    },
                    sort_keys=True,
                ),
            )
            deferred += 1
    return PollResult(filled=filled, terminal=terminal, deferred=deferred)
