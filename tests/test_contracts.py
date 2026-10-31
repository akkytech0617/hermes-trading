"""WP6 契約モジュール（Research / Policy contract）の C1-C6 統合テスト。

Research observation と Policy intents の JSON Schema 検証、永続化、
安全クランプ、job_runs 追跡、重複抑制、インポートグラフ制約を検証する。
"""

from __future__ import annotations

import inspect
import json

import jsonschema
import pytest

from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository
from trade_core.policy.contract import (
    WriteResult,
    validate_intents_payload,
    write_intents,
)
from trade_core.research.contract import save_observation, validate_observation
from trade_core.runtime.settings import RuntimeSettings

TRADE_DATE = "2026-07-08"


# ── フィクスチャ ─────────────────────────────────────────────────────────────


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


@pytest.fixture
def settings() -> RuntimeSettings:
    return RuntimeSettings(
        env="SIMULATE",
        max_positions=3,
        one_trade_cap=0.05,
        forced_dd_pct=-10.0,
        blocklist=frozenset(),
    )


def _valid_observation() -> dict:
    return {
        "schema_version": 1,
        "source_run_id": "run-1",
        "market": {"status": "RTH"},
        "symbols": [{"symbol": "US.AAPL"}],
    }


def _valid_intents(symbol: str = "US.AAPL") -> dict:
    return {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": symbol,
                "side": "BUY",
                "qty": 10,
                "limit_price": 150.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            }
        ],
        "holds": [],
    }


def _valid_holds() -> dict:
    return {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [],
        "holds": [
            {"policy_id": None, "reason_code": "no_signal", "note": "nothing to do"}
        ],
    }


def _insert_open_position(
    repo: LedgerRepository,
    symbol: str,
    qty: int = 10,
    policy_id: str | None = None,
    policy_version: int | None = None,
) -> None:
    """positions テーブルへ直接オープン建玉を挿入する。"""
    repo.conn.execute(
        """INSERT INTO positions (symbol, qty, avg_cost, policy_id, policy_version, status)
           VALUES (?, ?, ?, ?, ?, 'open')""",
        (symbol, qty, 100.0, policy_id, policy_version),
    )


# ── C1: valid Research/Policy output saved ──────────────────────────────────


def test_c1_valid_observation_saved(repo: LedgerRepository):
    """C1: 有効な observation を保存すると has_observations が True になる。"""
    save_observation(repo, TRADE_DATE, _valid_observation())
    assert repo.has_observations(TRADE_DATE) is True
    rows = repo.list_observations(TRADE_DATE)
    assert len(rows) == 1
    payload = json.loads(rows[0]["payload_json"])
    assert payload["market"]["status"] == "RTH"


