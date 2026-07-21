"""Broker と Ledger の Position 差異検出。"""

from __future__ import annotations

import json

from trade_core.broker import BrokerPosition
from trade_core.ledger.repository import LedgerRepository


def reconcile_positions(
    repo: LedgerRepository,
    broker_positions: list[BrokerPosition],
    avg_cost_tolerance: float = 0.01,
) -> set[str]:
    """Position 差異を記録し、BUY を止める銘柄集合を返す。"""
    ledger = {
        str(row["symbol"]): {
            "qty": int(row["qty"]),
            "avg_cost": float(row["avg_cost"]),
        }
        for row in repo.get_open_positions()
    }
    broker = {
        position.symbol: {
            "qty": position.qty,
            "avg_cost": position.avg_cost,
        }
        for position in broker_positions
        if position.qty > 0
    }
    details: list[dict[str, object]] = []
    for symbol in sorted(set(ledger) | set(broker)):
        ledger_position = ledger.get(symbol)
        broker_position = broker.get(symbol)
        quantity_differs = (
            ledger_position is None
            or broker_position is None
            or ledger_position["qty"] != broker_position["qty"]
        )
        cost_differs = (
            ledger_position is not None
            and broker_position is not None
            and abs(
                float(ledger_position["avg_cost"]) - float(broker_position["avg_cost"])
            )
            > avg_cost_tolerance
        )
        if quantity_differs or cost_differs:
            details.append(
                {
                    "symbol": symbol,
                    "ledger": ledger_position,
                    "broker": broker_position,
                }
            )

    payload = json.dumps(
        {
            "symbols": [detail["symbol"] for detail in details],
            "details": details,
        },
        sort_keys=True,
    )
    previous = repo.get_runtime_state("reconcile_drift")
    if payload != previous:
        if details:
            repo.insert_market_flag(
                "reconcile_drift",
                severity="error",
                payload_json=payload,
            )
        elif previous:
            repo.insert_market_flag(
                "reconcile_restored",
                severity="info",
                payload_json=payload,
            )
        repo.set_runtime_state("reconcile_drift", payload)
    return {str(detail["symbol"]) for detail in details}
