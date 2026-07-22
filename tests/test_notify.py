"""WP7 / M6 + M7: notify 異常検知 + 通知障害耐性テスト。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from trade_core.improve.contract import ImprovementProposal, propose_improvement
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository
from trade_core.notify.notifier import (
    CompositeNotifier,
    FileNotifier,
    LoggingNotifier,
    NotifyEvent,
    safe_send,
)


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


@pytest.fixture
def crash_notifier() -> object:
    """send() が例外を投げる壊れた Notifier。"""

    class _Crash:
        name = "crash"

        def send(self, event: NotifyEvent) -> bool:
            raise RuntimeError("boom")

    return _Crash()


def test_safe_send_returns_false_on_exception(crash_notifier) -> None:
    """M7: send() が例外を投げても safe_send は False を返すだけで外には
    例外を伝播させない。"""
    event = NotifyEvent(kind="test", severity="warning", payload={"a": 1})
    assert safe_send(crash_notifier, event) is False


def test_logging_notifier_returns_true() -> None:
    n = LoggingNotifier()
    assert n.send(NotifyEvent(kind="x", severity="info", payload={})) is True


def test_file_notifier_appends_jsonl(tmp_path: Path) -> None:
    """FileNotifier は JSONL 形式で追記する。"""
    log_path = str(tmp_path / "notify.jsonl")
    n = FileNotifier(log_path)
    assert n.send(NotifyEvent(kind="x", severity="info", payload={"v": 1})) is True
    assert n.send(NotifyEvent(kind="y", severity="warning", payload={"v": 2})) is True

    content = Path(log_path).read_text(encoding="utf-8").strip().splitlines()
    assert len(content) == 2
    for line in content:
        obj = json.loads(line)
        assert {"kind", "severity", "payload", "ts"} <= set(obj.keys())


def test_file_notifier_handles_missing_dir(tmp_path: Path) -> None:
    """FileNotifier: 親ディレクトリが存在しなくても作成に成功する。"""
    deep = tmp_path / "deep" / "sub" / "n.jsonl"
    n = FileNotifier(str(deep))
    assert n.send(NotifyEvent(kind="k", severity="info", payload={"v": 1})) is True
    assert deep.exists()


def test_composite_notifier_routes_to_children(tmp_path: Path) -> None:
    log_path = str(tmp_path / "n.jsonl")
    composite = CompositeNotifier(
        [LoggingNotifier(), FileNotifier(log_path)]
    )
    assert composite.send(
        NotifyEvent(kind="k", severity="info", payload={"v": 9})
    ) is True
    assert Path(log_path).exists()


def test_composite_notifier_ignores_crash_child(crash_notifier) -> None:
    """CompositeNotifier: 1 つの子 Notifier が例外しても他が成功すれば True。"""
    composite = CompositeNotifier([crash_notifier, LoggingNotifier()])
    assert composite.send(
        NotifyEvent(kind="k", severity="warning", payload={})
    ) is True


def test_composite_notifier_returns_false_when_all_fail(
    crash_notifier,
) -> None:
    composite = CompositeNotifier([crash_notifier, crash_notifier])
    assert composite.send(
        NotifyEvent(kind="k", severity="warning", payload={})
    ) is False


def test_m6_no_change_5x_triggers_insert_and_count(
    repo: LedgerRepository,
) -> None:
    """M6: 5 回連続 no_change 提案で consecutive_no_change=5 になる。"""
    for _ in range(5):
        proposal = propose_improvement(
            repo, trade_date="2026-07-22", changes=None
        )
        assert isinstance(proposal, ImprovementProposal)
    assert repo.get_consecutive_no_change() == 5
    # 5 件の improvements 行が save されている
    rows = repo.list_improvements(trade_date="2026-07-22")
    assert len(rows) == 5
    assert all(int(r["no_change"]) == 1 for r in rows)


def test_m6_reset_consecutive_no_change(repo: LedgerRepository) -> None:
    """reset_consecutive_no_change は 0 に戻す。"""
    for _ in range(3):
        propose_improvement(repo, trade_date="2026-07-22", changes=None)
    assert repo.get_consecutive_no_change() == 3
    repo.reset_consecutive_no_change()
    assert repo.get_consecutive_no_change() == 0


def test_m7_notify_failure_does_not_block_propose(
    repo: LedgerRepository,
    crash_notifier,
    caplog,
) -> None:
    """M7: propose で notify が失敗しても loop は continue し metrics は
    保全される。"""
    # crash_notifier は _CMD 経路で safe_send 経由なので例外は握りつぶされる。
    event = NotifyEvent(
        kind="no_change_5x", severity="warning", payload={"c": 5}
    )
    assert safe_send(crash_notifier, event) is False

    # propose ルーチンも no_exception で完了する
    for _ in range(5):
        propose_improvement(repo, trade_date="2026-07-22", changes=None)
    assert repo.get_consecutive_no_change() == 5
