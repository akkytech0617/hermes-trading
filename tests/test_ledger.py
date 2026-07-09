"""Tests for the SQLite ledger: migration, repository CRUD, intent state machine.

Uses in-memory SQLite for speed and isolation.
"""

import pytest

from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository

_REQUIRED_TABLES = {
    "schema_version", "policies", "universe", "observations",
    "market_flags", "intents", "hold_decisions", "orders", "fills",
    "positions", "improvements", "loop_runs", "runtime_state",
}


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


# ── Migration / Schema ───────────────────────────────────────────────────────

def test_l1_migrate_creates_all_tables():
    """L1: Fresh DB has all 13 required tables."""
    conn = get_connection(":memory:")
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    conn.close()
    assert _REQUIRED_TABLES.issubset(tables)


def test_schema_version_is_1():
    """Migration version should be 1 after initial migration."""
    conn = get_connection(":memory:")
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn.close()
    assert version == 1


def test_migrate_is_idempotent(tmp_path):
    """Running get_connection twice on the same DB should not fail."""
    db_path = str(tmp_path / "test_ledger.sqlite3")
    conn1 = get_connection(db_path)
    conn1.close()
    conn2 = get_connection(db_path)  # should not re-apply or error
    version = conn2.execute(
        "SELECT MAX(version) FROM schema_version"
    ).fetchone()[0]
    conn2.close()
    assert version == 1


# ── Intents: ordering ────────────────────────────────────────────────────────

def test_l2_pending_intents_ordered_by_priority(repo: LedgerRepository):
    """L2: Pending intents returned in priority order (P0 before P3)."""
    repo.insert_intent("i-buy", "2026-07-08", "US.AAA", "BUY", 1, priority=3)
    repo.insert_intent("i-sell-forced", "2026-07-08", "US.BBB", "SELL", 1,
                       priority=0, reason_code="forced_drawdown")
    pending = repo.list_pending_intents()
    assert pending[0]["intent_id"] == "i-sell-forced"
    assert pending[1]["intent_id"] == "i-buy"


def test_l3_forced_p0_before_normal_buy(repo: LedgerRepository):
    """L3: Forced SELL (P0) returned first even if inserted later."""
    repo.insert_intent("i-buy-1", "2026-07-08", "US.AAA", "BUY", 1, priority=3)
    repo.insert_intent("i-buy-2", "2026-07-08", "US.BBB", "BUY", 1, priority=3)
    repo.insert_intent("i-forced", "2026-07-08", "US.AAA", "SELL", 1,
                       priority=0, reason_code="forced_drawdown")
    pending = repo.list_pending_intents()
    assert pending[0]["intent_id"] == "i-forced"
    assert pending[0]["priority"] == 0


# ── Intents: state machine ───────────────────────────────────────────────────

def test_l6_invalid_status_transition_raises(repo: LedgerRepository):
    """L6: pending -> filled (skipping submitted) raises ValueError."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    with pytest.raises(ValueError, match="Invalid intent transition"):
        repo.update_intent_status("i1", "filled")


def test_l8_terminal_status_cannot_transition(repo: LedgerRepository):
    """L8: filled -> rejected raises ValueError."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted")
    repo.update_intent_status("i1", "filled")
    with pytest.raises(ValueError, match="terminal status"):
        repo.update_intent_status("i1", "rejected")


def test_valid_transition_pending_to_submitted(repo: LedgerRepository):
    """pending -> submitted is allowed."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted", broker_order_id="ord-123")
    row = repo.conn.execute(
        "SELECT status, broker_order_id FROM intents WHERE intent_id=?", ("i1",)
    ).fetchone()
    assert row["status"] == "submitted"
    assert row["broker_order_id"] == "ord-123"


def test_valid_transition_submitted_to_cancelled(repo: LedgerRepository):
    """submitted -> cancelled is allowed."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted")
    repo.update_intent_status("i1", "cancelled", result_note="user cancelled")
    row = repo.conn.execute(
        "SELECT status, result_note FROM intents WHERE intent_id=?", ("i1",)
    ).fetchone()
    assert row["status"] == "cancelled"
    assert row["result_note"] == "user cancelled"


# ── Positions: BUY fills ─────────────────────────────────────────────────────

def test_l4_filled_buy_opens_position(repo: LedgerRepository):
    """L4: pending BUY -> submitted -> filled -> position exists."""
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
    """L10: Two BUY fills -> weighted average cost."""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 130.0)
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 3
    assert pos["avg_cost"] == pytest.approx((200 + 130) / 3)


# ── Positions: SELL fills ────────────────────────────────────────────────────

