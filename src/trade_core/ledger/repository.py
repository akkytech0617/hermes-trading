"""Typed repository API for the trade-core SQLite ledger.

All components (Runtime, Policy, Research, Improve, Human CLI) interact
with the database exclusively through this interface (D3: Ledger = sole contract).
"""

from __future__ import annotations

import sqlite3
from typing import Any

from trade_core.domain.intent import IntentStatus, OrderStyle, P3_BUY, Side
from trade_core.ledger.db import get_connection

# ── Intent status state machine (uses domain constants as single source) ────

_TERMINAL_STATUSES = frozenset({
    IntentStatus.FILLED,
    IntentStatus.REJECTED,
    IntentStatus.CANCELLED,
    IntentStatus.EXPIRED,
})

_TRANSITIONS: dict[str, frozenset[str]] = {
    IntentStatus.PENDING: frozenset({IntentStatus.SUBMITTED, IntentStatus.CANCELLED}),
    IntentStatus.SUBMITTED: frozenset({
        IntentStatus.FILLED,
        IntentStatus.REJECTED,
        IntentStatus.CANCELLED,
        IntentStatus.EXPIRED,
    }),
}


class LedgerRepository:
    """Typed CRUD interface over the SQLite ledger."""

    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        self._conn = conn or get_connection()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    # ── Policies ─────────────────────────────────────────────────────────────

    def upsert_policy(
        self,
        policy_id: str,
        version: int,
        status: str,
        hypothesis: str = "",
        params_json: str = "{}",
        capital_share: float = 0.0,
        parent_version: int | None = None,
    ) -> None:
        self._conn.execute(
            """INSERT INTO policies (policy_id, version, status, hypothesis,
                  params_json, capital_share, parent_version)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(policy_id, version) DO UPDATE SET
                  status=excluded.status,
                  hypothesis=excluded.hypothesis,
                  params_json=excluded.params_json,
                  capital_share=excluded.capital_share,
                  parent_version=excluded.parent_version,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
            (policy_id, version, status, hypothesis, params_json,
             capital_share, parent_version),
        )

    def list_active_policies(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM policies WHERE status = 'active' ORDER BY policy_id, version"
        ).fetchall()

    # ── Universe ─────────────────────────────────────────────────────────────

    def upsert_universe_symbol(
        self,
        symbol: str,
        kind: str = "stock",
        status: str = "active",
        reason: str = "",
        added_by: str = "",
        protected: int = 0,
    ) -> None:
        self._conn.execute(
            """INSERT INTO universe (symbol, kind, status, reason, added_by, protected)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(symbol) DO UPDATE SET
                  kind=excluded.kind, status=excluded.status,
                  reason=excluded.reason, added_by=excluded.added_by,
                  protected=excluded.protected,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
            (symbol, kind, status, reason, added_by, protected),
        )

    def list_active_universe(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM universe WHERE status = 'active' ORDER BY symbol"
        ).fetchall()

    # ── Observations ─────────────────────────────────────────────────────────

    def insert_observation(
        self,
        trade_date: str,
        payload_json: str = "{}",
        source_run_id: str = "",
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO observations (trade_date, payload_json, source_run_id)
               VALUES (?, ?, ?)""",
            (trade_date, payload_json, source_run_id),
        )
        return cur.lastrowid  # type: ignore[return-value]

    # ── Market Flags ─────────────────────────────────────────────────────────

    def insert_market_flag(
        self,
        kind: str,
        severity: str = "info",
        symbol: str | None = None,
        payload_json: str = "{}",
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO market_flags (kind, severity, symbol, payload_json)
               VALUES (?, ?, ?, ?)""",
            (kind, severity, symbol, payload_json),
        )
        return cur.lastrowid  # type: ignore[return-value]

    # ── Intents ──────────────────────────────────────────────────────────────

    def insert_intent(
        self,
        intent_id: str,
        trade_date: str,
        symbol: str,
        side: str,
        qty: float,
        priority: int = P3_BUY,
        status: str = IntentStatus.PENDING,
        order_style: str = OrderStyle.LIMIT,
        limit_price: float | None = None,
        reason_code: str = "",
        reason_text: str = "",
        policy_id: str | None = None,
        policy_version: int | None = None,
    ) -> None:
        self._conn.execute(
            """INSERT INTO intents (intent_id, trade_date, symbol, side, qty,
                  priority, status, order_style, limit_price, reason_code,
                  reason_text, policy_id, policy_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (intent_id, trade_date, symbol, side, qty, priority, status,
             order_style, limit_price, reason_code, reason_text,
             policy_id, policy_version),
        )

    def list_pending_intents(self) -> list[sqlite3.Row]:
        """Return pending intents ordered by priority (P0 first), then ts."""
        return self._conn.execute(
            """SELECT * FROM intents WHERE status = ?
               ORDER BY priority ASC, ts ASC""",
            (IntentStatus.PENDING,),
        ).fetchall()

    def update_intent_status(
        self,
        intent_id: str,
        new_status: str,
        broker_order_id: str | None = None,
        result_note: str | None = None,
    ) -> None:
        """Transition an intent to a new status.

        Raises ValueError if the transition is not allowed by the state machine.
        """
        row = self._conn.execute(
            "SELECT status FROM intents WHERE intent_id = ?", (intent_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Intent not found: {intent_id}")

        current = row["status"]
        if current in _TERMINAL_STATUSES:
            raise ValueError(
                f"Intent {intent_id} is in terminal status '{current}', "
                f"cannot transition to '{new_status}'"
            )

        allowed = _TRANSITIONS.get(current, frozenset())
        if new_status not in allowed:
            raise ValueError(
                f"Invalid intent transition: {current} -> {new_status} "
                f"(intent_id={intent_id})"
            )

        parts = ["status = ?", "updated_at = strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')"]
        params: list[Any] = [new_status]
        if broker_order_id is not None:
            parts.append("broker_order_id = ?")
            params.append(broker_order_id)
        if result_note is not None:
            parts.append("result_note = ?")
            params.append(result_note)
        params.append(intent_id)

        self._conn.execute(
            f"UPDATE intents SET {', '.join(parts)} WHERE intent_id = ?",
            params,
        )

    # ── Hold Decisions ───────────────────────────────────────────────────────

    def insert_hold_decision(
        self,
        trade_date: str,
        reason_code: str,
        policy_id: str | None = None,
        context_json: str = "{}",
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO hold_decisions (trade_date, policy_id, reason_code, context_json)
               VALUES (?, ?, ?, ?)""",
            (trade_date, policy_id, reason_code, context_json),
        )
        return cur.lastrowid  # type: ignore[return-value]

    # ── Orders / Fills ───────────────────────────────────────────────────────

    def insert_order(
        self,
        intent_id: str,
        broker_order_id: str | None,
        symbol: str,
        side: str,
        qty: float,
        px: float | None,
        status: str = "submitted",
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO orders (intent_id, broker_order_id, symbol, side, qty, px, status)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (intent_id, broker_order_id, symbol, side, qty, px, status),
        )
        return cur.lastrowid  # type: ignore[return-value]

    def insert_fill(
        self,
        order_id: int,
        qty: float,
        px: float,
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO fills (order_id, qty, px) VALUES (?, ?, ?)",
            (order_id, qty, px),
        )
        return cur.lastrowid  # type: ignore[return-value]

    def apply_fill_to_position(
        self,
        symbol: str,
        side: str,
        qty: float,
        px: float,
        policy_id: str | None = None,
    ) -> None:
        """Update the positions table after a fill.

        BUY:  open or increase position, recalculate weighted avg_cost.
        SELL: reduce qty; close position (status=closed) when qty reaches 0.
        """
        row = self._conn.execute(
            "SELECT qty, avg_cost, status FROM positions WHERE symbol = ?", (symbol,)
        ).fetchone()

        if side.upper() == Side.BUY:
            if row is None or row["status"] == "closed":
                self._conn.execute(
                    """INSERT INTO positions (symbol, qty, avg_cost, policy_id, status)
                       VALUES (?, ?, ?, ?, 'open')
                       ON CONFLICT(symbol) DO UPDATE SET
                          qty=excluded.qty, avg_cost=excluded.avg_cost,
                          policy_id=excluded.policy_id, status='open',
                          opened_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
                    (symbol, qty, px, policy_id),
                )
            else:
                old_qty = row["qty"]
                new_qty = old_qty + qty
                new_avg = (old_qty * row["avg_cost"] + qty * px) / new_qty
                self._conn.execute(
                    """UPDATE positions SET qty=?, avg_cost=? WHERE symbol=?""",
                    (new_qty, new_avg, symbol),
                )
        elif side.upper() == Side.SELL:
            if row is None or row["qty"] <= 0:
                raise ValueError(
                    f"Cannot SELL {symbol}: no open position"
                )
            new_qty = row["qty"] - qty
            if new_qty < 0:
                raise ValueError(
                    f"Oversell: position {symbol} qty={row['qty']}, "
                    f"SELL qty={qty} would result in negative"
                )
            if new_qty == 0:
                self._conn.execute(
                    """UPDATE positions SET qty=0, status='closed' WHERE symbol=?""",
                    (symbol,),
                )
            else:
                self._conn.execute(
                    "UPDATE positions SET qty=? WHERE symbol=?",
                    (new_qty, symbol),
                )
        else:
            raise ValueError(f"Unknown side: {side}")

    # ── Positions ────────────────────────────────────────────────────────────

    def get_open_positions(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM positions WHERE status = 'open' ORDER BY symbol"
        ).fetchall()

    # ── Improvements ─────────────────────────────────────────────────────────

    def insert_improvement(
        self,
        analysis: str = "",
        changes_json: str = "{}",
        change_class: str = "safe",
        apply_status: str = "pending",
        no_change: int = 0,
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO improvements (analysis, changes_json, change_class,
                  apply_status, no_change)
               VALUES (?, ?, ?, ?, ?)""",
            (analysis, changes_json, change_class, apply_status, no_change),
        )
        return cur.lastrowid  # type: ignore[return-value]

    # ── Runtime State ────────────────────────────────────────────────────────

    def set_runtime_state(self, key: str, value_json: str) -> None:
        self._conn.execute(
            """INSERT INTO runtime_state (key, value_json) VALUES (?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json""",
            (key, value_json),
        )

    def get_runtime_state(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value_json FROM runtime_state WHERE key = ?", (key,)
        ).fetchone()
        return row["value_json"] if row else None

    # ── Loop Runs ────────────────────────────────────────────────────────────

    def start_loop_run(self, trade_date: str) -> int:
        cur = self._conn.execute(
            "INSERT INTO loop_runs (trade_date) VALUES (?)", (trade_date,)
        )
        return cur.lastrowid  # type: ignore[return-value]

    def complete_loop_step(
        self,
        run_id: int,
        step: str,
        ok: bool = True,
        notes: str = "",
    ) -> None:
        valid_steps = {"research_ok", "decide_ok", "act_ok",
                       "measure_ok", "improve_ok"}
        if step not in valid_steps:
            raise ValueError(
                f"Invalid step '{step}'. Must be one of {valid_steps}"
            )
        val = 1 if ok else 0
        self._conn.execute(
            f"UPDATE loop_runs SET {step}=? WHERE id=?", (val, run_id)
        )
        if notes:
            self._conn.execute(
                "UPDATE loop_runs SET notes = notes || ? WHERE id=?",
                (f"\n{step}: {notes}", run_id),
            )
