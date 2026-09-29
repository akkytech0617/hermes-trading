"""Improve job 拡張アクションのテスト (2026-09-29 敗北分析ループ実装)。

新規3アクション: update_hypothesis (safe) / universe_adjust (safe,
protected remove は dangerous) / rule_param_update (dangerous)。
"""

from __future__ import annotations

import json

import pytest

from trade_core.improve.contract import (
    apply_improvement,
    propose_improvement,
    rollback_improvement,
)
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
    capital_share: float = 1.0,
    hypothesis: str = "initial hypothesis",
) -> None:
    repo.upsert_policy(
        policy_id=policy_id,
        version=version,
        status="active",
        hypothesis=hypothesis,
        capital_share=capital_share,
    )


# ── update_hypothesis (safe) ────────────────────────────────────────────


def test_update_hypothesis_is_safe_and_applies(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo)
    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "update_hypothesis",
            "policy_id": "P1",
            "new_hypothesis": "momentum + RS-fade exit",
            "analysis": "敗北分析: exit rule 不備",
        },
    )
    assert proposal is not None
    assert proposal.change_class == "safe"

    outcome = apply_improvement(repo, proposal.improvement_id)
    assert outcome.status == "applied"

    row = repo._conn.execute(
        "SELECT hypothesis, capital_share FROM policies "
        "WHERE policy_id='P1' AND status='active'"
    ).fetchone()
    assert row["hypothesis"] == "momentum + RS-fade exit"
    # capital_share は維持される
    assert float(row["capital_share"]) == pytest.approx(1.0)


def test_update_hypothesis_rollback_restores_hypothesis(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo, hypothesis="before text")
    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "update_hypothesis",
            "policy_id": "P1",
            "new_hypothesis": "after text",
        },
    )
    assert proposal is not None
    assert apply_improvement(repo, proposal.improvement_id).status == "applied"
    assert (
        rollback_improvement(repo, proposal.improvement_id).status == "rolled_back"
    )
    row = repo._conn.execute(
        "SELECT hypothesis FROM policies WHERE policy_id='P1' AND status='active'"
    ).fetchone()
    assert row["hypothesis"] == "before text"


# ── universe_adjust (safe / protected remove は dangerous) ──────────────


def test_universe_adjust_add_and_remove_applied(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo)
    repo.upsert_universe_symbol("US.TEST", kind="stock", status="active")

    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "universe_adjust",
            "policy_id": "P1",
            "add": [{"symbol": "US.NEWSYM", "kind": "sector_etf"}],
            "remove": ["US.TEST"],
            "analysis": "RS-fade: 弱セクター除外",
        },
    )
    assert proposal is not None
    assert proposal.change_class == "safe"

    outcome = apply_improvement(repo, proposal.improvement_id)
    assert outcome.status == "applied"

    added = repo._conn.execute(
        "SELECT status, kind FROM universe WHERE symbol='US.NEWSYM'"
    ).fetchone()
    assert added["status"] == "active"
    assert added["kind"] == "sector_etf"

    removed = repo._conn.execute(
        "SELECT status FROM universe WHERE symbol='US.TEST'"
    ).fetchone()
    assert removed["status"] == "blocked"

    # policy version は据え置き (universe のみの変更)
    info = repo.get_active_policy_version("P1")
    assert info is not None and info[0] == 1


def test_universe_adjust_remove_protected_is_dangerous(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo)
    repo.upsert_universe_symbol(
        "US.PROT", kind="stock", status="active", protected=1
    )

    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "universe_adjust",
            "policy_id": "P1",
            "remove": ["US.PROT"],
        },
    )
    assert proposal is not None
    assert proposal.change_class == "dangerous"

    row = repo._conn.execute(
        "SELECT apply_status FROM improvements WHERE id=?",
        (proposal.improvement_id,),
    ).fetchone()
    assert row["apply_status"] == "awaiting_human"

    # dangerous は適用されない
    outcome = apply_improvement(repo, proposal.improvement_id)
    assert outcome.status == "skipped_non_safe"

    # protected 銘柄は active のまま
    r = repo._conn.execute(
        "SELECT status FROM universe WHERE symbol='US.PROT'"
    ).fetchone()
    assert r["status"] == "active"


def test_universe_adjust_rollback_restores_prior_rows(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo)
    repo.upsert_universe_symbol(
        "US.TEST", kind="stock", status="active", reason="seed"
    )

    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "universe_adjust",
            "policy_id": "P1",
            "remove": ["US.TEST"],
            "add": ["US.NEW"],
        },
    )
    assert proposal is not None
    assert apply_improvement(repo, proposal.improvement_id).status == "applied"
    assert (
        rollback_improvement(repo, proposal.improvement_id).status == "rolled_back"
    )

    restored = repo._conn.execute(
        "SELECT status, reason FROM universe WHERE symbol='US.TEST'"
    ).fetchone()
    assert restored["status"] == "active"
    assert restored["reason"] == "seed"

    # 適用前は存在しなかった銘柄は削除される
    absent = repo._conn.execute(
        "SELECT COUNT(*) FROM universe WHERE symbol='US.NEW'"
    ).fetchone()
    assert absent[0] == 0


def test_universe_adjust_apply_refuses_protected_as_double_guard(
    repo: LedgerRepository,
) -> None:
    """apply 時の二重防壁: before/after を直接細工して protected remove を
    apply しようとしても skipped_protected_symbol で拒否される。"""
    _seed_active_policy(repo)
    repo.upsert_universe_symbol("US.PROT", status="active", protected=1)

    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "universe_adjust",
            "policy_id": "P1",
            "add": [],
            "remove": [],
        },
    )
    assert proposal is not None

    # 直接 SQL で after_json を書き換えて protected remove を仕込む
    row = repo._conn.execute(
        "SELECT after_json FROM improvements WHERE id=?",
        (proposal.improvement_id,),
    ).fetchone()
    after = json.loads(row["after_json"])
    after["universe_ops"] = {"add": [], "remove": ["US.PROT"]}
    repo._conn.execute(
        "UPDATE improvements SET after_json=? WHERE id=?",
        (json.dumps(after), proposal.improvement_id),
    )

    outcome = apply_improvement(repo, proposal.improvement_id)
    assert outcome.status == "skipped_protected_symbol"
    r = repo._conn.execute(
        "SELECT status FROM universe WHERE symbol='US.PROT'"
    ).fetchone()
    assert r["status"] == "active"


# ── rule_param_update (dangerous) ───────────────────────────────────────


def test_rule_param_update_is_dangerous_and_awaits_human(
    repo: LedgerRepository,
) -> None:
    _seed_active_policy(repo)
    repo._conn.execute(
        "UPDATE policies SET params_json=? WHERE policy_id='P1' AND version=1",
        (json.dumps({"existing_param": 1}),),
    )

    proposal = propose_improvement(
        repo,
        trade_date="2026-09-29",
        changes={
            "action": "rule_param_update",
            "policy_id": "P1",
            "params": {"rs_fade_threshold_pp": 8.0},
        },
    )
    assert proposal is not None
    assert proposal.change_class == "dangerous"

    row = repo._conn.execute(
        "SELECT apply_status, after_json FROM improvements WHERE id=?",
        (proposal.improvement_id,),
    ).fetchone()
    assert row["apply_status"] == "awaiting_human"
    after = json.loads(row["after_json"])
    # 既存 params とマージされる
    assert after["params"]["existing_param"] == 1
    assert after["params"]["rs_fade_threshold_pp"] == 8.0

    outcome = apply_improvement(repo, proposal.improvement_id)
    assert outcome.status == "skipped_non_safe"