def test_c1_valid_intents_saved(repo: LedgerRepository, settings: RuntimeSettings):
    """C1: 有効な BUY intent を書き込むと has_decisions が True になり pending 行が作られる。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    result = write_intents(
        repo,
        TRADE_DATE,
        _valid_intents(),
        settings,
        account_snapshot=None,
        run_id="run-c1",
    )
    assert isinstance(result, WriteResult)
    assert result.inserted == 1
    assert repo.has_decisions(TRADE_DATE) is True
    pending = repo.list_pending_intents()
    assert len(pending) == 1
    assert pending[0]["symbol"] == "US.AAPL"
    assert pending[0]["side"] == "BUY"
    assert pending[0]["status"] == "pending"


def test_c1_valid_hold_saved(repo: LedgerRepository, settings: RuntimeSettings):
    """C1: holds-only ペイロードを書き込むと has_decisions が True になる。"""
    result = write_intents(
        repo,
        TRADE_DATE,
        _valid_holds(),
        settings,
        account_snapshot=None,
        run_id="run-c1h",
    )
    assert result.holds == 1
    assert result.inserted == 0
    assert repo.has_decisions(TRADE_DATE) is True


# ── C2: invalid schema rejected, no partial save ─────────────────────────────


def test_c2_invalid_observation_schema(repo: LedgerRepository):
    """C2: market フィールド欠落の observation は ValidationError、何も保存されない。"""
    bad = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "symbols": [{"symbol": "US.AAPL"}],
    }
    with pytest.raises(jsonschema.ValidationError):
        save_observation(repo, TRADE_DATE, bad)
    assert repo.has_observations(TRADE_DATE) is False


def test_c2_invalid_intents_schema(repo: LedgerRepository, settings: RuntimeSettings):
    """C2: source_run_id 欠落の intents ペイロードは ValidationError、job_run が failed になる。"""
    bad = {
        "schema_version": 1,
        "intents": [],
        "holds": [],
    }
    with pytest.raises(jsonschema.ValidationError):
        write_intents(
            repo, TRADE_DATE, bad, settings, account_snapshot=None, run_id="run-c2"
        )
    assert repo.has_decisions(TRADE_DATE) is False
    jobs = repo.get_job_runs("run-c2")
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"
    assert jobs[0]["error_json"] is not None


def test_c2_no_partial_save_on_intents_error(
    repo: LedgerRepository, settings: RuntimeSettings
):
    """C2: 1 件有効 + 1 件無効（side 不正）の intents は全体が拒否され、1 件も保存されない。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    repo.upsert_universe_symbol("US.MSFT", status="active")
    bad = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "BUY",
                "qty": 10,
                "limit_price": 150.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            },
            {
                "symbol": "US.MSFT",
                "side": "INVALID",
                "qty": 10,
                "limit_price": 150.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            },
        ],
        "holds": [],
    }
    with pytest.raises(jsonschema.ValidationError):
        write_intents(
            repo, TRADE_DATE, bad, settings, account_snapshot=None, run_id="run-c2p"
        )
    assert repo.list_pending_intents() == []
    jobs = repo.get_job_runs("run-c2p")
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"


# ── C3: HOLD satisfies decide_ok ─────────────────────────────────────────────


def test_c3_hold_only_no_order(repo: LedgerRepository, settings: RuntimeSettings):
    """C3: holds-only ペイロードは has_decisions=True だが intents テーブルは空。"""
    write_intents(
        repo,
        TRADE_DATE,
        _valid_holds(),
        settings,
        account_snapshot=None,
        run_id="run-c3",
    )
    assert repo.has_decisions(TRADE_DATE) is True
    assert repo.list_pending_intents() == []


# ── C4: BUY clamp / max positions / ownership / fail-open ────────────────────


def test_c4_buy_clamped_with_snapshot(
    repo: LedgerRepository, settings: RuntimeSettings
):
    """C4: account_snapshot 有りで BUY 数量がリスク制限によりクランプされる。

    cash=10000, portfolio_value=10000, qty=1000 @ 100
    max_loss_cash = 10000 * 0.05 = 500
    qty_by_risk = floor(500 / (100 * 0.10)) = 50
    qty_by_cash = floor(10000 / 100) = 100
    max_qty = 50
    """
    repo.upsert_universe_symbol("US.AAPL", status="active")
    data = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "BUY",
                "qty": 1000,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            }
        ],
        "holds": [],
    }
    snapshot = {"cash": 10000.0, "portfolio_value": 10000.0}
    result = write_intents(
        repo, TRADE_DATE, data, settings, account_snapshot=snapshot, run_id="run-c4c"
    )
    assert result.clamped == 1
    assert result.inserted == 1
    pending = repo.list_pending_intents()
    assert pending[0]["qty"] == 50


