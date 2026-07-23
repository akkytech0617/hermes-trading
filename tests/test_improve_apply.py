"""WP7 / M4 + M5: safe / dangerous improvement の原子適用と禁止テスト。"""

from __future__ import annotations

import pytest

from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


def _seed_active_policy(
    repo: LedgerRepository,
    policy_id: str = "P1",
    version: int = 1,
    capital_share: float = 0.05,
) -> None:
    repo.upsert_policy(
        policy_id=policy_id,
        version=version,
        status="active",
        hypothesis="initial",
        capital_share=capital_share,
    )


def _make_safe_proposal(
    repo: LedgerRepository,
    *,
    new_cap: float = 0.06,
) -> int:
    """capital_share_bump の safe improvement 提案を作って id を返す。"""
    info = repo.get_active_policy_version("P1")
    assert info is not None
    cur_ver, _ = info
    before = {
        "policy_id": "P1",
        "version": cur_ver,
        "capital_share": 0.05,
    }
    after = {
        "policy_id": "P1",
        "version": cur_ver + 1,
        "capital_share": new_cap,
        "hypothesis": "bumped",
        "params": {"one_trade_cap": 0.05},
    }
    return repo.insert_safe_improvement_proposal(
        analysis="test bump",
        before_json=before,
        after_json=after,
        change_class="safe",
        trade_date="2026-07-22",
    )


def test_m4_safe_apply_creates_new_active_and_supersedes_old(
    repo: LedgerRepository,
) -> None:
    """M4: safe improvement を適用すると新 version が active、 旧 version
    が superseded になる。"""
    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    proposal_id = _make_safe_proposal(repo, new_cap=0.06)
    status = repo.apply_safe_improvement(proposal_id)
    assert status == "applied"

    # 新 version=2 が active になっている
    new_row = repo._conn.execute(
        "SELECT status, capital_share FROM policies WHERE policy_id='P1' AND version=2"
    ).fetchone()
    assert new_row["status"] == "active"
    assert float(new_row["capital_share"]) == pytest.approx(0.06)

    # 旧 version=1 は superseded
    old_row = repo._conn.execute(
        "SELECT status FROM policies WHERE policy_id='P1' AND version=1"
    ).fetchone()
    assert old_row["status"] == "superseded"

    # improvements 行は applied
    imp = repo._conn.execute(
        "SELECT apply_status FROM improvements WHERE id=?", (proposal_id,)
    ).fetchone()
    assert imp["apply_status"] == "applied"


def test_m4_safe_apply_then_rollback_restores_state(
    repo: LedgerRepository,
) -> None:
    """M4: 適用後の safe improvement は rollback で before の状態に戻る。"""
    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    proposal_id = _make_safe_proposal(repo, new_cap=0.06)
    assert repo.apply_safe_improvement(proposal_id) == "applied"
    assert repo.rollback_improvement(proposal_id) == "rolled_back"

    # 旧 version=1 が active に戻る
    old = repo._conn.execute(
        "SELECT status, capital_share FROM policies WHERE policy_id='P1' AND version=1"
    ).fetchone()
    assert old["status"] == "active"
    assert float(old["capital_share"]) == pytest.approx(0.05)

    # 新 version=2 は superseded に戻る
    new = repo._conn.execute(
        "SELECT status FROM policies WHERE policy_id='P1' AND version=2"
    ).fetchone()
    assert new["status"] == "superseded"

    imp = repo._conn.execute(
        "SELECT apply_status FROM improvements WHERE id=?", (proposal_id,)
    ).fetchone()
    assert imp["apply_status"] == "rolled_back"


def test_m4_dangerous_apply_is_rejected(repo: LedgerRepository) -> None:
    """M5: dangerous change_class の improvement は apply で拒否され、
    apply_status='awaiting_human' を維持する。"""
    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    info = repo.get_active_policy_version("P1")
    cur_ver, _ = info
    before = {
        "policy_id": "P1",
        "version": cur_ver,
        "capital_share": 0.05,
    }
    after = {
        "policy_id": "P1",
        "version": cur_ver + 1,
        "status": "paused",
    }
    proposal_id = repo.insert_safe_improvement_proposal(
        analysis="retire policy",
        before_json=before,
        after_json=after,
        change_class="dangerous",
        trade_date="2026-07-22",
    )
    status = repo.apply_safe_improvement(proposal_id)
    assert status == "skipped_non_safe"

    # 旧 version はそのまま active、新 version は作られない
    rows = list(
        repo._conn.execute(
            "SELECT version, status FROM policies WHERE policy_id='P1'"
        ).fetchall()
    )
    assert len(rows) == 1
    assert rows[0]["version"] == 1
    assert rows[0]["status"] == "active"

    imp = repo._conn.execute(
        "SELECT apply_status FROM improvements WHERE id=?", (proposal_id,)
    ).fetchone()
    assert imp["apply_status"] == "pending"


def test_m5_double_apply_is_skipped(repo: LedgerRepository) -> None:
    """apply を 2 回呼んでも 2 回目は skipped_not_pending になる。"""
    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    proposal_id = _make_safe_proposal(repo, new_cap=0.06)
    assert repo.apply_safe_improvement(proposal_id) == "applied"
    assert repo.apply_safe_improvement(proposal_id) == "skipped_not_pending"


