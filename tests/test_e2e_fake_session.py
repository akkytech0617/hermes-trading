"""WP7 / M8: Fake 上で 1 feedback loop が完了する end-to-end テスト。

シナリオ (docs/03-implementation-playbook.md §5 受け入れシナリオの縮小版):

    Given empty ledger and FakeBroker
    When observation written for trade_date D
    And policy writes BUY intent for US.AAA
    And runtime runs until intent terminal
    Then position US.AAA open
    When last price drops -10% from avg_cost
    And runtime run_cycle executes
    Then forced SELL filled and position flat
    When measure+improve no_change runs
    Then loop_runs row has completed flags consistent (all five OK → completed=1)

テスト都合:
- clock は固定値を入れて session の内外を制御する。
- account_snapshot を Runtime の前に手で書き込む（FakeBroker には
  cash/position の状態を出せるが、Runtime 側で自動書き込みも有効なので
  1 cycle 回せば account_snapshot も生成される）。
- measure/improve CLI を subprocess ではなく main() (cli.main) で叩く。
"""

from __future__ import annotations

import datetime
import json

import pytest

from trade_core.broker.fake import FakeBroker
from trade_core.cli import main
from trade_core.config import load_blocklist
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository
from trade_core.runtime import RuntimeSettings, TradingRuntime

TRADE_DATE = "2026-07-22"


@pytest.fixture
def tmp_db(monkeypatch, tmp_path):
    """TRADE_CORE_DB_PATH を一時ファイルに向け、cli.main から同じ DB が
    見えるようにする。"""
    db_path = str(tmp_path / "wp7_e2e.sqlite3")
    monkeypatch.setenv("TRADE_CORE_DB_PATH", db_path)

    from trade_core.ledger.db import get_connection

    conn = get_connection(db_path)
    conn.close()
    return db_path


def _fixed_clock(when: datetime.datetime):
    """固定の時刻を返す clock。tz-aware JST を必ず返す。"""

    def _now() -> datetime.datetime:
        if when.tzinfo is None:
            return when.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
        return when

    return _now


