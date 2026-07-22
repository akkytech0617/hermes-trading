"""SQLite 台帳のテスト：マイグレーション、リポジトリ CRUD、インテント状態遷移。

速度と分離のためインメモリ SQLite を使用。
"""

import sqlite3

import pytest

from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository

_REQUIRED_TABLES = {
    "schema_version",
    "policies",
    "universe",
    "observations",
    "market_snapshots",
    "market_flags",
    "intents",
    "hold_decisions",
    "orders",
    "fills",
    "positions",
    "improvements",
    "loop_runs",
    "runtime_state",
    "job_runs",
    "trades",
    "performance_snapshots",
}


# ── フィクスチャ ─────────────────────────────────────────────────────────────


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


# ── マイグレーション / スキーマ ─────────────────────────────────────────────


def test_l1_migrate_creates_all_tables():
    """L1: 新規 DB は必須テーブル 14 個すべてを持つ。"""
    conn = get_connection(":memory:")
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    conn.close()
    assert _REQUIRED_TABLES.issubset(tables)


def test_schema_version_is_4():
    """WP7 Measure/Improve migration 適用後のバージョンは 4 である。"""
    conn = get_connection(":memory:")
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn.close()
    assert version == 4


def test_migrate_is_idempotent(tmp_path):
    """同じ DB に対して get_connection を 2 回実行しても失敗しない。"""
    db_path = str(tmp_path / "test_ledger.sqlite3")
    conn1 = get_connection(db_path)
    conn1.close()
    conn2 = get_connection(db_path)  # 再適用やエラーにならないこと
    version = conn2.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn2.close()
    assert version == 4


# ── インテント：順序 ─────────────────────────────────────────────────────────


def test_l2_pending_intents_ordered_by_priority(repo: LedgerRepository):
    """L2: pending インテントは優先度順に返される（P0 が P3 より先）。"""
    repo.insert_intent("i-buy", "2026-07-08", "US.AAA", "BUY", 1, priority=3)
    repo.insert_intent(
        "i-sell-forced",
        "2026-07-08",
        "US.BBB",
        "SELL",
        1,
        priority=0,
        reason_code="forced_drawdown",
    )
    pending = repo.list_pending_intents()
    assert pending[0]["intent_id"] == "i-sell-forced"
    assert pending[1]["intent_id"] == "i-buy"


def test_l3_forced_p0_before_normal_buy(repo: LedgerRepository):
    """L3: 強制 SELL（P0）は後から挿入されても最初に返される。"""
    repo.insert_intent("i-buy-1", "2026-07-08", "US.AAA", "BUY", 1, priority=3)
    repo.insert_intent("i-buy-2", "2026-07-08", "US.BBB", "BUY", 1, priority=3)
    repo.insert_intent(
        "i-forced",
        "2026-07-08",
        "US.AAA",
        "SELL",
        1,
        priority=0,
        reason_code="forced_drawdown",
    )
    pending = repo.list_pending_intents()
    assert pending[0]["intent_id"] == "i-forced"
    assert pending[0]["priority"] == 0


# ── インテント：状態遷移 ─────────────────────────────────────────────────────


def test_l6_invalid_status_transition_raises(repo: LedgerRepository):
    """L6: pending → filled（submitted をスキップ）は ValueError。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    with pytest.raises(ValueError, match="Invalid intent transition"):
        repo.update_intent_status("i1", "filled")


def test_l8_terminal_status_cannot_transition(repo: LedgerRepository):
    """L8: filled → rejected は ValueError。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted")
    repo.update_intent_status("i1", "filled")
    with pytest.raises(ValueError, match="terminal status"):
        repo.update_intent_status("i1", "rejected")


def test_valid_transition_pending_to_submitted(repo: LedgerRepository):
    """pending → submitted は許可される。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted", broker_order_id="ord-123")
    row = repo.conn.execute(
        "SELECT status, broker_order_id FROM intents WHERE intent_id=?", ("i1",)
    ).fetchone()
    assert row["status"] == "submitted"
    assert row["broker_order_id"] == "ord-123"


def test_valid_transition_submitted_to_cancelled(repo: LedgerRepository):
    """submitted → cancelled は許可される。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted")
    repo.update_intent_status("i1", "cancelled", result_note="user cancelled")
    row = repo.conn.execute(
        "SELECT status, result_note FROM intents WHERE intent_id=?", ("i1",)
    ).fetchone()
    assert row["status"] == "cancelled"
    assert row["result_note"] == "user cancelled"


# ── ポジション：BUY 約定 ─────────────────────────────────────────────────────


def test_l4_filled_buy_opens_position(repo: LedgerRepository):
    """L4: pending BUY → submitted → filled → ポジションが存在する。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 2, limit_price=50.0)
    repo.update_intent_status("i1", "submitted", broker_order_id="ord-1")
    order_id = repo.insert_order("i1", "ord-1", "US.AAA", "BUY", 2, 50.0)
    repo.insert_fill(order_id, 2, 50.0)
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 50.0)
    repo.update_intent_status("i1", "filled")

    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["symbol"] == "US.AAA"
    assert positions[0]["qty"] == 2
    assert positions[0]["avg_cost"] == 50.0


def test_l10_avg_cost_weighted_average(repo: LedgerRepository):
    """L10: 2 回の BUY 約定 → 加重平均原価。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 130.0)
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 3
    assert pos["avg_cost"] == pytest.approx((200 + 130) / 3)


# ── ポジション：SELL 約定 ────────────────────────────────────────────────────