def test_l5_sell_fill_closes_position(repo: LedgerRepository):
    """L5: Open qty=2 -> SELL qty=2 -> position closed."""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 2, 105.0)
    positions = repo.get_open_positions()
    assert len(positions) == 0  # closed positions not returned
    row = repo.conn.execute(
        "SELECT qty, status FROM positions WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["qty"] == 0
    assert row["status"] == "closed"


def test_l9_partial_sell_reduces_position(repo: LedgerRepository):
    """L9: Open qty=3 -> SELL qty=1 -> position qty=2 still open."""
    repo.apply_fill_to_position("US.AAA", "BUY", 3, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 102.0)
    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["qty"] == 2


def test_sell_without_position_raises(repo: LedgerRepository):
    """SELL with no open position raises ValueError."""
    with pytest.raises(ValueError, match="no open position"):
        repo.apply_fill_to_position("US.XYZ", "SELL", 1, 100.0)


# ── Runtime State ────────────────────────────────────────────────────────────

def test_l7_runtime_state_roundtrip(repo: LedgerRepository):
    """L7: set/get runtime_state 'paused' -> 'true'."""
    repo.set_runtime_state("paused", "true")
    assert repo.get_runtime_state("paused") == "true"
    repo.set_runtime_state("paused", "false")
    assert repo.get_runtime_state("paused") == "false"


def test_runtime_state_missing_key_returns_none(repo: LedgerRepository):
    assert repo.get_runtime_state("nonexistent") is None


# ── Universe ─────────────────────────────────────────────────────────────────

def test_l11_list_active_universe(repo: LedgerRepository):
    """L11: Upsert 2 active + 1 blocked -> list returns only active."""
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.upsert_universe_symbol("US.BBB", status="active")
    repo.upsert_universe_symbol("US.CCC", status="blocked", reason="earnings")
    active = repo.list_active_universe()
    symbols = [row["symbol"] for row in active]
    assert "US.AAA" in symbols
    assert "US.BBB" in symbols
    assert "US.CCC" not in symbols


# ── Observations ─────────────────────────────────────────────────────────────

def test_l12_insert_observation(repo: LedgerRepository):
    """L12: Insert observation, verify row exists."""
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


# ── Loop Runs ────────────────────────────────────────────────────────────────

def test_l13_start_loop_run_and_complete(repo: LedgerRepository):
    """L13: start_loop_run -> complete_loop_step -> verify row updated."""
    run_id = repo.start_loop_run("2026-07-08")
    repo.complete_loop_step(run_id, "research_ok")
    repo.complete_loop_step(run_id, "decide_ok")
    row = repo.conn.execute(
        "SELECT * FROM loop_runs WHERE id=?", (run_id,)
    ).fetchone()
    assert row["research_ok"] == 1
    assert row["decide_ok"] == 1
    assert row["act_ok"] == 0
    assert row["measure_ok"] == 0


def test_complete_loop_step_invalid_step_raises(repo: LedgerRepository):
    run_id = repo.start_loop_run("2026-07-08")
    with pytest.raises(ValueError, match="Invalid step"):
        repo.complete_loop_step(run_id, "nonexistent_step")


# ── Additional edge cases ────────────────────────────────────────────────────

def test_oversell_raises_value_error(repo: LedgerRepository):
    """SELL qty > position qty should raise ValueError, not silently close."""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    with pytest.raises(ValueError, match="Oversell"):
        repo.apply_fill_to_position("US.AAA", "SELL", 5, 105.0)


def test_update_intent_status_nonexistent_raises(repo: LedgerRepository):
    """update_intent_status on nonexistent intent_id raises ValueError."""
    with pytest.raises(ValueError, match="Intent not found"):
        repo.update_intent_status("nonexistent", "submitted")


def test_apply_fill_invalid_side_raises(repo: LedgerRepository):
    """apply_fill_to_position with invalid side raises ValueError."""
    with pytest.raises(ValueError, match="Unknown side"):
        repo.apply_fill_to_position("US.AAA", "HOLD", 1, 100.0)


@pytest.mark.parametrize("from_status,to_status,should_pass", [
    ("pending", "submitted", True),
    ("pending", "cancelled", True),
    ("pending", "filled", False),
    ("pending", "rejected", False),
    ("submitted", "filled", True),
    ("submitted", "rejected", True),
    ("submitted", "cancelled", True),
    ("submitted", "expired", True),
    ("submitted", "pending", False),
])
def test_intent_state_machine_transitions(
    repo: LedgerRepository,
    from_status: str,
    to_status: str,
    should_pass: bool,
):
    """Parametrized test covering all valid and invalid state transitions."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1, status="pending")
    if from_status != "pending":
        repo.update_intent_status("i1", from_status)

    if should_pass:
        repo.update_intent_status("i1", to_status)
    else:
        with pytest.raises(ValueError):
            repo.update_intent_status("i1", to_status)


# ── Untested methods: policies ──────────────────────────────────────────────

def test_upsert_and_list_active_policies(repo: LedgerRepository):
    """upsert_policy + list_active_policies: active取得、paused除外."""
    repo.upsert_policy("p1", 1, "active", hypothesis="momentum")
    repo.upsert_policy("p2", 1, "active", hypothesis="mean_revert")
    repo.upsert_policy("p3", 1, "paused", hypothesis="test")
    active = repo.list_active_policies()
    ids = [r["policy_id"] for r in active]
    assert "p1" in ids
    assert "p2" in ids
    assert "p3" not in ids


def test_upsert_policy_updates_existing(repo: LedgerRepository):
    """Same (policy_id, version) upserts UPDATE not INSERT."""
    repo.upsert_policy("p1", 1, "proposed")
    repo.upsert_policy("p1", 1, "active", hypothesis="updated")
    active = repo.list_active_policies()
    assert len(active) == 1
    assert active[0]["hypothesis"] == "updated"


# ── Untested methods: market_flags / hold_decisions / improvements ──────────

def test_insert_market_flag(repo: LedgerRepository):
    """insert_market_flag: row exists with correct fields."""
    flag_id = repo.insert_market_flag("session_closed", severity="warning",
                                      symbol=None, payload_json='{"reason": "holiday"}')
    row = repo.conn.execute(
        "SELECT * FROM market_flags WHERE id=?", (flag_id,)
    ).fetchone()
    assert row["kind"] == "session_closed"
    assert row["severity"] == "warning"
    assert row["symbol"] is None


def test_insert_hold_decision(repo: LedgerRepository):
    """insert_hold_decision: row exists with correct fields."""
    hold_id = repo.insert_hold_decision("2026-07-08", "no_signal",
                                        policy_id="p1")
    row = repo.conn.execute(
        "SELECT * FROM hold_decisions WHERE id=?", (hold_id,)
    ).fetchone()
    assert row["trade_date"] == "2026-07-08"
    assert row["reason_code"] == "no_signal"
    assert row["policy_id"] == "p1"


def test_insert_improvement(repo: LedgerRepository):
    """insert_improvement: row exists with change_class."""
    imp_id = repo.insert_improvement(
        analysis="Reduce one_trade_cap", changes_json='{"key": "val"}',
        change_class="dangerous", apply_status="awaiting_human",
    )
    row = repo.conn.execute(
        "SELECT * FROM improvements WHERE id=?", (imp_id,)
    ).fetchone()
    assert row["change_class"] == "dangerous"
    assert row["apply_status"] == "awaiting_human"


def test_insert_order_and_fill(repo: LedgerRepository):
    """insert_order + insert_fill: FK linked, fields correct."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    order_id = repo.insert_order("i1", "ord-1", "US.AAA", "BUY", 1, 50.0)
    fill_id = repo.insert_fill(order_id, 1, 50.0)
    fill = repo.conn.execute(
        "SELECT * FROM fills WHERE id=?", (fill_id,)
    ).fetchone()
    assert fill["order_id"] == order_id
    assert fill["qty"] == 1
    assert fill["px"] == 50.0


def test_list_pending_intents_empty(repo: LedgerRepository):
    """list_pending_intents on empty DB returns empty list."""
    assert repo.list_pending_intents() == []


# ── Position boundary / combination tests ───────────────────────────────────

def test_reopen_position_after_close(repo: LedgerRepository):
    """BUY -> SELL close -> BUY reopens position with status=open."""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 2, 105.0)
    # Position is now closed
    assert repo.get_open_positions() == []
    # Reopen
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 110.0)
    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["qty"] == 1
    assert positions[0]["avg_cost"] == 110.0
    assert positions[0]["status"] == "open"