def test_c4_buy_clamp_zero_rejected(repo: LedgerRepository, settings: RuntimeSettings):
    """C4: max_qty=0 の場合、intent は 'BUY size limit is zero' でスキップされる。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    data = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "BUY",
                "qty": 10,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            }
        ],
        "holds": [],
    }
    snapshot = {"cash": 0.0, "portfolio_value": 0.0}
    result = write_intents(
        repo, TRADE_DATE, data, settings, account_snapshot=snapshot, run_id="run-c4z"
    )
    assert result.inserted == 0
    assert len(result.skipped) == 1
    assert "zero" in result.skipped[0]["reason"]
    assert repo.list_pending_intents() == []


def test_c4_max_positions_batch_refilter(
    repo: LedgerRepository, settings: RuntimeSettings
):
    """C4: max_positions=3 で 3 建玉保有時、4 銘柄目の新規 BUY はスキップされる。"""
    for sym in ("US.AAA", "US.BBB", "US.CCC"):
        repo.upsert_universe_symbol(sym, status="active")
        _insert_open_position(repo, sym, qty=10)
    repo.upsert_universe_symbol("US.DDD", status="active")
    data = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.DDD",
                "side": "BUY",
                "qty": 10,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo, TRADE_DATE, data, settings, account_snapshot=None, run_id="run-c4m"
    )
    assert result.inserted == 0
    assert len(result.skipped) == 1
    assert "max_positions" in result.skipped[0]["reason"]


def test_c4_ownership_violation_skip(repo: LedgerRepository, settings: RuntimeSettings):
    """C4: policy_a が保有する銘柄を policy_b で BUY すると所有権違反でスキップされる。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    repo.upsert_policy("policy_a", 1, "active", capital_share=0.5)
    repo.upsert_policy("policy_b", 1, "active", capital_share=0.5)
    _insert_open_position(
        repo, "US.AAPL", qty=10, policy_id="policy_a", policy_version=1
    )
    data = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "BUY",
                "qty": 10,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": "policy_b",
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo, TRADE_DATE, data, settings, account_snapshot=None, run_id="run-c4o"
    )
    assert result.inserted == 0
    assert len(result.skipped) == 1
    assert "belongs to" in result.skipped[0]["reason"]


def test_c4_fail_open_no_snapshot(repo: LedgerRepository, settings: RuntimeSettings):
    """C4: account_snapshot=None なら fail-open でクランプせず元の数量で保存される。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    data = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "BUY",
                "qty": 1000,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": None,
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo, TRADE_DATE, data, settings, account_snapshot=None, run_id="run-c4f"
    )
    assert result.clamped == 0
    assert result.inserted == 1
    pending = repo.list_pending_intents()
    assert pending[0]["qty"] == 1000


# ── C5: job_runs tracking ────────────────────────────────────────────────────


def test_c5_job_success_tracked(repo: LedgerRepository, settings: RuntimeSettings):
    """C5: 成功した write_intents は job_runs に status=success の行を作る。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    write_intents(
        repo,
        TRADE_DATE,
        _valid_intents(),
        settings,
        account_snapshot=None,
        run_id="run-c5s",
    )
    jobs = repo.get_job_runs("run-c5s")
    assert len(jobs) == 1
    assert jobs[0]["status"] == "success"
    assert jobs[0]["job_name"] == "policy"
    assert jobs[0]["finished_at"] is not None


def test_c5_job_failure_tracked(repo: LedgerRepository, settings: RuntimeSettings):
    """C5: 失敗した write_intents は job_runs に status=failed + error_json の行を作る。"""
    bad = {"schema_version": 1, "intents": [], "holds": []}
    with pytest.raises(jsonschema.ValidationError):
        write_intents(
            repo, TRADE_DATE, bad, settings, account_snapshot=None, run_id="run-c5f"
        )
    jobs = repo.get_job_runs("run-c5f")
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"
    assert jobs[0]["error_json"] is not None


# ── C6: market_snapshots don't affect research freshness ─────────────────────


def test_c6_snapshots_not_observations(repo: LedgerRepository):
    """C6: market_snapshots を挿入しても has_observations は False のまま。"""
    repo.insert_market_snapshots("cycle-1", TRADE_DATE, [("US.AAPL", 150.0, False)])
    assert repo.has_observations(TRADE_DATE) is False


# ── 追加: 重複抑制 ─────────────────────────────────────────────────────────


def test_dedup_skip(repo: LedgerRepository, settings: RuntimeSettings):
    """同一 dedup key の intent を 2 回 write_intents すると 2 回目はスキップされる。"""
    repo.upsert_universe_symbol("US.AAPL", status="active")
    write_intents(
        repo,
        TRADE_DATE,
        _valid_intents(),
        settings,
        account_snapshot=None,
        run_id="run-d1",
    )
    result = write_intents(
        repo,
        TRADE_DATE,
        _valid_intents(),
        settings,
        account_snapshot=None,
        run_id="run-d2",
    )
    assert result.inserted == 0
    assert len(result.skipped) == 1
    assert "duplicate intent" in result.skipped[0]["reason"]
    # 1 件のみ保存
    assert len(repo.list_pending_intents()) == 1