def test_l5_sell_fill_closes_position(repo: LedgerRepository):
    """L5: 保有量 2 → SELL 2 → ポジションはクローズされる。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 2, 105.0)
    positions = repo.get_open_positions()
    assert len(positions) == 0  # クローズ済みポジションは返されない
    row = repo.conn.execute(
        "SELECT qty, status FROM positions WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["qty"] == 0
    assert row["status"] == "closed"


def test_l9_partial_sell_reduces_position(repo: LedgerRepository):
    """L9: 保有量 3 → SELL 1 → ポジションは 2 株でオープンのまま。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 3, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 102.0)
    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["qty"] == 2


def test_sell_without_position_raises(repo: LedgerRepository):
    """オープンポジションがない状態での SELL は ValueError。"""
    with pytest.raises(ValueError, match="no open position"):
        repo.apply_fill_to_position("US.XYZ", "SELL", 1, 100.0)


# ── 実行時状態 ───────────────────────────────────────────────────────────────


def test_l7_runtime_state_roundtrip(repo: LedgerRepository):
    """L7: runtime_state heartbeat を set/get できる。"""
    repo.set_runtime_state("last_heartbeat", '{"status":"completed"}')
    assert repo.get_runtime_state("last_heartbeat") == '{"status":"completed"}'


def test_runtime_state_missing_key_returns_none(repo: LedgerRepository):
    assert repo.get_runtime_state("nonexistent") is None


# ── ユニバース ───────────────────────────────────────────────────────────────


def test_l11_list_active_universe(repo: LedgerRepository):
    """L11: active 2 件 + blocked 1 件を upsert → active のみ返される。"""
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.upsert_universe_symbol("US.BBB", status="active")
    repo.upsert_universe_symbol("US.CCC", status="blocked", reason="earnings")
    active = repo.list_active_universe()
    symbols = [row["symbol"] for row in active]
    assert "US.AAA" in symbols
    assert "US.BBB" in symbols
    assert "US.CCC" not in symbols


# ── 観測 ─────────────────────────────────────────────────────────────────────


def test_l12_insert_observation(repo: LedgerRepository):
    """L12: 観測レコードを挿入し、行が存在することを確認する。"""
    obs_id = repo.insert_observation(
        "2026-07-08",
        payload_json='{"market": "bull"}',
        source_run_id="run-1",
    )
    row = repo.conn.execute(
        "SELECT * FROM observations WHERE id=?", (obs_id,)
    ).fetchone()
    assert row["trade_date"] == "2026-07-08"
    assert row["source_run_id"] == "run-1"


# ── ループ実行 ─────────────────────────────────────────────────────────────────


def test_l13_start_loop_run_and_complete(repo: LedgerRepository):
    """L13: start_loop_run → complete_loop_step → 行が更新される。"""
    run_id = repo.start_loop_run("2026-07-08")
    repo.complete_loop_step(run_id, "research_ok")
    repo.complete_loop_step(run_id, "decide_ok")
    row = repo.conn.execute("SELECT * FROM loop_runs WHERE id=?", (run_id,)).fetchone()
    assert row["research_ok"] == 1
    assert row["decide_ok"] == 1
    assert row["act_ok"] == 0
    assert row["measure_ok"] == 0


def test_complete_loop_step_invalid_step_raises(repo: LedgerRepository):
    run_id = repo.start_loop_run("2026-07-08")
    with pytest.raises(ValueError, match="Invalid step"):
        repo.complete_loop_step(run_id, "nonexistent_step")


# ── 追加のエッジケース ───────────────────────────────────────────────────────


def test_oversell_raises_value_error(repo: LedgerRepository):
    """SELL qty > ポジション qty は ValueError を発生し、暗黙クローズしない。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    with pytest.raises(ValueError, match="Oversell"):
        repo.apply_fill_to_position("US.AAA", "SELL", 5, 105.0)


def test_update_intent_status_nonexistent_raises(repo: LedgerRepository):
    """存在しない intent_id に対する update_intent_status は ValueError。"""
    with pytest.raises(ValueError, match="Intent not found"):
        repo.update_intent_status("nonexistent", "submitted")


def test_apply_fill_invalid_side_raises(repo: LedgerRepository):
    """無効な side で apply_fill_to_position を呼ぶと ValueError。"""
    with pytest.raises(ValueError, match="Unknown side"):
        repo.apply_fill_to_position("US.AAA", "HOLD", 1, 100.0)


@pytest.mark.parametrize(
    "from_status,to_status,should_pass",
    [
        ("pending", "submitted", True),
        ("pending", "cancelled", True),
        ("pending", "filled", False),
        ("pending", "rejected", True),
        ("submitted", "filled", True),
        ("submitted", "rejected", True),
        ("submitted", "cancelled", True),
        ("submitted", "expired", True),
        ("submitted", "pending", False),
    ],
)
def test_intent_state_machine_transitions(
    repo: LedgerRepository,
    from_status: str,
    to_status: str,
    should_pass: bool,
):
    """有効・無効な状態遷移をすべて網羅するパラメータ化テスト。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    if from_status != "pending":
        repo.update_intent_status("i1", from_status)

    if should_pass:
        repo.update_intent_status("i1", to_status)
    else:
        with pytest.raises(ValueError):
            repo.update_intent_status("i1", to_status)


# ── 未テストメソッド：policies ────────────────────────────────────────────────


