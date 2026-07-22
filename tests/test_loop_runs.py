"""WP7 / M3: loop_runs.completed 自動再計算テスト。"""

from __future__ import annotations

import pytest

from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


def test_m3_completed_false_when_only_research_ok(repo: LedgerRepository):
    """M3: research_ok のみ True のとき completed は 0。"""
    repo.update_loop_step("2026-07-22", "research_ok", True)
    run = repo.get_loop_run("2026-07-22")
    assert run is not None
    assert run["research_ok"] == 1
    assert run["completed"] == 0


def test_m3_completed_true_only_when_all_five_ok(repo: LedgerRepository):
    """M3: 5 step 全部 True で completed=1。一部 False で 0。"""
    steps = ["research_ok", "decide_ok", "act_ok", "measure_ok", "improve_ok"]
    # 4 個 True で completed=0
    for s in steps[:4]:
        repo.update_loop_step("2026-07-22", s, True)
    run = repo.get_loop_run("2026-07-22")
    assert run["completed"] == 0
    # 5 個目で True にして completed=1
    repo.update_loop_step("2026-07-22", steps[4], True)
    run = repo.get_loop_run("2026-07-22")
    assert run["completed"] == 1


def test_m3_completed_back_to_zero_if_a_step_flipped(repo: LedgerRepository):
    """M3: completed=1 状態から 1 step を False にすると completed=0 に戻る。"""
    steps = ["research_ok", "decide_ok", "act_ok", "measure_ok", "improve_ok"]
    for s in steps:
        repo.update_loop_step("2026-07-22", s, True)
    repo.update_loop_step("2026-07-22", "act_ok", False, notes="stale BUY")
    run = repo.get_loop_run("2026-07-22")
    assert run["act_ok"] == 0
    assert run["completed"] == 0
    assert "stale BUY" in (run["notes"] or "")


def test_m3_update_loop_step_creates_run_when_missing(repo: LedgerRepository):
    """get_or_create_loop_run: 既存行が無ければ新規作成。"""
    assert repo.get_loop_run("2026-07-22") is None
    rid = repo.update_loop_step("2026-07-22", "research_ok", True)
    assert isinstance(rid, int)
    assert repo.get_loop_run("2026-07-22") is not None


def test_m3_invalid_step_raises(repo: LedgerRepository):
    with pytest.raises(ValueError):
        repo.update_loop_step("2026-07-22", "bogus_step", True)


def test_compute_act_ok_empty(repo: LedgerRepository):
    assert repo.compute_act_ok("2026-07-22") is True


def test_compute_act_ok_with_pending_intent(repo: LedgerRepository):
    repo.insert_intent(
        intent_id="i-open",
        trade_date="2026-07-21",
        symbol="US.AAA",
        side="BUY",
        qty=1,
        priority=3,
    )
    # 07-21 の pending BUY は翌日の 07-22 act_ok を否定する
    assert repo.compute_act_ok("2026-07-22") is False
    # 当日 (07-21) 自身も pending があれば act_ok は False
    assert repo.compute_act_ok("2026-07-21") is False


def test_compute_act_ok_terminal_states_pass(repo: LedgerRepository):
    repo.insert_intent(
        "i-1",
        "2026-07-21",
        "US.AAA",
        "BUY",
        1,
        priority=3,
    )
    repo.update_intent_status("i-1", "rejected", result_note="x")
    assert repo.compute_act_ok("2026-07-22") is True