# ── MARKETISH SELL + limit_price は LIMIT に解決される ──────────────────────


def test_sell_marketish_with_limit_price_resolved_to_limit(
    repo: LedgerRepository, settings: RuntimeSettings
):
    """MARKETISH SELL に limit_price が同梱された場合は LIMIT に解決する。

    queue_drain は MARKETISH の limit_price を無視して last*(1-slip) を
    計算するため、LLM 指定価格がサイレントに捨てられる事故を防ぐ
    (2026-10-30 NVDA: policy2 が LIMIT 206.0 を指定したつもりが
    MARKETISH として発火) の regression test。
    """
    repo.apply_fill_to_position("US.AAPL", "BUY", 10, 230.0)
    payload = {
        "schema_version": 1,
        "source_run_id": "run-m2l",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "SELL",
                "qty": 10,
                "limit_price": 206.0,
                "order_style": "MARKETISH",
                "reason_code": "test_resolve",
                "policy_id": None,
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo,
        TRADE_DATE,
        payload,
        settings,
        account_snapshot=None,
        run_id="run-m2l",
    )
    assert result.inserted == 1
    pending = repo.list_pending_intents()
    assert len(pending) == 1
    assert pending[0]["order_style"] == "LIMIT"
    assert float(pending[0]["limit_price"]) == 206.0
    # 解決が clamped/skipped に明示される
    assert result.clamped == 1
    assert any(
        "resolved to LIMIT" in entry["reason"] for entry in result.skipped
    )


def test_sell_marketish_without_limit_price_stays_marketish(
    repo: LedgerRepository, settings: RuntimeSettings
):
    """limit_price なしの MARKETISH SELL は従来どおり MARKETISH のまま。"""
    repo.apply_fill_to_position("US.AAPL", "BUY", 10, 230.0)
    payload = {
        "schema_version": 1,
        "source_run_id": "run-m2n",
        "intents": [
            {
                "symbol": "US.AAPL",
                "side": "SELL",
                "qty": 10,
                "limit_price": None,
                "order_style": "MARKETISH",
                "reason_code": "test_keep",
                "policy_id": None,
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo,
        TRADE_DATE,
        payload,
        settings,
        account_snapshot=None,
        run_id="run-m2n",
    )
    assert result.inserted == 1
    pending = repo.list_pending_intents()
    assert pending[0]["order_style"] == "MARKETISH"
    assert pending[0]["limit_price"] is None
    assert result.clamped == 0


# ── 追加: インポートグラフ制約 ───────────────────────────────────────────────


def test_import_graph_no_broker():
    """research.contract と policy.contract は trade_core.broker をインポートしない。"""
    import trade_core.policy.contract as policy_mod
    import trade_core.research.contract as research_mod

    research_src = inspect.getsource(research_mod)
    policy_src = inspect.getsource(policy_mod)
    assert "broker" not in research_src
    assert "broker" not in policy_src


# ── バリデーション関数の直接テスト ───────────────────────────────────────────


def test_validate_observation_valid():
    """validate_observation: 有効なデータは例外を送出しない。"""
    validate_observation(_valid_observation())


def test_validate_observation_invalid():
    """validate_observation: schema_version 欠落は ValidationError。"""
    with pytest.raises(jsonschema.ValidationError):
        validate_observation({"source_run_id": "run-1", "market": {}, "symbols": []})


def test_validate_intents_payload_valid():
    """validate_intents_payload: 有効なデータは例外を送出しない。"""
    validate_intents_payload(_valid_intents())


def test_validate_intents_payload_invalid():
    """validate_intents_payload: holds 欠落は ValidationError。"""
    with pytest.raises(jsonschema.ValidationError):
        validate_intents_payload(
            {"schema_version": 1, "source_run_id": "r", "intents": []}
        )
