"""trade-core SQLite ledger 向けの型付きリポジトリ API。

全コンポーネント（Runtime、Policy、Research、Improve、Human CLI）は、
データベースとのやり取りをこのインターフェースのみを通じて行う（D3: Ledger = 唯一の契約）。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from trade_core.domain.intent import P3_BUY, IntentStatus, OrderStyle, Side
from trade_core.domain.symbols import normalize_symbol
from trade_core.ledger.db import get_connection

# apply_safe_improvement / rollback_improvement が返す status を型として公開する
ApplyImproveStatus = str
APPLY_APPLIED = "applied"
APPLY_SKIPPED_NON_SAFE = "skipped_non_safe"
APPLY_SKIPPED_NOT_PENDING = "skipped_not_pending"
APPLY_SKIPPED_NOT_APPLIED = "skipped_not_applied"
APPLY_SKIPPED_NO_TARGET = "skipped_no_target"
APPLY_NOOP = "noop"
APPLY_ROLLED_BACK = "rolled_back"

# ── インテント状態ステートマシン（ドメイン定数を唯一の情報源として使用） ────

_TERMINAL_STATUSES = frozenset(
    {
        IntentStatus.FILLED,
        IntentStatus.REJECTED,
        IntentStatus.CANCELLED,
        IntentStatus.EXPIRED,
    }
)

_TRANSITIONS: dict[str, frozenset[str]] = {
    IntentStatus.PENDING: frozenset(
        {
            IntentStatus.SUBMITTED,
            IntentStatus.REJECTED,
            IntentStatus.CANCELLED,
            IntentStatus.EXPIRED,
        }
    ),
    IntentStatus.SUBMITTED: frozenset(
        {
            IntentStatus.FILLED,
            IntentStatus.REJECTED,
            IntentStatus.CANCELLED,
            IntentStatus.EXPIRED,
        }
    ),
}


def _validate_qty(qty: int) -> int:
    """数量が正の整数（bool 除外）であることを検証して返す。"""
    if isinstance(qty, bool) or not isinstance(qty, int):
        raise ValueError(f"qty must be an integer, got {qty!r}")
    if qty <= 0:
        raise ValueError(f"qty must be positive, got {qty}")
    return qty


class LedgerRepository:
    """SQLite ledger 上の型付き CRUD インターフェース。"""

    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        self._conn = conn or get_connection()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    # ── ポリシー ─────────────────────────────────────────────────────────────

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
            (
                policy_id,
                version,
                status,
                hypothesis,
                params_json,
                capital_share,
                parent_version,
            ),
        )

    def list_active_policies(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM policies WHERE status = 'active' ORDER BY policy_id, version"
        ).fetchall()

    def list_policies(self) -> list[sqlite3.Row]:
        """全ポリシーを (policy_id, version) 順で返す。"""
        return self._conn.execute(
            "SELECT * FROM policies ORDER BY policy_id, version"
        ).fetchall()

    def get_policy_capital_share(
        self,
        policy_id: str | None,
        policy_version: int | None,
    ) -> float:
        if policy_id is None:
            return 1.0
        row = self._conn.execute(
            """SELECT capital_share FROM policies
               WHERE policy_id=? AND version=?""",
            (policy_id, policy_version),
        ).fetchone()
        return float(row["capital_share"]) if row is not None else 1.0

    # ── 対象銘柄 ─────────────────────────────────────────────────────────────

    def upsert_universe_symbol(
        self,
        symbol: str,
        kind: str = "stock",
        status: str = "active",
        reason: str = "",
        added_by: str = "",
        protected: int = 0,
    ) -> None:
        sym = normalize_symbol(symbol)
        self._conn.execute(
            """INSERT INTO universe (symbol, kind, status, reason, added_by, protected)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(symbol) DO UPDATE SET
                  kind=excluded.kind, status=excluded.status,
                  reason=excluded.reason, added_by=excluded.added_by,
                  protected=excluded.protected,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
            (sym, kind, status, reason, added_by, protected),
        )

    def list_active_universe(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM universe WHERE status = 'active' ORDER BY symbol"
        ).fetchall()

    def list_universe(self) -> list[sqlite3.Row]:
        """全ユニバース銘柄を symbol 順で返す。"""
        return self._conn.execute("SELECT * FROM universe ORDER BY symbol").fetchall()

    # ── 観測データ ─────────────────────────────────────────────────────────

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

    # ── Runtime 市場スナップショット ────────────────────────────────────────

    def insert_market_snapshots(
        self,
        cycle_id: str,
        trade_date: str,
        snapshots: list[tuple[str, float, bool]],
        source: str = "broker",
    ) -> None:
        """Runtime の価格スナップショットを Research observation と分離して保存する。"""
        rows = [
            (
                cycle_id,
                trade_date,
                normalize_symbol(symbol),
                float(last),
                int(invalid),
                source,
            )
            for symbol, last, invalid in snapshots
        ]
        self._conn.executemany(
            """INSERT INTO market_snapshots
                  (cycle_id, trade_date, symbol, last, invalid, source)
               VALUES (?, ?, ?, ?, ?, ?)""",
            rows,
        )

    # ── 市場フラグ ─────────────────────────────────────────────────────────

    def insert_market_flag(
        self,
        kind: str,
        severity: str = "info",
        symbol: str | None = None,
        payload_json: str = "{}",
    ) -> int:
        sym = normalize_symbol(symbol) if symbol is not None else None
        cur = self._conn.execute(
            """INSERT INTO market_flags (kind, severity, symbol, payload_json)
               VALUES (?, ?, ?, ?)""",
            (kind, severity, sym, payload_json),
        )
        return cur.lastrowid  # type: ignore[return-value]

    # ── インテント ──────────────────────────────────────────────────────────────

    def insert_intent(
        self,
        intent_id: str,
        trade_date: str,
        symbol: str,
        side: str,
        qty: int,
        priority: int = P3_BUY,
        order_style: str = OrderStyle.LIMIT,
        limit_price: float | None = None,
        reason_code: str = "",
        reason_text: str = "",
        policy_id: str | None = None,
        policy_version: int | None = None,
    ) -> None:
        """新規インテントを必ず ``pending`` 状態で挿入する。

        status は引数で指定できず、常に ``pending`` で作成される。
        以後の状態遷移は :meth:`update_intent_status` または
        :meth:`record_fill` を通じて行うこと。
        """
        sym = normalize_symbol(symbol)
        q = _validate_qty(qty)
        self._conn.execute(
            """INSERT INTO intents (intent_id, trade_date, symbol, side, qty,
                  priority, status, order_style, limit_price, reason_code,
                  reason_text, policy_id, policy_version)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)""",
            (
                intent_id,
                trade_date,
                sym,
                side,
                q,
                priority,
                order_style,
                limit_price,
                reason_code,
                reason_text,
                policy_id,
                policy_version,
            ),
        )

    def list_pending_intents(self) -> list[sqlite3.Row]:
        """優先度（P0 優先）、次に ts 順でソートした保留中インテントを返す。"""
        return self._conn.execute(
            """SELECT * FROM intents WHERE status = ?
               ORDER BY priority ASC, ts ASC""",
            (IntentStatus.PENDING,),
        ).fetchall()

    def update_pending_intent_qty(
        self,
        intent_id: str,
        qty: int,
        result_note: str,
    ) -> None:
        """pending BUY の数量を Safety clamp 後の値へ更新する。"""
        q = _validate_qty(qty)
        cur = self._conn.execute(
            """UPDATE intents SET qty=?, result_note=?,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
               WHERE intent_id=? AND status=?""",
            (q, result_note, intent_id, IntentStatus.PENDING),
        )
        if cur.rowcount != 1:
            raise ValueError(f"Pending intent not found: {intent_id}")

    def has_active_sell_intent(self, symbol: str) -> bool:
        sym = normalize_symbol(symbol)
        row = self._conn.execute(
            """SELECT 1 FROM intents
               WHERE symbol=? AND side=? AND status IN (?, ?)
               LIMIT 1""",
            (
                sym,
                Side.SELL,
                IntentStatus.PENDING,
                IntentStatus.SUBMITTED,
            ),
        ).fetchone()
        return row is not None

    def list_submitted_buy_symbols(self) -> set[str]:
        rows = self._conn.execute(
            """SELECT DISTINCT symbol FROM intents
               WHERE side=? AND status=?""",
            (Side.BUY, IntentStatus.SUBMITTED),
        ).fetchall()
        return {str(row["symbol"]) for row in rows}

    def get_symbol_owner(
        self,
        symbol: str,
        exclude_intent_id: str | None = None,
    ) -> tuple[str | None, int | None] | None:
        """Position または先行 submitted BUY の Policy 所有者を返す。"""
        sym = normalize_symbol(symbol)
        row = self._conn.execute(
            """SELECT policy_id, policy_version FROM positions
               WHERE symbol=? AND status='open'""",
            (sym,),
        ).fetchone()
        if row is None:
            row = self._conn.execute(
                """SELECT policy_id, policy_version FROM intents
                   WHERE symbol=? AND side=? AND status=?
                     AND (? IS NULL OR intent_id<>?)
                   ORDER BY ts, intent_id LIMIT 1""",
                (
                    sym,
                    Side.BUY,
                    IntentStatus.SUBMITTED,
                    exclude_intent_id,
                    exclude_intent_id,
                ),
            ).fetchone()
        if row is None:
            return None
        return row["policy_id"], row["policy_version"]

    def update_pending_intent_note(self, intent_id: str, result_note: str) -> None:
        cur = self._conn.execute(
            """UPDATE intents SET result_note=?,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
               WHERE intent_id=? AND status=?""",
            (result_note, intent_id, IntentStatus.PENDING),
        )
        if cur.rowcount != 1:
            raise ValueError(f"Pending intent not found: {intent_id}")

    def update_intent_status(
        self,
        intent_id: str,
        new_status: str,
        broker_order_id: str | None = None,
        result_note: str | None = None,
    ) -> None:
        """インテントを新しい状態に遷移する。

        ステートマシンで許可されていない遷移の場合は ValueError を発生させる。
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

        parts = [
            "status = ?",
            "updated_at = strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')",
        ]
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

    # ── 保留判定 ───────────────────────────────────────────────────────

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

    # ── 注文・約定 ───────────────────────────────────────────────────────

    def insert_order(
        self,
        intent_id: str,
        broker_order_id: str | None,
        symbol: str,
        side: str,
        qty: int,
        px: float | None,
        status: str = "submitted",
    ) -> int:
        sym = normalize_symbol(symbol)
        q = _validate_qty(qty)
        cur = self._conn.execute(
            """INSERT INTO orders (intent_id, broker_order_id, symbol, side, qty, px, status)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (intent_id, broker_order_id, sym, side, q, px, status),
        )
        return cur.lastrowid  # type: ignore[return-value]

    def record_submission(
        self,
        intent_id: str,
        broker_order_id: str,
        symbol: str,
        side: str,
        qty: int,
        px: float | None,
        note: str = "",
    ) -> int:
        """Broker submit 後の Order 作成と Intent 遷移を原子的に保存する。"""
        sym = normalize_symbol(symbol)
        q = _validate_qty(qty)
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT status, result_note FROM intents WHERE intent_id=?",
                (intent_id,),
            ).fetchone()
            if row is None or row["status"] != IntentStatus.PENDING:
                raise ValueError(f"Intent is not pending: {intent_id}")
            result_note = str(row["result_note"] or "")
            if note:
                result_note = f"{result_note}; {note}".strip("; ")
            cur = self._conn.execute(
                """INSERT INTO orders
                      (intent_id, broker_order_id, symbol, side, qty, px, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'submitted')""",
                (intent_id, broker_order_id, sym, side, q, px),
            )
            self._conn.execute(
                """UPDATE intents SET status=?, broker_order_id=?, result_note=?,
                      updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
                   WHERE intent_id=?""",
                (
                    IntentStatus.SUBMITTED,
                    broker_order_id,
                    result_note or None,
                    intent_id,
                ),
            )
            self._conn.execute("COMMIT")
            return cur.lastrowid  # type: ignore[return-value]
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def list_inflight_orders(self) -> list[sqlite3.Row]:
        """terminal でない Order と submitted Intent を poll 用に返す。"""
        return self._conn.execute(
            """SELECT o.*, i.status AS intent_status
               FROM orders o
               JOIN intents i ON i.intent_id=o.intent_id
               WHERE i.status=? AND o.status IN ('submitted', 'partially_filled')
               ORDER BY o.id""",
            (IntentStatus.SUBMITTED,),
        ).fetchall()

    def get_fill_totals(self, intent_id: str) -> tuple[int, float]:
        """Intent の累積約定数量と約定代金を返す。"""
        row = self._conn.execute(
            """SELECT COALESCE(SUM(f.qty), 0) AS qty,
                      COALESCE(SUM(f.qty * f.px), 0.0) AS notional
               FROM fills f
               JOIN orders o ON o.id=f.order_id
               WHERE o.intent_id=?""",
            (intent_id,),
        ).fetchone()
        return int(row["qty"]), float(row["notional"])

    def record_order_terminal(
        self,
        order_id: int,
        intent_id: str,
        status: str,
        note: str = "",
    ) -> None:
        """非約定 terminal state を Order と Intent に原子的に反映する。"""
        if status not in {
            IntentStatus.REJECTED,
            IntentStatus.CANCELLED,
            IntentStatus.EXPIRED,
        }:
            raise ValueError(f"Invalid terminal status: {status}")
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT status FROM intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None or row["status"] != IntentStatus.SUBMITTED:
                raise ValueError(f"Intent is not submitted: {intent_id}")
            self._conn.execute(
                "UPDATE orders SET status=? WHERE id=?",
                (status, order_id),
            )
            self._conn.execute(
                """UPDATE intents SET status=?, result_note=?,
                      updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
                   WHERE intent_id=?""",
                (status, note or None, intent_id),
            )
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def insert_fill(
        self,
        order_id: int,
        qty: int,
        px: float,
    ) -> int:
        q = _validate_qty(qty)
        cur = self._conn.execute(
            "INSERT INTO fills (order_id, qty, px) VALUES (?, ?, ?)",
            (order_id, q, px),
        )
        return cur.lastrowid  # type: ignore[return-value]

    def apply_fill_to_position(
        self,
        symbol: str,
        side: str,
        qty: int,
        px: float,
        policy_id: str | None = None,
        policy_version: int | None = None,
    ) -> None:
        """約定後に positions テーブルを更新する。

        BUY: 新規または増加建玉を作り、加重平均 avg_cost を再計算する。
        SELL: 数量を減らし、数量が 0 になったら建玉を close（status=closed）する。
        """
        sym = normalize_symbol(symbol)
        q = _validate_qty(qty)
        self._apply_fill_to_position_tx(
            sym,
            side,
            q,
            px,
            policy_id,
            policy_version,
        )

    def update_order_status(
        self,
        order_id: int,
        new_status: str,
        broker_order_id: str | None = None,
    ) -> None:
        """注文の状態を更新する。

        order status は監査・情報目的。取引の状態機械は intent 側で管理する。
        """
        row = self._conn.execute(
            "SELECT id FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Order not found: {order_id}")

        parts = ["status = ?"]
        params: list[Any] = [new_status]
        if broker_order_id is not None:
            parts.append("broker_order_id = ?")
            params.append(broker_order_id)
        params.append(order_id)
        self._conn.execute(
            f"UPDATE orders SET {', '.join(parts)} WHERE id = ?",
            params,
        )

    def get_fill_progress(self, intent_id: str) -> tuple[int, int]:
        """(約定済み数量, 注文数量) を返す。部分約定の進捗確認用。

        Returns
        -------
        tuple[int, int]
            (累積約定数量, intent.qty)。部分約定中は約定数 < 注文数。
        """
        row = self._conn.execute(
            "SELECT qty FROM intents WHERE intent_id = ?", (intent_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Intent not found: {intent_id}")
        return self._sum_filled_qty(intent_id), int(row["qty"])

    def _sum_filled_qty(self, intent_id: str) -> int:
        """指定 intent の累積約定数量を返す。"""
        total = self._conn.execute(
            "SELECT COALESCE(SUM(f.qty), 0) FROM fills f "
            "JOIN orders o ON f.order_id = o.id "
            "WHERE o.intent_id = ?",
            (intent_id,),
        ).fetchone()[0]
        return int(total)

    def record_fill(
        self,
        order_id: int,
        fill_qty: int,
        fill_px: float,
    ) -> str:
        """約定を記録し、関連する全状態を原子的に更新する。

        単一トランザクション内で以下を実行する:

        1. fills テーブルに約定行を挿入
        2. positions テーブルの建玉を更新
        3. orders テーブルの状態を更新
        4. 累積約定数が intent.qty に達した場合、intent を filled に遷移

        Parameters
        ----------
        order_id:
            約定対象の注文ID。
        fill_qty:
            今回の約定数量（正の整数）。
        fill_px:
            約定価格。

        Returns
        -------
        str
            intent の遷移後状態（``'submitted'`` または ``'filled'``）。

        Raises
        ------
        ValueError
            order が存在しない、紐づく intent が submitted 以外、
            累積約定数が intent.qty を超える（overfill）、
            SELL で建玉不足（oversell）の場合。
        sqlite3.Error
            DB操作失敗時（トランザクション全体が rollback される）。
        """
        q = _validate_qty(fill_qty)

        order = self._conn.execute(
            "SELECT id, intent_id, symbol, side FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        if order is None:
            raise ValueError(f"Order not found: {order_id}")

        intent = self._conn.execute(
            "SELECT intent_id, symbol, side, qty, policy_id, policy_version, status, "
            "trade_date, reason_code "
            "FROM intents WHERE intent_id = ?",
            (order["intent_id"],),
        ).fetchone()
        if intent is None:
            raise ValueError(
                f"Intent not found for order {order_id}: {order['intent_id']}"
            )

        if intent["status"] != IntentStatus.SUBMITTED:
            raise ValueError(
                f"Intent {intent['intent_id']} status is "
                f"'{intent['status']}', must be 'submitted' to record fill"
            )

        try:
            self._conn.execute("BEGIN IMMEDIATE")

            # トランザクション内で intent status と累積約定数を再検証
            current_status = self._conn.execute(
                "SELECT status FROM intents WHERE intent_id = ?",
                (intent["intent_id"],),
            ).fetchone()["status"]
            if current_status != IntentStatus.SUBMITTED:
                raise ValueError(
                    f"Intent {intent['intent_id']} status changed to "
                    f"'{current_status}' before fill recorded"
                )

            prev_filled = self._sum_filled_qty(intent["intent_id"])
            new_total = prev_filled + q
            if new_total > int(intent["qty"]):
                raise ValueError(
                    f"Overfill: intent {intent['intent_id']} qty={intent['qty']}, "
                    f"already filled={prev_filled}, new fill qty={q} "
                    f"would total {new_total}"
                )

            # 1. fills 行挿入
            self._conn.execute(
                "INSERT INTO fills (order_id, qty, px) VALUES (?, ?, ?)",
                (order_id, q, fill_px),
            )

            # 2. positions 更新（apply_fill_to_position のロジックを inline）
            self._apply_fill_to_position_tx(
                intent["symbol"],
                intent["side"],
                q,
                fill_px,
                intent["policy_id"],
                intent["policy_version"],
            )

            # 3. order status 更新
            if new_total >= int(intent["qty"]):
                order_status = "filled"
            else:
                order_status = "partially_filled"
            self._conn.execute(
                "UPDATE orders SET status=? WHERE id=?",
                (order_status, order_id),
            )

            # 4. intent status 遷移（完全約定時のみ）
            if new_total >= int(intent["qty"]):
                self._conn.execute(
                    "UPDATE intents SET status=?, "
                    "updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours') "
                    "WHERE intent_id=?",
                    (IntentStatus.FILLED, intent["intent_id"]),
                )
                result_status = IntentStatus.FILLED
            else:
                result_status = IntentStatus.SUBMITTED

            # 5. SELL でポジションが closed に遷移した瞬間、trades 行を作る
            if result_status == IntentStatus.FILLED and intent["side"] == Side.SELL:
                pos_row = self._conn.execute(
                    "SELECT qty, status FROM positions WHERE symbol=?",
                    (intent["symbol"],),
                ).fetchone()
                if pos_row is not None and pos_row["status"] == "closed":
                    self._record_trade_on_sell_close_tx(
                        close_intent_id=str(intent["intent_id"]),
                        close_symbol=str(intent["symbol"]),
                        close_policy_id=intent["policy_id"],
                        close_policy_version=intent["policy_version"],
                        close_trade_date=str(intent["trade_date"]),
                        exit_reason=str(intent["reason_code"] or ""),
                    )

            self._conn.execute("COMMIT")
            return result_status
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def _apply_fill_to_position_tx(
        self,
        symbol: str,
        side: str,
        qty: int,
        px: float,
        policy_id: str | None,
        policy_version: int | None,
    ) -> None:
        """トランザクション内で positions を更新する（record_fill 用内部メソッド）。

        呼び出し元が既に BEGIN している前提。normalize_symbol と _validate_qty は
        呼び出し元で実施済みを想定。
        """
        row = self._conn.execute(
            """SELECT qty, avg_cost, policy_id, policy_version, status
               FROM positions WHERE symbol = ?""",
            (symbol,),
        ).fetchone()

        if side.upper() == Side.BUY:
            if row is None or row["status"] == "closed":
                self._conn.execute(
                    """INSERT INTO positions
                          (symbol, qty, avg_cost, policy_id, policy_version, status)
                       VALUES (?, ?, ?, ?, ?, 'open')
                       ON CONFLICT(symbol) DO UPDATE SET
                          qty=excluded.qty, avg_cost=excluded.avg_cost,
                          policy_id=excluded.policy_id,
                          policy_version=excluded.policy_version, status='open',
                          opened_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
                    (symbol, qty, px, policy_id, policy_version),
                )
            else:
                if (
                    row["policy_id"],
                    row["policy_version"],
                ) != (policy_id, policy_version):
                    raise ValueError(
                        f"Position {symbol} belongs to policy "
                        f"{row['policy_id']}@{row['policy_version']}, "
                        f"not {policy_id}@{policy_version}"
                    )
                old_qty = row["qty"]
                new_qty = old_qty + qty
                new_avg = (old_qty * row["avg_cost"] + qty * px) / new_qty
                self._conn.execute(
                    """UPDATE positions SET qty=?, avg_cost=? WHERE symbol=?""",
                    (new_qty, new_avg, symbol),
                )
        elif side.upper() == Side.SELL:
            if row is None or row["qty"] <= 0:
                raise ValueError(f"Cannot SELL {symbol}: no open position")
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

    def _record_trade_on_sell_close_tx(
        self,
        close_intent_id: str,
        close_symbol: str,
        close_policy_id: str | None,
        close_policy_version: int | None,
        close_trade_date: str,
        exit_reason: str,
    ) -> int | None:
        """record_fill のトランザクション内から呼ばれる内部メソッド。

        SELL intent が完全約定し、positions が closed へ遷移した瞬間に
        trades 行を作成する。起点 BUY intent は同 symbol かつ policy
        帰属が一致する最も古い status='filled' の BUY で、まだ trades
        にペアリングされていないものとする。見つからない場合は
        market_flag を残し None を返す（trade は作らない）。
        entry_px は positions.avg_cost (全 BUY fill の加重平均) を優先する。
        """
        _unpaired_filter = (
            "AND intent_id NOT IN ("
            "SELECT intent_id_open FROM trades "
            "WHERE intent_id_open IS NOT NULL)"
        )
        if close_policy_id is None:
            buy_row = self._conn.execute(
                f"""SELECT intent_id, qty, limit_price, ts, trade_date
                   FROM intents
                   WHERE symbol=? AND side='BUY' AND status='filled'
                         AND policy_id IS NULL
                         {_unpaired_filter}
                   ORDER BY ts ASC LIMIT 1""",
                (close_symbol,),
            ).fetchone()
        else:
            buy_row = self._conn.execute(
                f"""SELECT intent_id, qty, limit_price, ts, trade_date
                   FROM intents
                   WHERE symbol=? AND side='BUY' AND status='filled'
                         AND policy_id=? AND policy_version=?
                         {_unpaired_filter}
                   ORDER BY ts ASC LIMIT 1""",
                (close_symbol, close_policy_id, close_policy_version),
            ).fetchone()
        if buy_row is None:
            self._conn.execute(
                """INSERT INTO market_flags (kind, severity, symbol, payload_json)
                   VALUES (?, ?, ?, ?)""",
                (
                    "trade_origin_missing",
                    "warning",
                    close_symbol,
                    json.dumps(
                        {
                            "close_intent_id": close_intent_id,
                            "policy_id": close_policy_id,
                            "policy_version": close_policy_version,
                        },
                        sort_keys=True,
                    ),
                ),
            )
            return None

        # entry_px は positions.avg_cost (全 BUY fill の加重平均) を優先し、
        # fallback で単一 BUY intent の fill 平均を使う
        pos_row = self._conn.execute(
            "SELECT avg_cost, opened_at FROM positions WHERE symbol=?",
            (close_symbol,),
        ).fetchone()
        if pos_row is not None and float(pos_row["avg_cost"]) > 0:
            entry_px = float(pos_row["avg_cost"])
        else:
            # fallback: 起点 BUY intent の fills から加重平均を算出
            fb_row = self._conn.execute(
                """SELECT COALESCE(
                       SUM(f.qty * f.px) / NULLIF(SUM(f.qty), 0), 0
                   ) AS avg_px
               FROM fills f
               JOIN orders o ON o.id = f.order_id
               WHERE o.intent_id=? AND o.side='BUY'""",
                (buy_row["intent_id"],),
            ).fetchone()
            entry_px = float(fb_row["avg_px"]) if fb_row else 0.0

        # クローズ側 fills の加重平均 exit price と実 qty
        close_row = self._conn.execute(
            """SELECT COALESCE(SUM(f.qty * f.px) / NULLIF(SUM(f.qty), 0), 0) AS avg_px,
                      COALESCE(SUM(f.qty), 0) AS filled_qty
               FROM fills f
               JOIN orders o ON o.id = f.order_id
               WHERE o.intent_id=? AND o.side='SELL'""",
            (close_intent_id,),
        ).fetchone()
        if close_row is None or close_row["filled_qty"] == 0:
            return None
        exit_px = float(close_row["avg_px"])
        qty = int(close_row["filled_qty"])

        pnl_abs = (exit_px - entry_px) * qty
        pnl_pct = (exit_px - entry_px) / entry_px * 100.0 if entry_px > 0 else 0.0

        opened_at_iso = pos_row["opened_at"] if pos_row else buy_row["ts"]
        # SQLite は '+09:00' オフセットを正しくパースして UTC epoch を返すため、
        # 追加の -9 hours シフトは不要 (二重補正を避ける)。
        hold_row = self._conn.execute(
            """SELECT CAST(strftime('%s','now') AS INTEGER) -
                      CAST(strftime('%s', ?) AS INTEGER) AS holding_seconds""",
            (str(opened_at_iso),),
        ).fetchone()
        holding_seconds = max(0, int(hold_row["holding_seconds"])) if hold_row else 0

        cur = self._conn.execute(
            """INSERT INTO trades
                  (intent_id_open, intent_id_close, symbol, qty, entry_px, exit_px,
                   pnl_abs, pnl_pct, holding_seconds, exit_reason,
                   policy_id, policy_version, trade_date_open, trade_date_close)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(buy_row["intent_id"]),
                close_intent_id,
                close_symbol,
                qty,
                entry_px,
                exit_px,
                pnl_abs,
                pnl_pct,
                holding_seconds,
                exit_reason,
                close_policy_id,
                close_policy_version,
                str(buy_row["trade_date"]),
                close_trade_date,
            ),
        )
        return int(cur.lastrowid)  # type: ignore[return-value]

    # ── 建玉 ────────────────────────────────────────────────────────────

    def get_open_positions(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM positions WHERE status = 'open' ORDER BY symbol"
        ).fetchall()

    # ── 改善 ─────────────────────────────────────────────────────────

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

    # ── ランタイム状態 ────────────────────────────────────────────────────────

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

    # ── ループ実行 ────────────────────────────────────────────────────────────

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
        valid_steps = {"research_ok", "decide_ok", "act_ok", "measure_ok", "improve_ok"}
        if step not in valid_steps:
            raise ValueError(f"Invalid step '{step}'. Must be one of {valid_steps}")
        val = 1 if ok else 0
        self._conn.execute(f"UPDATE loop_runs SET {step}=? WHERE id=?", (val, run_id))
        if notes:
            self._conn.execute(
                "UPDATE loop_runs SET notes = notes || ? WHERE id=?",
                (f"\n{step}: {notes}", run_id),
            )

    # ── ジョブ実行追跡 ────────────────────────────────────────────────────────

    def start_job_run(self, job_name: str, run_id: str) -> int:
        """ジョブ実行を開始し、job_runs 行の ID を返す。"""
        cur = self._conn.execute(
            "INSERT INTO job_runs (job_name, run_id) VALUES (?, ?)",
            (job_name, run_id),
        )
        return cur.lastrowid  # type: ignore[return-value]

    def finish_job_run(
        self,
        row_id: int,
        status: str,
        error_json: str | None = None,
    ) -> None:
        """job_runs 行を終了状態に遷移する。

        Parameters
        ----------
        row_id:
            job_runs テーブルの主キー ``id``。
        status:
            ``success`` または ``failed``。
        error_json:
            失敗時の詳細情報を含む JSON 文字列。success 時は ``None``。
        """
        if status not in {"success", "failed"}:
            raise ValueError(
                f"Invalid status '{status}'. Must be 'success' or 'failed'"
            )
        row = self._conn.execute(
            "SELECT status FROM job_runs WHERE id=?", (row_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Job run not found: {row_id}")
        if row["status"] != "running":
            raise ValueError(
                f"Job run {row_id} is already finished with status '{row['status']}'"
            )
        self._conn.execute(
            """UPDATE job_runs SET status=?, finished_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'), error_json=?
               WHERE id=?""",
            (status, error_json, row_id),
        )

    def get_job_runs(self, run_id: str) -> list[sqlite3.Row]:
        """外部 run_id に紐づく job_runs 行を開始時刻順に返す。"""
        return self._conn.execute(
            "SELECT * FROM job_runs WHERE run_id=? ORDER BY started_at",
            (run_id,),
        ).fetchall()

    # ── Research 読み取りヘルパー ─────────────────────────────────────────────

    def has_observations(self, trade_date: str) -> bool:
        """指定 trade_date に observations が 1 件以上存在するかを返す。"""
        row = self._conn.execute(
            "SELECT 1 FROM observations WHERE trade_date=? LIMIT 1", (trade_date,)
        ).fetchone()
        return row is not None

    def has_decisions(self, trade_date: str) -> bool:
        """指定 trade_date に intents または hold_decisions が 1 件以上存在するかを返す。"""
        row = self._conn.execute(
            "SELECT 1 FROM intents WHERE trade_date=? LIMIT 1", (trade_date,)
        ).fetchone()
        if row is not None:
            return True
        row = self._conn.execute(
            "SELECT 1 FROM hold_decisions WHERE trade_date=? LIMIT 1", (trade_date,)
        ).fetchone()
        return row is not None

    def list_observations(self, trade_date: str, limit: int = 10) -> list[sqlite3.Row]:
        """指定 trade_date の observations を時系列降順で返す。"""
        return self._conn.execute(
            """SELECT * FROM observations WHERE trade_date=?
               ORDER BY ts DESC, id DESC LIMIT ?""",
            (trade_date, limit),
        ).fetchall()

    def list_recent_market_flags(self, limit: int = 20) -> list[sqlite3.Row]:
        """最新の市場フラグを時系列降順で返す。"""
        return self._conn.execute(
            "SELECT * FROM market_flags ORDER BY ts DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def get_active_policy_version(
        self,
        policy_id: str,
    ) -> tuple[int, float] | None:
        """指定 policy_id の最新 active バージョンを (version, capital_share) で返す。"""
        row = self._conn.execute(
            """SELECT version, capital_share FROM policies
               WHERE policy_id=? AND status='active'
               ORDER BY version DESC LIMIT 1""",
            (policy_id,),
        ).fetchone()
        if row is None:
            return None
        return int(row["version"]), float(row["capital_share"])

    # ── WP7: trades / performance_snapshots / loop_runs / improvements ──

    def list_trades(
        self,
        trade_date: str | None = None,
        policy_id: str | None = None,
        symbol: str | None = None,
    ) -> list[sqlite3.Row]:
        """trades を trade_date_close 降順で返す。フィルタは任意。"""
        clauses: list[str] = []
        params: list[Any] = []
        if trade_date is not None:
            clauses.append("trade_date_close=?")
            params.append(trade_date)
        if policy_id is not None:
            clauses.append("policy_id=?")
            params.append(policy_id)
        if symbol is not None:
            clauses.append("symbol=?")
            params.append(symbol)
        sql = (
            "SELECT * FROM trades"
            + ((" WHERE " + " AND ".join(clauses)) if clauses else "")
            + " ORDER BY closed_at DESC, id DESC"
        )
        return self._conn.execute(sql, params).fetchall()

    def get_recent_trades(self, n: int = 20) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM trades ORDER BY closed_at DESC, id DESC LIMIT ?",
            (int(n),),
        ).fetchall()

    def compute_performance_for_day(
        self,
        trade_date: str,
    ) -> list[sqlite3.Row]:
        """指定 trade_date_close の trades を (policy_id, policy_version) で集計し、
        performance_snapshots へ UPSERT する。"""
        rows = self._conn.execute(
            """SELECT policy_id, policy_version,
                      SUM(pnl_abs) AS realized_pnl,
                      COUNT(*) AS trade_count,
                      SUM(CASE WHEN pnl_abs > 0 THEN 1 ELSE 0 END) AS win_count,
                      SUM(CASE WHEN pnl_abs <= 0 THEN 1 ELSE 0 END) AS loss_count,
                      AVG(pnl_pct) AS avg_pct
               FROM trades
               WHERE trade_date_close=?
               GROUP BY policy_id, policy_version""",
            (trade_date,),
        ).fetchall()
        for r in rows:
            trade_count = int(r["trade_count"] or 0)
            win_count = int(r["win_count"] or 0)
            loss_count = int(r["loss_count"] or 0)
            win_rate = (win_count / trade_count * 100.0) if trade_count > 0 else 0.0
            self.upsert_performance_snapshot(
                trade_date=trade_date,
                policy_id=r["policy_id"],
                policy_version=(
                    int(r["policy_version"])
                    if r["policy_version"] is not None
                    else None
                ),
                realized_pnl=float(r["realized_pnl"] or 0.0),
                trade_count=trade_count,
                win_count=win_count,
                loss_count=loss_count,
                win_rate=win_rate,
                notes=f"computed from {trade_count} trades",
            )
        return self.list_performance_snapshots(trade_date=trade_date)

    def upsert_performance_snapshot(
        self,
        trade_date: str,
        policy_id: str | None,
        policy_version: int | None,
        realized_pnl: float,
        trade_count: int,
        win_count: int,
        loss_count: int,
        win_rate: float,
        notes: str = "",
    ) -> int:
        self._conn.execute(
            """INSERT INTO performance_snapshots
                  (trade_date, policy_id, policy_version, realized_pnl,
                   trade_count, win_count, loss_count, win_rate, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(trade_date, policy_id, policy_version) DO UPDATE SET
                  realized_pnl=excluded.realized_pnl,
                  trade_count=excluded.trade_count,
                  win_count=excluded.win_count,
                  loss_count=excluded.loss_count,
                  win_rate=excluded.win_rate,
                  notes=excluded.notes""",
            (
                trade_date,
                policy_id,
                policy_version,
                float(realized_pnl),
                int(trade_count),
                int(win_count),
                int(loss_count),
                float(win_rate),
                notes,
            ),
        )
        # 直前行の id を取得（簡易 last-insert + フィルタ）
        row = self._conn.execute(
            """SELECT id FROM performance_snapshots
               WHERE trade_date=? AND (policy_id IS ? OR policy_id=?)
                     AND (policy_version IS ? OR policy_version=?)
               ORDER BY id DESC LIMIT 1""",
            (
                trade_date,
                policy_id,
                policy_id,
                policy_version,
                policy_version,
            ),
        ).fetchone()
        return int(row["id"]) if row else 0

    def list_performance_snapshots(
        self,
        trade_date: str | None = None,
        policy_id: str | None = None,
    ) -> list[sqlite3.Row]:
        clauses: list[str] = []
        params: list[Any] = []
        if trade_date is not None:
            clauses.append("trade_date=?")
            params.append(trade_date)
        if policy_id is not None:
            clauses.append("policy_id=?")
            params.append(policy_id)
        sql = (
            "SELECT * FROM performance_snapshots"
            + ((" WHERE " + " AND ".join(clauses)) if clauses else "")
            + " ORDER BY trade_date DESC, policy_id, policy_version"
        )
        return self._conn.execute(sql, params).fetchall()

    # ── loop_runs 自動再計算 ──────────────────────────────────────────

    def get_or_create_loop_run(self, trade_date: str) -> int:
        row = self._conn.execute(
            "SELECT id FROM loop_runs WHERE trade_date=? ORDER BY id DESC LIMIT 1",
            (trade_date,),
        ).fetchone()
        if row is not None:
            return int(row["id"])
        return self.start_loop_run(trade_date)

    def get_loop_run(self, trade_date: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM loop_runs WHERE trade_date=? ORDER BY id DESC LIMIT 1",
            (trade_date,),
        ).fetchone()

    def update_loop_step(
        self,
        trade_date: str,
        step: str,
        ok: bool,
        notes: str = "",
    ) -> int:
        """loop_runs 行を upsert して step を更新し、completed を再計算する。"""
        valid_steps = {
            "research_ok",
            "decide_ok",
            "act_ok",
            "measure_ok",
            "improve_ok",
        }
        if step not in valid_steps:
            raise ValueError(f"Invalid step '{step}'. Must be one of {valid_steps}")
        run_id = self.get_or_create_loop_run(trade_date)
        val = 1 if ok else 0
        self._conn.execute(
            f"UPDATE loop_runs SET {step}=? WHERE id=?",
            (val, run_id),
        )
        if notes:
            self._conn.execute(
                "UPDATE loop_runs SET notes = notes || ? WHERE id=?",
                (f"\n{step}: {notes}", run_id),
            )
        # completed を 5 step 全部 1 のときだけ 1 に自動再計算
        row = self._conn.execute(
            """SELECT research_ok, decide_ok, act_ok, measure_ok, improve_ok
               FROM loop_runs WHERE id=?""",
            (run_id,),
        ).fetchone()
        all_ok = all(int(row[k] or 0) == 1 for k in valid_steps)
        self._conn.execute(
            "UPDATE loop_runs SET completed=? WHERE id=?",
            (1 if all_ok else 0, run_id),
        )
        return run_id

    def compute_act_ok(self, trade_date: str) -> bool:
        """trade_date 以前で non-terminal (pending/submitted) の Intent が
        残っていないとき True を返す。"""
        row = self._conn.execute(
            """SELECT 1 FROM intents
               WHERE trade_date <= ?
                     AND status IN ('pending', 'submitted')
               LIMIT 1""",
            (trade_date,),
        ).fetchone()
        return row is None

    # ── improvements 拡張 apply/rollback ──────────────────────────────

    def insert_safe_improvement_proposal(
        self,
        analysis: str,
        before_json: dict[str, Any],
        after_json: dict[str, Any],
        change_class: str = "safe",
        trade_date: str = "",
    ) -> int:
        """safe/dangerous improvement の提案を improvements テーブルへ保存する。

        before_json / after_json は rollback 用のスナップショット。
        """
        return self.insert_improvement_kw(
            analysis=analysis,
            changes_json=after_json,
            before_json=before_json,
            after_json=after_json,
            change_class=change_class,
            apply_status="pending",
            no_change=0,
            trade_date=trade_date,
        )

    def insert_improvement_kw(
        self,
        *,
        analysis: str = "",
        changes_json: str | dict[str, Any] = "{}",
        change_class: str = "safe",
        apply_status: str = "pending",
        no_change: int = 0,
        policy_id: str | None = None,
        before_json: str | dict[str, Any] = "{}",
        after_json: str | dict[str, Any] = "{}",
        trade_date: str = "",
    ) -> int:
        """insert_improvement の拡張版。before_json / after_json / trade_date を
        同時に保存する。"""
        ch = (
            changes_json
            if isinstance(changes_json, str)
            else json.dumps(changes_json, sort_keys=True)
        )
        bj = (
            before_json
            if isinstance(before_json, str)
            else json.dumps(before_json, sort_keys=True)
        )
        aj = (
            after_json
            if isinstance(after_json, str)
            else json.dumps(after_json, sort_keys=True)
        )
        cur = self._conn.execute(
            """INSERT INTO improvements
                  (analysis, changes_json, change_class, apply_status,
                   no_change, before_json, after_json, trade_date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                analysis,
                ch,
                change_class,
                apply_status,
                int(no_change),
                bj,
                aj,
                trade_date,
            ),
        )
        return int(cur.lastrowid)  # type: ignore[return-value]

    def insert_no_change_improvement(
        self,
        analysis: str,
        trade_date: str,
    ) -> int:
        """no_change=1 の improvements 行を作成し、consecutive_no_change を bump する。
        戻り値: 新規 conventions id と現在の連続回数 (count) を int で返す。"""
        improvement_id = self.insert_improvement_kw(
            analysis=analysis,
            changes_json={},
            change_class="safe",
            apply_status="applied",
            no_change=1,
            trade_date=trade_date,
        )
        count = self.bump_consecutive_no_change()
        return improvement_id, count

    @staticmethod
    def _universe_op_symbol(item: Any) -> str:
        """universe_ops の item (str | dict) から正規化済みシンボルを取り出す。"""
        raw = item.get("symbol") if isinstance(item, dict) else item
        if not raw:
            raise ValueError("universe_ops item without symbol")
        return normalize_symbol(str(raw))

    def apply_safe_improvement(self, improvement_id: int) -> str:
        """safe improvement を原子的に適用する。

        Returns
        -------
        str
            ``applied`` / ``skipped_non_safe`` / ``skipped_not_pending`` /
            ``skipped_no_target`` / ``noop``
        """
        row = self._conn.execute(
            "SELECT * FROM improvements WHERE id=?", (improvement_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Improvement not found: {improvement_id}")
        if row["change_class"] != "safe":
            return "skipped_non_safe"
        if row["apply_status"] != "pending":
            return "skipped_not_pending"

        before = json.loads(row["before_json"] or "{}")
        after = json.loads(row["after_json"] or "{}")
        policy_id = after.get("policy_id") or before.get("policy_id")
        old_version = before.get("version")
        new_version = after.get("version")
        if policy_id is None or new_version is None:
            return "skipped_no_target"

        if old_version is None or not isinstance(old_version, int):
            return "skipped_no_target"

        # universe_adjust: policy version は据え置きで universe テーブルのみ更新。
        # protected 銘柄の remove は propose 時に dangerous へエスカレート済みだが、
        # ここでも二重防壁として再検証する。
        universe_ops = after.get("universe_ops")
        if isinstance(universe_ops, dict):
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                for item in universe_ops.get("remove") or []:
                    sym = self._universe_op_symbol(item)
                    row = self._conn.execute(
                        "SELECT protected FROM universe WHERE symbol=?", (sym,)
                    ).fetchone()
                    if row is not None and int(row["protected"]) == 1:
                        self._conn.execute("ROLLBACK")
                        return "skipped_protected_symbol"
                    self._conn.execute(
                        """UPDATE universe SET status='blocked',
                              reason=COALESCE(NULLIF(reason, ''), 'improve_universe_adjust'),
                              updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
                           WHERE symbol=?""",
                        (sym,),
                    )
                for item in universe_ops.get("add") or []:
                    kind = "stock"
                    reason = "improve_universe_adjust"
                    added_by = "improve"
                    if isinstance(item, dict):
                        kind = str(item.get("kind") or kind)
                        reason = str(item.get("reason") or reason)
                        added_by = str(item.get("added_by") or added_by)
                        sym = self._universe_op_symbol(item)
                    else:
                        sym = self._universe_op_symbol(item)
                    self._conn.execute(
                        """INSERT INTO universe (symbol, kind, status, reason, added_by, protected)
                           VALUES (?, ?, 'active', ?, ?, 0)
                           ON CONFLICT(symbol) DO UPDATE SET
                              kind=excluded.kind, status='active',
                              reason=excluded.reason, added_by=excluded.added_by,
                              updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
                        (sym, kind, reason, added_by),
                    )
                self._conn.execute(
                    "UPDATE improvements SET apply_status='applied' WHERE id=?",
                    (improvement_id,),
                )
                self._conn.execute("COMMIT")
                return "applied"
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        try:
            self._conn.execute("BEGIN IMMEDIATE")
            # old_version が現在 active であることを検証 (stale before 防止)
            active_check = self._conn.execute(
                "SELECT status FROM policies WHERE policy_id=? AND version=?",
                (policy_id, int(old_version)),
            ).fetchone()
            if active_check is None or active_check["status"] != "active":
                self._conn.execute("ROLLBACK")
                return "stale_before"
            # 旧 version を superseded に
            self._conn.execute(
                """UPDATE policies SET status='superseded',
                      updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
                   WHERE policy_id=? AND version=?""",
                (policy_id, int(old_version)),
            )
            # 新 version を active で UPSERT
            self._conn.execute(
                """INSERT INTO policies
                      (policy_id, version, status, hypothesis,
                       params_json, capital_share, parent_version)
                   VALUES (?, ?, 'active', ?, ?, ?, ?)
                   ON CONFLICT(policy_id, version) DO UPDATE SET
                      status='active',
                      hypothesis=COALESCE(excluded.hypothesis, policies.hypothesis),
                      params_json=excluded.params_json,
                      capital_share=excluded.capital_share,
                      parent_version=excluded.parent_version,
                      updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')""",
                (
                    policy_id,
                    int(new_version),
                    str(after.get("hypothesis", "")),
                    json.dumps(
                        after.get("params", {}),
                        sort_keys=True,
                    )
                    if isinstance(after.get("params"), dict)
                    else str(after.get("params", "{}")),
                    float(after.get("capital_share", 0.0)),
                    int(old_version),
                ),
            )
            # 改善行を applied に
            self._conn.execute(
                "UPDATE improvements SET apply_status='applied' WHERE id=?",
                (improvement_id,),
            )
            self._conn.execute("COMMIT")
            return "applied"
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def rollback_improvement(self, improvement_id: int) -> str:
        """applied 状態の safe improvement を before_json の内容に巻き戻す。"""
        row = self._conn.execute(
            "SELECT * FROM improvements WHERE id=?", (improvement_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Improvement not found: {improvement_id}")
        if row["apply_status"] != "applied":
            return "skipped_not_applied"
        if row["change_class"] != "safe":
            return "skipped_non_safe"

        before = json.loads(row["before_json"] or "{}")
        after = json.loads(row["after_json"] or "{}")
        # universe_adjust の巻き戻し: policy version は据え置きのため
        # policy rollback を実行すると active policy を誤って superseded に
        # してしまう。universe_ops.rows (適用前 full row) へ復元する。
        before_ops = before.get("universe_ops")
        if isinstance(before_ops, dict) and isinstance(before_ops.get("rows"), list):
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                for r0 in before_ops["rows"]:
                    sym = str(r0.get("symbol") or "")
                    if not sym:
                        continue
                    if r0.get("status") == "absent":
                        self._conn.execute(
                            "DELETE FROM universe WHERE symbol=?", (sym,)
                        )
                    else:
                        self._conn.execute(
                            """UPDATE universe SET kind=?, status=?, reason=?,
                                  added_by=?, protected=?,
                                  updated_at=strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')
                               WHERE symbol=?""",
                            (
                                str(r0.get("kind") or ""),
                                str(r0.get("status") or ""),
                                str(r0.get("reason") or ""),
                                str(r0.get("added_by") or ""),
                                int(r0.get("protected") or 0),
                                sym,
                            ),
                        )
                self._conn.execute(
                    "UPDATE improvements SET apply_status='rolled_back' WHERE id=?",
                    (improvement_id,),
                )
                self._conn.execute("COMMIT")
                return "rolled_back"
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        policy_id = before.get("policy_id") or after.get("policy_id")
        old_version = before.get("version")
        new_version = after.get("version")
        if policy_id is None or old_version is None or new_version is None:
            return "skipped_no_target"
        if not isinstance(old_version, int) or not isinstance(new_version, int):
            return "skipped_no_target"

        try:
            self._conn.execute("BEGIN IMMEDIATE")
            # 旧 version を active に復元
            self._conn.execute(
                """INSERT INTO policies
                      (policy_id, version, status, hypothesis,
                       params_json, capital_share, parent_version)
                   VALUES (?, ?, 'active', ?, ?, ?, ?)
                   ON CONFLICT(policy_id, version) DO UPDATE SET
                      status='active',
                      hypothesis=COALESCE(excluded.hypothesis, policies.hypothesis),
                      params_json=excluded.params_json,
                      capital_share=excluded.capital_share""",
                (
                    policy_id,
                    int(old_version),
                    str(before.get("hypothesis", "")),
                    json.dumps(
                        before.get("params", {}),
                        sort_keys=True,
                    )
                    if isinstance(before.get("params"), dict)
                    else str(before.get("params", "{}")),
                    float(before.get("capital_share", 0.0)),
                    before.get("parent_version"),
                ),
            )
            # 新 version を superseded に戻す
            self._conn.execute(
                """UPDATE policies SET status='superseded'
                   WHERE policy_id=? AND version=?""",
                (policy_id, int(new_version)),
            )
            self._conn.execute(
                "UPDATE improvements SET apply_status='rolled_back' WHERE id=?",
                (improvement_id,),
            )
            self._conn.execute("COMMIT")
            return "rolled_back"
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def list_improvements(
        self,
        trade_date: str | None = None,
        apply_status: str | None = None,
    ) -> list[sqlite3.Row]:
        clauses: list[str] = []
        params: list[Any] = []
        if trade_date is not None:
            clauses.append("trade_date=?")
            params.append(trade_date)
        if apply_status is not None:
            clauses.append("apply_status=?")
            params.append(apply_status)
        sql = (
            "SELECT * FROM improvements"
            + ((" WHERE " + " AND ".join(clauses)) if clauses else "")
            + " ORDER BY id DESC"
        )
        return self._conn.execute(sql, params).fetchall()

    # ── consecutive_no_change 追跡 ──────────────────────────────────

    def bump_consecutive_no_change(self) -> int:
        """runtime_state['consecutive_no_change'] を +1 して新しい値を返す。

        内部表現は JSON ``{"count": N}`` で保存し、読み出し側は
        :meth:`get_consecutive_no_change` を使う。
        """
        cur = self.get_consecutive_no_change()
        new_val = cur + 1
        self.set_runtime_state(
            "consecutive_no_change",
            json.dumps({"count": new_val}, sort_keys=True),
        )
        return new_val

    def reset_consecutive_no_change(self) -> int:
        self.set_runtime_state(
            "consecutive_no_change",
            json.dumps({"count": 0}, sort_keys=True),
        )
        return 0

    def get_consecutive_no_change(self) -> int:
        cur = self.get_runtime_state("consecutive_no_change")
        if not cur:
            return 0
        try:
            return int(json.loads(cur).get("count", 0))
        except (ValueError, json.JSONDecodeError):
            return 0

    def get_no_change_count_since(self, date_from: str) -> int:
        row = self._conn.execute(
            """SELECT COUNT(*) AS c FROM improvements
               WHERE no_change=1 AND trade_date >= ?
                     AND apply_status='applied'""",
            (date_from,),
        ).fetchone()
        return int(row["c"] or 0)

    # ── measure contract 用: change_class 事前判定（symbol レベル） ────

    @staticmethod
    def classify_improvement_change(changes: dict[str, Any]) -> str:
        """changes dict から safe / dangerous を判定する簡易ルール。

        markers:
        - ``{"dangerous": True}`` → dangerous
        - ``{"action": "retire_policy"}`` → dangerous
        - ``{"action": "capital_share_bump", "delta": d}`` で |d| > 0.05 → dangerous
        - ``{"action": "rule_param_update"}`` → dangerous (exit rule 等の
          パラメータ変更は人間承認が必要。WP9 operations CLI で承認する)
        - ``{"action": "update_hypothesis"}`` → safe (戦略仮説テキストの更新)
        - ``{"action": "universe_adjust"}`` → safe (対象銘柄の追加 / 除外)
        - それ以外 → safe
        """
        if not isinstance(changes, dict):
            return "safe"
        if changes.get("dangerous") is True:
            return "dangerous"
        action = changes.get("action")
        if action == "retire_policy":
            return "dangerous"
        if action == "rule_param_update":
            return "dangerous"
        if action == "capital_share_bump":
            try:
                delta = float(changes.get("delta", 0.0))
            except (TypeError, ValueError):
                delta = 0.0
            if abs(delta) > 0.05:
                return "dangerous"
        return "safe"