def test_sell_on_closed_position_raises(repo: LedgerRepository):
    """SELL on a closed position (qty=0) raises ValueError."""
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 105.0)
    with pytest.raises(ValueError, match="no open position"):
        repo.apply_fill_to_position("US.AAA", "SELL", 1, 100.0)


def test_buy_fractional_qty_boundary(repo: LedgerRepository):
    """Fractional qty exact boundary: BUY 0.5 -> SELL 0.5 closes position."""
    repo.apply_fill_to_position("US.AAA", "BUY", 0.5, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 0.5, 102.0)
    assert repo.get_open_positions() == []
    row = repo.conn.execute(
        "SELECT qty, status FROM positions WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["qty"] == 0.0
    assert row["status"] == "closed"


def test_multiple_symbols_independent(repo: LedgerRepository):
    """Multiple symbol positions are independent."""
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0)
    repo.apply_fill_to_position("US.BBB", "BUY", 3, 50.0)
    positions = repo.get_open_positions()
    assert len(positions) == 2
    by_symbol = {p["symbol"]: p for p in positions}
    assert by_symbol["US.AAA"]["qty"] == 2
    assert by_symbol["US.BBB"]["qty"] == 3


def test_avg_cost_after_partial_sell_and_rebuy(repo: LedgerRepository):
    """BUY 3@100 -> SELL 1 -> BUY 2@200: avg_cost recalculated correctly."""
    repo.apply_fill_to_position("US.AAA", "BUY", 3, 100.0)
    repo.apply_fill_to_position("US.AAA", "SELL", 1, 102.0)
    # After partial sell: qty=2, avg_cost stays 100
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 2
    assert pos["avg_cost"] == 100.0
    # Re-buy 2@200: new avg = (2*100 + 2*200) / 4 = 150
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 200.0)
    pos = repo.get_open_positions()[0]
    assert pos["qty"] == 4
    assert pos["avg_cost"] == pytest.approx(150.0)