def test_m8_e2e_feedback_loop_completes(tmp_path, tmp_db, monkeypatch, capsys):
    """M8: 5 step が揃って loop_runs.completed=1 になる。"""
    blocklist = load_blocklist()
    settings = RuntimeSettings(
        env="SIMULATE",
        cycle_sec=120.0,
        # stale 判定を実質無効化してテスト clock とのズレを回避する
        stale_intent_sec=10**9,
        max_positions=3,
        one_trade_cap=0.05,
        forced_dd_pct=-10.0,
        blocklist=frozenset(blocklist),
    )
    db_path = tmp_db
    conn = get_connection(db_path)
    repo = LedgerRepository(conn)

    repo.upsert_policy(
        "P1",
        version=1,
        status="active",
        capital_share=1.0,
        hypothesis="e2e",
    )
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.set_runtime_state(
        "account_snapshot",
        json.dumps(
            {
                "cash": 100_000.0,
                "portfolio_value": 100_000.0,
                "ts": "2026-07-22T13:00:00+09:00",
                "cycle_id": "seed",
            }
        ),
    )

    # step(1) research_ok: observation を書く
    repo.update_loop_step(TRADE_DATE, "research_ok", True, notes="observation seeded")

    # step(2) decide_ok: ポリシーが pending BUY intent を書く（drain 対象）
    buy_intent_id = "buy-aaa"
    repo.insert_intent(
        intent_id=buy_intent_id,
        trade_date=TRADE_DATE,
        symbol="US.AAA",
        side="BUY",
        qty=10,
        priority=3,
        order_style="LIMIT",
        limit_price=100.0,
        reason_code="e2e_buy",
        policy_id="P1",
        policy_version=1,
    )
    repo.update_loop_step(TRADE_DATE, "decide_ok", True, notes="BUY intent")

    # step(3) act_ok: Runtime 1 cycle で BUY を drain → poll で fill
    broker = FakeBroker(
        last_prices={"US.AAA": 100.0},
        initial_cash=100_000.0,
    )
    runtime = TradingRuntime(
        repo=repo,
        broker=broker,
        settings=settings,
        clock=_fixed_clock(datetime.datetime(2026, 7, 22, 22, 30, 0)),
    )
    cycle1 = runtime.run_cycle(trade_date=TRADE_DATE)
    assert cycle1.status == "completed"
    # BUY intent が filled に遷移し position が建っている
    pos_rows = repo._conn.execute(
        "SELECT symbol, qty, status FROM positions"
    ).fetchall()
    found_buy_fill = any(
        r["symbol"] == "US.AAA" and int(r["qty"]) == 10 and r["status"] == "open"
        for r in pos_rows
    )
    assert found_buy_fill, f"position not opened: {list(pos_rows)}"

    # price drop で forced SELL 発火 → runtime 1 cycle で drain
    broker.set_last_price("US.AAA", 89.0)  # -11% → forced 発火
    cycle2 = runtime.run_cycle(trade_date=TRADE_DATE)
    assert cycle2.status == "completed"
    assert cycle2.forced_sells >= 1

    # poll で forced SELL を fill させる（FakeBroker はLIMIT touch で即 fill、
    # MARKETISH は last で即 fill。poll_order が submitted の間は次 cycle で fill）
    drained = False
    for _ in range(5):
        runtime.run_cycle(trade_date=TRADE_DATE)
        rows = repo._conn.execute(
            "SELECT symbol, qty, status FROM positions"
        ).fetchall()
        pos_status = {row["symbol"]: row["status"] for row in rows}
        if pos_status.get("US.AAA") == "closed":
            drained = True
            break
    assert drained, "position never closed after forced SELL"

    # trades 行が作られている
    trades = repo.list_trades(trade_date=TRADE_DATE)
    assert len(trades) == 1
    t = trades[0]
    assert t["symbol"] == "US.AAA"
    assert t["entry_px"] == pytest.approx(100.0)
    assert t["policy_id"] == "P1"

    # act_ok を True に更新（measure/improve 由来）
    assert repo.compute_act_ok(TRADE_DATE) is True
    repo.update_loop_step(TRADE_DATE, "act_ok", True)

    # step(4) measure_run を CLI で呼び出し
    monkeypatch.chdir(tmp_path)
    rc = main(["measure", "run", "--trade-date", TRADE_DATE])
    assert rc == 0
    measure_output = json.loads(capsys.readouterr().out)
    assert measure_output["snapshots"] == 1
    assert measure_output["measure_ok"] is True

    # step(5) improve propose (no_change) を CLI で呼び出し
    rc = main(["improve", "propose", "--trade-date", TRADE_DATE])
    assert rc == 0
    improve_output = json.loads(capsys.readouterr().out)
    assert "no_change" in improve_output["summary"]
    repo.update_loop_step(TRADE_DATE, "improve_ok", True)

    # loop_runs.completed = 1
    final_run = repo.get_loop_run(TRADE_DATE)
    assert final_run is not None
    assert final_run["research_ok"] == 1
    assert final_run["decide_ok"] == 1
    assert final_run["act_ok"] == 1
    assert final_run["measure_ok"] == 1
    assert final_run["improve_ok"] == 1
    assert final_run["completed"] == 1

    conn.close()


def test_m8anomaly_loop_completion_reflects_failure(
    tmp_path, tmp_db, monkeypatch
) -> None:
    """loop_runs.completed は step が欠けると 0 を維持する（再現性検証）。"""
    db_path = tmp_db
    conn = get_connection(db_path)
    repo = LedgerRepository(conn)
    # measure/improve を満たさず research/decide/act のみ
    repo.update_loop_step(TRADE_DATE, "research_ok", True)
    repo.update_loop_step(TRADE_DATE, "decide_ok", True)
    repo.update_loop_step(TRADE_DATE, "act_ok", True)
    run = repo.get_loop_run(TRADE_DATE)
    assert run["completed"] == 0
    conn.close()
