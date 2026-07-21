"""trade-core SQLite ledger 向けの型付きリポジトリ API。

全コンポーネント（Runtime、Policy、Research、Improve、Human CLI）は、
データベースとのやり取りをこのインターフェースのみを通じて行う（D3: Ledger = 唯一の契約）。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from trade_core.domain.intent import P3_BUY, IntentStatus, OrderStyle, Side
from trade_core.domain.symbols import normalize_symbol
from trade_core.ledger.db import get_connection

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
            "SELECT intent_id, symbol, side, qty, policy_id, policy_version, status "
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