def test_m5_classify_improvement_change_rules() -> None:
    """classify_improvement_change の safe / dangerous 分岐検証。"""
    assert (
        LedgerRepository.classify_improvement_change({"dangerous": True}) == "dangerous"
    )
    assert (
        LedgerRepository.classify_improvement_change({"action": "retire_policy"})
        == "dangerous"
    )
    assert (
        LedgerRepository.classify_improvement_change(
            {"action": "capital_share_bump", "delta": 0.10}
        )
        == "dangerous"
    )
    assert (
        LedgerRepository.classify_improvement_change(
            {"action": "capital_share_bump", "delta": 0.01}
        )
        == "safe"
    )
    assert LedgerRepository.classify_improvement_change({}) == "safe"


def test_m5_rollback_unapplied_returns_safely(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    proposal_id = _make_safe_proposal(repo, new_cap=0.06)
    # apply しないまま rollback
    assert repo.rollback_improvement(proposal_id) == "skipped_not_applied"


def test_m5_unknown_improvement_raises(repo: LedgerRepository) -> None:
    with pytest.raises(ValueError):
        repo.apply_safe_improvement(99999)
    with pytest.raises(ValueError):
        repo.rollback_improvement(99999)


def test_delta_bypass_classified_as_dangerous_without_delta(
    repo: LedgerRepository,
) -> None:
    """delta フィールドを省略して new_capital_share のみで大きな変更を
    指定した場合、propose_improvement が実際の差分から dangerous と判定
    することを検証する (P1 #4 修正)。"""
    from trade_core.improve.contract import propose_improvement

    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    # delta 省略、new_capital_share=0.5 (0.45 増分 → dangerous)
    proposal = propose_improvement(
        repo,
        trade_date="2026-07-22",
        changes={
            "action": "capital_share_bump",
            "policy_id": "P1",
            "new_capital_share": 0.5,
        },
        analysis="large bump without delta",
    )
    assert proposal.change_class == "dangerous"


def test_rollback_preserves_hypothesis_and_params(
    repo: LedgerRepository,
) -> None:
    """rollback 後に元の hypothesis と params が復元されることを検証する
    (P1 #5 修正)。"""
    from trade_core.improve.contract import (
        apply_improvement,
        propose_improvement,
        rollback_improvement,
    )

    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)
    # 元の hypothesis を確認
    row = repo._conn.execute(
        "SELECT hypothesis, params_json FROM policies "
        "WHERE policy_id='P1' AND version=1"
    ).fetchone()
    original_hypothesis = str(row["hypothesis"])

    # safe 提案を作成して適用
    proposal = propose_improvement(
        repo,
        trade_date="2026-07-22",
        changes={
            "action": "capital_share_bump",
            "policy_id": "P1",
            "new_capital_share": 0.06,
            "new_hypothesis": "modified hypothesis",
            "delta": 0.01,
        },
        analysis="safe bump",
    )
    assert proposal.change_class == "safe"
    apply_outcome = apply_improvement(repo, proposal.improvement_id)
    assert apply_outcome.status == "applied"

    # 新 version の hypothesis が変更されていることを確認
    new_row = repo._conn.execute(
        "SELECT hypothesis FROM policies WHERE policy_id='P1' AND version=2"
    ).fetchone()
    assert str(new_row["hypothesis"]) == "modified hypothesis"

    # rollback
    rollback_outcome = rollback_improvement(repo, proposal.improvement_id)
    assert rollback_outcome.status == "rolled_back"

    # 旧 version が active に戻り、hypothesis が復元されていることを確認
    restored_row = repo._conn.execute(
        "SELECT status, hypothesis FROM policies WHERE policy_id='P1' AND version=1"
    ).fetchone()
    assert restored_row["status"] == "active"
    assert str(restored_row["hypothesis"]) == original_hypothesis


def test_apply_rejects_stale_before_json(
    repo: LedgerRepository,
) -> None:
    """old_version が既に active でない場合 (stale before)、apply が
    拒否されることを検証する (P2 修正)。"""
    _seed_active_policy(repo, "P1", version=1, capital_share=0.05)

    # 1回目の improvement を作成して適用 (version 1 → 2)
    proposal1_id = _make_safe_proposal(repo, new_cap=0.06)
    assert repo.apply_safe_improvement(proposal1_id) == "applied"

    # 2回目の improvement (before は version 1 を参照 = stale)
    # before_json を手動で作って version 1 を参照させる
    proposal2_id = repo.insert_safe_improvement_proposal(
        analysis="stale proposal",
        before_json={"policy_id": "P1", "version": 1, "capital_share": 0.05},
        after_json={
            "policy_id": "P1",
            "version": 3,
            "capital_share": 0.07,
            "hypothesis": "third version",
            "params": {},
        },
        change_class="safe",
        trade_date="2026-07-22",
    )
    # version 1 は既に superseded なので stale_before で拒否される
    result = repo.apply_safe_improvement(proposal2_id)
    assert result == "stale_before"

    # version 1 が superseded のままで active が重複していないことを確認
    active_rows = repo._conn.execute(
        "SELECT version FROM policies WHERE policy_id='P1' AND status='active'"
    ).fetchall()
    assert len(active_rows) == 1