def test_upsert_and_list_active_policies(repo: LedgerRepository):
    """upsert_policy + list_active_policies：active を取得し paused を除外する。"""
    repo.upsert_policy("p1", 1, "active", hypothesis="momentum")
    repo.upsert_policy("p2", 1, "active", hypothesis="mean_revert")
    repo.upsert_policy("p3", 1, "paused", hypothesis="test")
    active = repo.list_active_policies()
    ids = [r["policy_id"] for r in active]
    assert "p1" in ids
    assert "p2" in ids
    assert "p3" not in ids


def test_upsert_policy_updates_existing(repo: LedgerRepository):
    """同じ (policy_id, version) は INSERT ではなく UPDATE される。"""
    repo.upsert_policy("p1", 1, "proposed")
    repo.upsert_policy("p1", 1, "active", hypothesis="updated")
    active = repo.list_active_policies()
    assert len(active) == 1
    assert active[0]["hypothesis"] == "updated"


# ── 未テストメソッド：market_flags / hold_decisions / improvements ───────────


def test_insert_market_flag(repo: LedgerRepository):
    """insert_market_flag：正しいフィールドを持つ行が作成される。"""
    flag_id = repo.insert_market_flag(
        "session_closed",
        severity="warning",
        symbol=None,
        payload_json='{"reason": "holiday"}',
    )
    row = repo.conn.execute(
        "SELECT * FROM market_flags WHERE id=?", (flag_id,)
    ).fetchone()
    assert row["kind"] == "session_closed"
    assert row["severity"] == "warning"
    assert row["symbol"] is None


def test_insert_hold_decision(repo: LedgerRepository):
    """insert_hold_decision：正しいフィールドを持つ行が作成される。"""
    hold_id = repo.insert_hold_decision("2026-07-08", "no_signal", policy_id="p1")
    row = repo.conn.execute(
        "SELECT * FROM hold_decisions WHERE id=?", (hold_id,)
    ).fetchone()
    assert row["trade_date"] == "2026-07-08"
    assert row["reason_code"] == "no_signal"
    assert row["policy_id"] == "p1"


def test_insert_improvement(repo: LedgerRepository):
    """insert_improvement：change_class を持つ行が作成される。"""
    imp_id = repo.insert_improvement(
        analysis="Reduce one_trade_cap",
        changes_json='{"key": "val"}',
        change_class="dangerous",
        apply_status="awaiting_human",
    )
    row = repo.conn.execute(
        "SELECT * FROM improvements WHERE id=?", (imp_id,)
    ).fetchone()
    assert row["change_class"] == "dangerous"
    assert row["apply_status"] == "awaiting_human"


def test_insert_order_and_fill(repo: LedgerRepository):
    """insert_order + insert_fill：FK で紐付き、フィールドが正しい。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", "ord-1", "US.AAA", "BUY", 1, 50.0)
    fill_id = repo.insert_fill(order_id, 1, 50.0)
    fill = repo.conn.execute("SELECT * FROM fills WHERE id=?", (fill_id,)).fetchone()
    assert fill["order_id"] == order_id
    assert fill["qty"] == 1
    assert fill["px"] == 50.0


def test_list_pending_intents_empty(repo: LedgerRepository):
    """空の DB に対する list_pending_intents は空リストを返す。"""
    assert repo.list_pending_intents() == []


# ── ポジションの境界 / 組み合わせテスト ───────────────────────────────────


def test_reopen_position_after_close(repo: LedgerRepository):
    """BUY → SELL クローズ → BUY で status=open としてポジションが再開する。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 2, 105.0)
    # ポジションはクローズ済み
    assert repo.get_open_positions() == []
    # 再開
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 110.0)
    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["qty"] == 1
    assert positions[0]["avg_cost"] == 110.0
    assert positions[0]["status"] == "open"