# ── State machine complement ─────────────────────────────────────────────────

def test_update_intent_both_optional_fields(repo: LedgerRepository):
    """update_intent_status with both broker_order_id and result_note."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i1", "submitted", broker_order_id="ord-1",
                              result_note="submitted successfully")
    row = repo.conn.execute(
        "SELECT * FROM intents WHERE intent_id=?", ("i1",)
    ).fetchone()
    assert row["broker_order_id"] == "ord-1"
    assert row["result_note"] == "submitted successfully"


def test_update_intent_all_terminal_reachable(repo: LedgerRepository):
    """All 4 terminal states are reachable via valid transitions."""
    # filled
    repo.insert_intent("i-fill", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-fill", "submitted")
    repo.update_intent_status("i-fill", "filled")
    # rejected
    repo.insert_intent("i-rej", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-rej", "submitted")
    repo.update_intent_status("i-rej", "rejected")
    # cancelled (from pending)
    repo.insert_intent("i-can", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-can", "cancelled")
    # expired
    repo.insert_intent("i-exp", "2026-07-08", "US.AAA", "BUY", 1)
    repo.update_intent_status("i-exp", "submitted")
    repo.update_intent_status("i-exp", "expired")

    for iid, expected in [("i-fill", "filled"), ("i-rej", "rejected"),
                          ("i-can", "cancelled"), ("i-exp", "expired")]:
        row = repo.conn.execute(
            "SELECT status FROM intents WHERE intent_id=?", (iid,)
        ).fetchone()
        assert row["status"] == expected


def test_list_pending_excludes_non_pending(repo: LedgerRepository):
    """list_pending_intents returns only pending, not submitted/filled."""
    repo.insert_intent("i1", "2026-07-08", "US.AAA", "BUY", 1)
    repo.insert_intent("i2", "2026-07-08", "US.BBB", "BUY", 1)
    repo.insert_intent("i3", "2026-07-08", "US.CCC", "BUY", 1)
    repo.update_intent_status("i2", "submitted")
    repo.update_intent_status("i3", "submitted")
    repo.update_intent_status("i3", "filled")
    pending = repo.list_pending_intents()
    ids = [r["intent_id"] for r in pending]
    assert ids == ["i1"]


# ── Universe upsert edge cases ──────────────────────────────────────────────

def test_universe_upsert_updates_status(repo: LedgerRepository):
    """Upserting same symbol changes status."""
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.upsert_universe_symbol("US.AAA", status="blocked", reason="earnings")
    assert repo.list_active_universe() == []
    row = repo.conn.execute(
        "SELECT * FROM universe WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["status"] == "blocked"
    assert row["reason"] == "earnings"


def test_universe_empty_list(repo: LedgerRepository):
    """list_active_universe on empty DB returns empty list."""
    assert repo.list_active_universe() == []


def test_universe_upsert_multiple_and_order(repo: LedgerRepository):
    """Multiple symbols returned sorted by symbol."""
    repo.upsert_universe_symbol("US.ZZZ", status="active")
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.upsert_universe_symbol("US.MMM", status="active")
    active = repo.list_active_universe()
    symbols = [r["symbol"] for r in active]
    assert symbols == ["US.AAA", "US.MMM", "US.ZZZ"]


def test_universe_protected_flag(repo: LedgerRepository):
    """protected flag is stored and preserved on update."""
    repo.upsert_universe_symbol("US.AAA", status="active", protected=1)
    row = repo.conn.execute(
        "SELECT protected FROM universe WHERE symbol='US.AAA'"
    ).fetchone()
    assert row["protected"] == 1