def test_sell_on_closed_position_raises(repo: LedgerRepository):
    """クローズ済みポジション（qty=0）に対する SELL は ValueError。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 105.0)
    with pytest.raises(ValueError, match="no open position"):
        repo.apply_fill_to_position("US.AAA", "SELL", 1, 100.0)


def test_buy_integer_qty_boundary(repo: LedgerRepository):
    """整数株の境界：BUY 1 → SELL 1 でポジションがクローズする。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 102.0)
    assert repo.get_open_positions() == []
    row = repo.conn.execute(
        "SELECT qty, status FROM positions WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["qty"] == 0
    assert row["status"] == "closed"


def test_multiple_symbols_independent(repo: LedgerRepository):
    """複数銘柄のポジションは互いに独立している。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.BBB", "BUY", 3, 50.0)
    positions = repo.get_open_positions()
    assert len(positions) == 2
    by_symbol = {p["symbol"]: p for p in positions}
    assert by_symbol["US.AAA"]["qty"] == 2
    assert by_symbol["US.BBB"]["qty"] == 3


def test_avg_cost_after_partial_sell_and_rebuy(repo: LedgerRepository):
    """BUY 3@100 → SELL 1 → BUY 2@200：avg_cost が正しく再計算される。"""
    repo.apply_fill_to_position("US.AAA", "BUY", 3, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 102.0)
    # 一部売却後：qty=2、avg_cost は 100 のまま
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 2
    assert pos["avg_cost"] == 100.0
    # 2 株を 200 で再購入：新しい平均 = (2*100 + 2*200) / 4 = 150
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 200.0)
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 4
    assert pos["avg_cost"] == pytest.approx(150.0)


# ── 状態遷移の補完 ───────────────────────────────────────────────────────────


def test_update_intent_both_optional_fields(repo: LedgerRepository):
    """broker_order_id と result_note の両方を指定した update_intent_status。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status(
        "i1", "submitted", broker_order_id="ord-1", result_note="submitted successfully"
    )
    row = repo.conn.execute(
        "SELECT * FROM intents WHERE intent_id=?", ("i1",)
    ).fetchone()
    assert row["broker_order_id"] == "ord-1"
    assert row["result_note"] == "submitted successfully"


def test_update_intent_all_terminal_reachable(repo: LedgerRepository):
    """4 つの終端状態すべてが有効な遷移で到達可能。"""
    # filledへの終端遷移
    repo.insert_intent("i-fill", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-fill", "submitted")
    repo.update_intent_status("i-fill", "filled")
    # rejectedへの終端遷移
    repo.insert_intent("i-rej", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-rej", "submitted")
    repo.update_intent_status("i-rej", "rejected")
    # pendingからcancelledへの終端遷移
    repo.insert_intent("i-can", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-can", "cancelled")
    # expiredへの終端遷移
    repo.insert_intent("i-exp", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-exp", "submitted")
    repo.update_intent_status("i-exp", "expired")

    for iid, expected in [
        ("i-fill", "filled"),
        ("i-rej", "rejected"),
        ("i-can", "cancelled"),
        ("i-exp", "expired"),
    ]:
        row = repo.conn.execute(
            "SELECT status FROM intents WHERE intent_id=?", (iid,)
        ).fetchone()
        assert row["status"] == expected


def test_list_pending_excludes_non_pending(repo: LedgerRepository):
    """list_pending_intents は pending のみ返し、submitted/filled は含まない。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.insert_intent("i2", "2026-07-08", "US.BBB", "BUY", 1)
    repo.insert_intent("i3", "2026-07-08", "US.CCC", "BUY", 1)
    repo.update_intent_status("i2", "submitted")
    repo.update_intent_status("i3", "submitted")
    repo.update_intent_status("i3", "filled")
    pending = repo.list_pending_intents()
    ids = [r["intent_id"] for r in pending]
    assert ids == ["i1"]


# ── ユニバース upsert のエッジケース ─────────────────────────────────────────


def test_universe_upsert_updates_status(repo: LedgerRepository):
    """同じ銘柄を upsert すると status が更新される。"""
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.upsert_universe_symbol("US.AAA", status="blocked", reason="earnings")
    assert repo.list_active_universe() == []
    row = repo.conn.execute("SELECT * FROM universe WHERE symbol='US.AAA'").fetchone()
    assert row["status"] == "blocked"
    assert row["reason"] == "earnings"


def test_universe_empty_list(repo: LedgerRepository):
    """空の DB に対する list_active_universe は空リストを返す。"""
    assert repo.list_active_universe() == []


def test_universe_upsert_multiple_and_order(repo: LedgerRepository):
    """複数銘柄は symbol 順にソートされて返される。"""
    repo.upsert_universe_symbol("US.ZZZ", status="active")
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.upsert_universe_symbol("US.MMM", status="active")
    active = repo.list_active_universe()
    symbols = [r["symbol"] for r in active]
    assert symbols == ["US.AAA", "US.MMM", "US.ZZZ"]


def test_universe_protected_flag(repo: LedgerRepository):
    """protected フラグが保存され、更新時も維持される。"""
    repo.upsert_universe_symbol("US.AAA", status="active", protected=1)
    row = repo.conn.execute(
        "SELECT protected FROM universe WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["protected"] == 1


# ── 銘柄コード正規化 ─────────────────────────────────────────────────────────


def test_insert_intent_normalizes_symbol(repo: LedgerRepository):
    """insert_intent は bare ticker を US. 付きに正規化する。"""
    repo.insert_intent("i1", "2026-07-08", "AAPL", "BUY", 1)
    row = repo.conn.execute(
        "SELECT symbol FROM intents WHERE intent_id='i1'"
    ).fetchone()
    assert row["symbol"] == "US.AAPL"


def test_insert_intent_normalizes_lowercase(repo: LedgerRepository):
    """小文字銘柄コードも大文字 + US. 付きに正規化される。"""
    repo.insert_intent("i1", "2026-07-08", "aapl", "BUY", 1)
    row = repo.conn.execute(
        "SELECT symbol FROM intents WHERE intent_id='i1'"
    ).fetchone()
    assert row["symbol"] == "US.AAPL"


def test_insert_order_normalizes_symbol(repo: LedgerRepository):
    """insert_order は bare ticker を正規化する。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", "ord-1", "aaa", "BUY", 1, 50.0)
    row = repo.conn.execute(
        "SELECT symbol FROM orders WHERE id=?", (order_id,)
    ).fetchone()
    assert row["symbol"] == "US.AAA"


def test_apply_fill_normalizes_symbol(repo: LedgerRepository):
    """apply_fill_to_position は bare ticker を正規化する。"""
    repo.apply_fill_to_position("AAPL", "BUY", 1, 100.0)
    positions = repo.get_open_positions()
    assert positions[0]["symbol"] == "US.AAPL"


def test_universe_upsert_normalizes_symbol(repo: LedgerRepository):
    """upsert_universe_symbol は bare ticker を正規化する。"""
    repo.upsert_universe_symbol("aapl", status="active")
    active = repo.list_active_universe()
    assert active[0]["symbol"] == "US.AAPL"


def test_market_flag_normalizes_symbol(repo: LedgerRepository):
    """insert_market_flag は symbol を正規化する（None のまま）。"""
    repo.insert_market_flag("price_spike", symbol="spy", severity="warning")
    row = repo.conn.execute(
        "SELECT symbol FROM market_flags WHERE kind='price_spike'"
    ).fetchone()
    assert row["symbol"] == "US.SPY"


def test_market_flag_none_symbol_stays_none(repo: LedgerRepository):
    """insert_market_flag で symbol=None は None のまま。"""
    repo.insert_market_flag("session_closed", symbol=None)
    row = repo.conn.execute(
        "SELECT symbol FROM market_flags WHERE kind='session_closed'"
    ).fetchone()
    assert row["symbol"] is None


def test_insert_intent_rejects_empty_symbol(repo: LedgerRepository):
    """空文字銘柄コードは ValueError。"""
    with pytest.raises(ValueError, match="empty"):
        repo.insert_intent("i1", "2026-07-08", "", "BUY", 1)


def test_insert_intent_rejects_non_us_prefix(repo: LedgerRepository):
    """US. 以外の市場プレフィックスは ValueError。"""
    with pytest.raises(ValueError, match="unsupported market"):
        repo.insert_intent("i1", "2026-07-08", "HK.00700", "BUY", 1)


# ── pending 固定（status 引数削除） ─────────────────────────────────────────


def test_insert_intent_always_pending(repo: LedgerRepository):
    """insert_intent は常に pending 状態で作成される。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    row = repo.conn.execute(
        "SELECT status FROM intents WHERE intent_id='i1'"
    ).fetchone()
    assert row["status"] == "pending"


def test_insert_intent_has_no_status_param(repo: LedgerRepository):
    """insert_intent に status 引数を渡すと TypeError。"""
    with pytest.raises(TypeError):
        repo.insert_intent(  # type: ignore[call-arg]
            "i1", "2026-07-08", "US.AAA", "BUY", 1, status="filled"
        )


# ── 数量の整数制約 ───────────────────────────────────────────────────────────


def test_insert_intent_rejects_float_qty(repo: LedgerRepository):
    """float qty は ValueError。"""
    with pytest.raises(ValueError, match="integer"):
        repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 0.5)  # type: ignore[arg-type]


def test_insert_intent_rejects_zero_qty(repo: LedgerRepository):
    """qty=0 は ValueError。"""
    with pytest.raises(ValueError, match="positive"):
        repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 0)


def test_insert_intent_rejects_negative_qty(repo: LedgerRepository):
    """負の qty は ValueError。"""
    with pytest.raises(ValueError, match="positive"):
        repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", -1)


def test_insert_intent_rejects_bool_qty(repo: LedgerRepository):
    """bool qty（True=1）は ValueError。"""
    with pytest.raises(ValueError, match="integer"):
        repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", True)  # type: ignore[arg-type]


def test_insert_fill_rejects_float_qty(repo: LedgerRepository):
    """insert_fill に float qty は ValueError。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", "ord-1", "US.AAA", "BUY", 1, 50.0)
    with pytest.raises(ValueError, match="integer"):
        repo.insert_fill(order_id, 0.5, 50.0)  # type: ignore[arg-type]


def test_db_rejects_non_integer_qty_via_check(repo: LedgerRepository):
    """DB CHECK 制約が整数以外の qty を拒否する。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    # CHECK 制約をバイパスして直接 float を挿入しようとすると失敗
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute(
            "INSERT INTO intents (intent_id, trade_date, symbol, side, qty) "
            "VALUES ('i2', '2026-07-08', 'US.AAA', 'BUY', 0.5)"
        )


def test_db_rejects_zero_qty_via_check(repo: LedgerRepository):
    """DB CHECK 制約が qty=0 を拒否する。"""
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute(
            "INSERT INTO intents (intent_id, trade_date, symbol, side, qty) "
            "VALUES ('i1', '2026-07-08', 'US.AAA', 'BUY', 0)"
        )


# ── 重複抑制（dedup index） ─────────────────────────────────────────────────


def test_dedup_blocks_duplicate_active_intent(repo: LedgerRepository):
    """同一 dedup key の active intent は IntegrityError。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1, reason_code="signal")
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_intent("i2", "2026-07-08", "US.AAA", "BUY", 1, reason_code="signal")


def test_dedup_allows_different_symbol(repo: LedgerRepository):
    """異なる銘柄は重複抑制されない。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.insert_intent("i2", "2026-07-08", "US.BBB", "BUY", 1)


def test_dedup_allows_different_reason_code(repo: LedgerRepository):
    """異なる reason_code は重複抑制されない。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1, reason_code="signal_a")
    repo.insert_intent("i2", "2026-07-08", "US.AAA", "BUY", 1, reason_code="signal_b")


def test_dedup_allows_different_trade_date(repo: LedgerRepository):
    """異なる trade_date は重複抑制されない。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.insert_intent("i2", "2026-07-09", "US.AAA", "BUY", 1)


def test_dedup_allows_different_side(repo: LedgerRepository):
    """異なる side は重複抑制されない。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.insert_intent(
        "i2", "2026-07-08", "US.AAA", "SELL", 1, reason_code="forced_drawdown"
    )


def test_dedup_allows_after_terminal_status(repo: LedgerRepository):
    """終端状態後は同一 dedup key で再投入可能。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted")
    repo.update_intent_status("i1", "rejected")
    # rejected 後に再投入
    repo.insert_intent("i2", "2026-07-08", "US.AAA", "BUY", 1)
    assert len(repo.list_pending_intents()) == 1


def test_dedup_null_policy_id_treated_as_none(repo: LedgerRepository):
    """policy_id=NULL 同士は同一 dedup key として扱われる。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "SELL", 1, reason_code="forced")
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_intent(
            "i2", "2026-07-08", "US.AAA", "SELL", 1, reason_code="forced"
        )


def test_dedup_different_policy_id_allowed(repo: LedgerRepository):
    """異なる policy_id は重複抑制されない。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1, policy_id="p1")
    repo.insert_intent("i2", "2026-07-08", "US.AAA", "BUY", 1, policy_id="p2")


def test_dedup_normalizes_symbol_before_check(repo: LedgerRepository):
    """正規化後に同一銘柄とみなされる場合は重複抑制される。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_intent("i2", "2026-07-08", "aaa", "BUY", 1)


# ── record_fill（トランザクション約定反映） ─────────────────────────────────


def _setup_submitted_buy(
    repo: LedgerRepository,
    intent_id: str = "i1",
    symbol: str = "US.AAA",
    qty: int = 2,
    px: float = 100.0,
) -> int:
    """submitted 状態の BUY intent + order を作成し、order_id を返す。"""
    repo.insert_intent(intent_id, "2026-07-08", symbol, "BUY", qty, limit_price=px)
    repo.update_intent_status(intent_id, "submitted", broker_order_id="ord-1")
    return repo.insert_order(intent_id, "ord-1", symbol, "BUY", qty, px)


def test_record_fill_complete_fill(repo: LedgerRepository):
    """record_fill: 完全約定で intent が filled に遷移する。"""
    order_id = _setup_submitted_buy(repo, qty=2)
    status = repo.record_fill(order_id, 2, 100.0)
    assert status == "filled"

    intent = repo.conn.execute(
        "SELECT status FROM intents WHERE intent_id='i1'"
    ).fetchone()
    assert intent["status"] == "filled"

    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["qty"] == 2
    assert positions[0]["avg_cost"] == 100.0

    order = repo.conn.execute(
        "SELECT status FROM orders WHERE id=?", (order_id,)
    ).fetchone()
    assert order["status"] == "filled"


def test_record_fill_partial_fill_stays_submitted(repo: LedgerRepository):
    """record_fill: 部分約定では intent は submitted のまま。"""
    order_id = _setup_submitted_buy(repo, qty=3)
    status = repo.record_fill(order_id, 1, 100.0)
    assert status == "submitted"

    intent = repo.conn.execute(
        "SELECT status FROM intents WHERE intent_id='i1'"
    ).fetchone()
    assert intent["status"] == "submitted"

    order = repo.conn.execute(
        "SELECT status FROM orders WHERE id=?", (order_id,)
    ).fetchone()
    assert order["status"] == "partially_filled"

    filled, total = repo.get_fill_progress("i1")
    assert filled == 1
    assert total == 3


def test_record_fill_multiple_partial_then_complete(repo: LedgerRepository):
    """record_fill: 複数回の部分約定後に完全約定で filled に遷移する。"""
    order_id = _setup_submitted_buy(repo, qty=3)
    assert repo.record_fill(order_id, 1, 100.0) == "submitted"
    assert repo.record_fill(order_id, 1, 105.0) == "submitted"
    assert repo.record_fill(order_id, 1, 110.0) == "filled"

    positions = repo.get_open_positions()
    assert positions[0]["qty"] == 3
    # 加重平均 = (1*100 + 1*105 + 1*110) / 3 = 105
    assert positions[0]["avg_cost"] == pytest.approx(105.0)


def test_record_fill_overfill_raises(repo: LedgerRepository):
    """record_fill: 累積約定数が intent.qty を超えると ValueError。"""
    order_id = _setup_submitted_buy(repo, qty=2)
    repo.record_fill(order_id, 1, 100.0)
    with pytest.raises(ValueError, match="Overfill"):
        repo.record_fill(order_id, 2, 100.0)


def test_record_fill_oversell_rollback(repo: LedgerRepository):
    """record_fill: SELL で建玉不足の場合は全操作が rollback される。"""
    # BUY intent で position を作る
    order_id_buy = _setup_submitted_buy(repo, "i-buy", qty=1)
    repo.record_fill(order_id_buy, 1, 100.0)

    # SELL intent を作成（qty=2 だが position は 1 のみ）
    repo.insert_intent("i-sell", "2026-07-08", "US.AAA", "SELL", 2)
    repo.update_intent_status("i-sell", "submitted", broker_order_id="ord-sell")
    order_id_sell = repo.insert_order("i-sell", "ord-sell", "US.AAA", "SELL", 2, 105.0)

    with pytest.raises(ValueError, match="Oversell"):
        repo.record_fill(order_id_sell, 2, 105.0)

    # rollback 確認: fills に何も追加されていない
    fills_count = repo.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    assert fills_count == 1  # BUY の fill のみ

    # intent は submitted のまま
    sell_intent = repo.conn.execute(
        "SELECT status FROM intents WHERE intent_id='i-sell'"
    ).fetchone()
    assert sell_intent["status"] == "submitted"

    # position は 1 のまま
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 1


def test_record_fill_order_not_found_raises(repo: LedgerRepository):
    """record_fill: 存在しない order_id は ValueError。"""
    with pytest.raises(ValueError, match="Order not found"):
        repo.record_fill(999, 1, 100.0)


def test_record_fill_intent_not_submitted_raises(repo: LedgerRepository):
    """record_fill: intent が submitted 以外の場合は ValueError。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", "ord-1", "US.AAA", "BUY", 1, 50.0)
    with pytest.raises(ValueError, match="must be 'submitted'"):
        repo.record_fill(order_id, 1, 50.0)


def test_record_fill_float_qty_raises(repo: LedgerRepository):
    """record_fill: float qty は ValueError。"""
    order_id = _setup_submitted_buy(repo, qty=1)
    with pytest.raises(ValueError, match="integer"):
        repo.record_fill(order_id, 0.5, 100.0)  # type: ignore[arg-type]


def test_record_fill_atomicity_on_oversell(repo: LedgerRepository):
    """record_fill: oversell 時に fill が残らない（トランザクション rollback）。"""
    # position なしで SELL intent を作成
    repo.insert_intent("i-sell", "2026-07-08", "US.XYZ", "SELL", 1)
    repo.update_intent_status("i-sell", "submitted", broker_order_id="ord-1")
    order_id = repo.insert_order("i-sell", "ord-1", "US.XYZ", "SELL", 1, 100.0)

    with pytest.raises(ValueError, match="no open position"):
        repo.record_fill(order_id, 1, 100.0)

    # fill が残っていない
    fills_count = repo.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    assert fills_count == 0


# ── update_order_status ─────────────────────────────────────────────────────


def test_update_order_status_basic(repo: LedgerRepository):
    """update_order_status: status が更新される。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", "ord-1", "US.AAA", "BUY", 1, 50.0)
    repo.update_order_status(order_id, "filled")
    row = repo.conn.execute(
        "SELECT status FROM orders WHERE id=?", (order_id,)
    ).fetchone()
    assert row["status"] == "filled"


def test_update_order_status_with_broker_id(repo: LedgerRepository):
    """update_order_status: broker_order_id も更新される。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", None, "US.AAA", "BUY", 1, 50.0)
    repo.update_order_status(order_id, "submitted", broker_order_id="ord-xyz")
    row = repo.conn.execute(
        "SELECT status, broker_order_id FROM orders WHERE id=?", (order_id,)
    ).fetchone()
    assert row["status"] == "submitted"
    assert row["broker_order_id"] == "ord-xyz"


def test_update_order_status_not_found_raises(repo: LedgerRepository):
    """update_order_status: 存在しない order_id は ValueError。"""
    with pytest.raises(ValueError, match="Order not found"):
        repo.update_order_status(999, "filled")


# ── get_fill_progress ───────────────────────────────────────────────────────


def test_get_fill_progress_no_fills(repo: LedgerRepository):
    """get_fill_progress: 約定なしの場合 (0, qty) を返す。"""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 3)
    filled, total = repo.get_fill_progress("i1")
    assert filled == 0
    assert total == 3


def test_get_fill_progress_partial(repo: LedgerRepository):
    """get_fill_progress: 部分約定の進捗を返す。"""
    order_id = _setup_submitted_buy(repo, qty=3)
    repo.record_fill(order_id, 1, 100.0)
    filled, total = repo.get_fill_progress("i1")
    assert filled == 1
    assert total == 3


def test_get_fill_progress_complete(repo: LedgerRepository):
    """get_fill_progress: 完全約定後は (qty, qty) を返す。"""
    order_id = _setup_submitted_buy(repo, qty=2)
    repo.record_fill(order_id, 2, 100.0)
    filled, total = repo.get_fill_progress("i1")
    assert filled == 2
    assert total == 2


def test_get_fill_progress_not_found_raises(repo: LedgerRepository):
    """get_fill_progress: 存在しない intent_id は ValueError。"""
    with pytest.raises(ValueError, match="Intent not found"):
        repo.get_fill_progress("nonexistent")


# ── ジョブ実行追跡 ───────────────────────────────────────────────────────────


class TestJobRuns:
    """job_runs テーブルと LedgerRepository のジョブ実行追跡メソッドのテスト。"""

    def test_start_job_run_inserts_running_row(self, repo: LedgerRepository):
        """start_job_run: running 状態の行が挿入され、ID が返される。"""
        job_id = repo.start_job_run("research", "run-2026-07-21")
        row = repo.conn.execute(
            "SELECT * FROM job_runs WHERE id=?", (job_id,)
        ).fetchone()
        assert row["job_name"] == "research"
        assert row["run_id"] == "run-2026-07-21"
        assert row["status"] == "running"
        assert row["finished_at"] is None

    def test_job_run_start_and_finish_success(self, repo: LedgerRepository):
        """start_job_run → finish_job_run で success 状態に遷移する。"""
        job_id = repo.start_job_run("research", "run-1")
        repo.finish_job_run(job_id, "success")
        row = repo.conn.execute(
            "SELECT * FROM job_runs WHERE id=?", (job_id,)
        ).fetchone()
        assert row["status"] == "success"
        assert row["finished_at"] is not None

    def test_finish_job_run_success(self, repo: LedgerRepository):
        """finish_job_run: running -> success に遷移し finished_at が設定される。"""
        job_id = repo.start_job_run("measure", "run-1")
        repo.finish_job_run(job_id, "success")
        row = repo.conn.execute(
            "SELECT * FROM job_runs WHERE id=?", (job_id,)
        ).fetchone()
        assert row["status"] == "success"
        assert row["finished_at"] is not None
        assert row["error_json"] is None

    def test_finish_job_run_already_finished_raises(self, repo: LedgerRepository):
        """finish_job_run: 既に終了した行に対しては ValueError。"""
        job_id = repo.start_job_run("improve", "run-1")
        repo.finish_job_run(job_id, "success")
        with pytest.raises(ValueError, match="already finished"):
            repo.finish_job_run(job_id, "failed")

    def test_job_run_finish_failed_with_error(self, repo: LedgerRepository):
        """finish_job_run: failed 時に error_json を保存する。"""
        job_id = repo.start_job_run("policy", "run-1")
        repo.finish_job_run(job_id, "failed", error_json='{"error":"test"}')
        row = repo.conn.execute(
            "SELECT * FROM job_runs WHERE id=?", (job_id,)
        ).fetchone()
        assert row["status"] == "failed"
        assert row["error_json"] == '{"error":"test"}'
        assert row["finished_at"] is not None

    def test_finish_job_run_invalid_status_raises(self, repo: LedgerRepository):
        """finish_job_run: success/failed 以外は ValueError。"""
        job_id = repo.start_job_run("research", "run-1")
        with pytest.raises(ValueError, match="Invalid status"):
            repo.finish_job_run(job_id, "running")

    def test_get_job_runs_by_run_id(self, repo: LedgerRepository):
        """get_job_runs: 同一 run_id のジョブを started_at 順に返す。"""
        repo.start_job_run("research", "batch-1")
        repo.start_job_run("policy", "batch-1")
        repo.start_job_run("measure", "batch-2")
        rows = repo.get_job_runs("batch-1")
        assert len(rows) == 2
        assert [r["job_name"] for r in rows] == ["research", "policy"]


# ── Research 読み取りヘルパー ────────────────────────────────────────────────


class TestResearchHelpers:
    """has_observations / has_decisions / list_observations / list_recent_market_flags のテスト。"""

    def test_has_observations_true_after_insert(self, repo: LedgerRepository):
        """has_observations: observations 挿入後に True を返す。"""
        assert repo.has_observations("2026-07-08") is False
        repo.insert_observation("2026-07-08", payload_json='{"x": 1}')
        assert repo.has_observations("2026-07-08") is True

    def test_has_observations_ignores_market_snapshots(self, repo: LedgerRepository):
        """has_observations: market_snapshots は観測数にカウントしない。"""
        repo.insert_market_snapshots(
            "cycle-1", "2026-07-08", [("US.AAA", 100.0, False)]
        )
        assert repo.has_observations("2026-07-08") is False

    def test_has_observations_false_empty(self, repo: LedgerRepository):
        """has_observations: observations がない場合は False を返す。"""
        assert repo.has_observations("2026-07-08") is False

    def test_has_decisions_true_after_intent(self, repo: LedgerRepository):
        """has_decisions: intent 挿入後に True を返す。"""
        assert repo.has_decisions("2026-07-08") is False
        repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
        assert repo.has_decisions("2026-07-08") is True

    def test_has_decisions_true_after_hold_decision(self, repo: LedgerRepository):
        """has_decisions: hold_decision 挿入後に True を返す。"""
        assert repo.has_decisions("2026-07-08") is False
        repo.insert_hold_decision("2026-07-08", "no_signal")
        assert repo.has_decisions("2026-07-08") is True

    def test_has_decisions_false_empty(self, repo: LedgerRepository):
        """has_decisions: intents と hold_decisions がない場合は False を返す。"""
        assert repo.has_decisions("2026-07-08") is False

    def test_list_observations(self, repo: LedgerRepository):
        """list_observations: trade_date 指定で時系列降順に返す。"""
        repo.conn.execute(
            "INSERT INTO observations (trade_date, payload_json, ts) VALUES (?, ?, ?)",
            ("2026-07-08", '{"n": 1}', "2026-07-08T10:00:00+09:00"),
        )
        repo.conn.execute(
            "INSERT INTO observations (trade_date, payload_json, ts) VALUES (?, ?, ?)",
            ("2026-07-08", '{"n": 2}', "2026-07-08T11:00:00+09:00"),
        )
        repo.conn.execute(
            "INSERT INTO observations (trade_date, payload_json, ts) VALUES (?, ?, ?)",
            ("2026-07-09", '{"n": 3}', "2026-07-09T10:00:00+09:00"),
        )
        rows = repo.list_observations("2026-07-08")
        assert len(rows) == 2
        assert [r["payload_json"] for r in rows] == ['{"n": 2}', '{"n": 1}']

    def test_list_recent_market_flags(self, repo: LedgerRepository):
        """list_recent_market_flags: 最新の市場フラグを時系列降順で返す。"""
        repo.conn.execute(
            "INSERT INTO market_flags (kind, severity, ts) VALUES (?, ?, ?)",
            ("price_spike", "warning", "2026-07-08T10:00:00+09:00"),
        )
        repo.conn.execute(
            "INSERT INTO market_flags (kind, severity, ts) VALUES (?, ?, ?)",
            ("session_closed", "info", "2026-07-08T11:00:00+09:00"),
        )
        rows = repo.list_recent_market_flags(limit=5)
        assert len(rows) == 2
        assert rows[0]["kind"] == "session_closed"
        assert rows[1]["kind"] == "price_spike"

    def test_get_active_policy_version(self, repo: LedgerRepository):
        """get_active_policy_version: 最新の active バージョンを返す。"""
        repo.upsert_policy("p1", 1, "active", capital_share=0.2)
        repo.upsert_policy("p1", 2, "active", capital_share=0.3)
        repo.upsert_policy("p1", 3, "paused", capital_share=0.4)
        result = repo.get_active_policy_version("p1")
        assert result == (2, 0.3)

    def test_get_active_policy_version_none(self, repo: LedgerRepository):
        """get_active_policy_version: active がない policy_id は None。"""
        repo.upsert_policy("p1", 1, "proposed", capital_share=0.2)
        assert repo.get_active_policy_version("p1") is None
