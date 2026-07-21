"""Broker Port 整合性テスト（B4）。

B4-1: ``OpenDBroker`` が ``BrokerPort`` Protocol のメソッドを全て持つこと。
B4-2: ``src/trade_core/`` 配下の非 broker/opend モジュールが
      ``trade_core.broker.opend`` を直接 import していないこと（import graph 規約）。
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from trade_core.broker.fake import FakeBroker
from trade_core.broker.opend import OpenDBroker
from trade_core.broker.port import BrokerPort
from trade_core.broker.types import OrderStatus, PlaceOrderRequest, Quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src" / "trade_core"


class TestProtocolCompliance:
    """Protocol のメソッドが両実装に存在することを検証する（typing 規約）。"""

    @pytest.fixture
    def fake(self) -> FakeBroker:
        return FakeBroker(last_prices={"US.AAPL": 150.0}, initial_cash=10000.0)

    @pytest.fixture
    def open_d(self) -> OpenDBroker:
        return OpenDBroker(config={"broker": {}, "python_path": "/bin/python"})

    def _port_methods(self) -> set[str]:
        return {
            name
            for name in dir(BrokerPort)
            if not name.startswith("_")
            and callable(getattr(BrokerPort, name, None))
            and name != "is_protocol"  # not a real method
        }

    @pytest.mark.parametrize(
        "method",
        [m for m in {"quotes", "place", "cancel", "poll_order", "positions", "cash"}],
    )
    def test_fake_has_all_port_methods(self, fake: FakeBroker, method: str) -> None:
        assert hasattr(fake, method), f"FakeBroker missing {method}"

    @pytest.mark.parametrize(
        "method",
        [m for m in {"quotes", "place", "cancel", "poll_order", "positions", "cash"}],
    )
    def test_opend_has_all_port_methods(self, open_d: OpenDBroker, method: str) -> None:
        assert hasattr(open_d, method), f"OpenDBroker missing {method}"

    def test_fake_callable_through_protocol_signatures(self, fake: FakeBroker) -> None:
        """Fake のメソッドシグネチャが Protocol と整合するか。"""
        # 簡易チェック: Protocol で公開されたメソッド名と一致する call が可能
        quotes = fake.quotes(["US.AAPL"])
        assert isinstance(quotes, dict)
        for q in quotes.values():
            assert isinstance(q, Quote)

        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="MARKETISH",
        )
        result = fake.place(req)
        assert result.broker_order_id != ""
        status = fake.poll_order(result.broker_order_id)
        assert isinstance(status, OrderStatus)


class TestImportGraphCompliance:
    """非 broker/opend モジュールが ``trade_core.broker.opend`` を直接 import しない。"""

    @pytest.fixture(scope="class")
    def source_files(self) -> list[Path]:
        return sorted(SRC_ROOT.rglob("*.py"))

    def test_no_direct_opend_import_outside_broker_package(
        self, source_files: list[Path]
    ) -> None:
        """broker パッケージ自身以外からの ``broker.opend`` 直接 import を検出する。"""
        offenders: list[tuple[Path, int, str]] = []
        pattern_module = re.compile(
            r"^\s*(?:from\s+trade_core\.broker\.opend\b|"
            r"import\s+trade_core\.broker\.opend\b)",
            re.MULTILINE,
        )
        pattern_bare = re.compile(
            r"^\s*(?:from\s+\.opend\b|import\s+\.opend\b|"
            r"from\s+\.\.broker\.opend\b|import\s+\.\.broker\.opend\b)",
            re.MULTILINE,
        )
        for path in source_files:
            # broker/ パッケージ自身 / cli_support は opend を import してよい
            rel = path.relative_to(SRC_ROOT)
            if rel.parts[0] == "broker":
                continue
            text = path.read_text(encoding="utf-8")
            for m in pattern_module.finditer(text):
                offenders.append((path, m.start(), m.group(0).strip()))
            for m in pattern_bare.finditer(text):
                offenders.append((path, m.start(), m.group(0).strip()))

        assert not offenders, (
            "Runtime / drain / domain 等の非 broker モジュールは "
            "trade_core.broker.opend を直接 import してはいけません: "
            + ", ".join(f"{p}:{i}:{line}" for p, i, line in offenders)
        )

    def test_opend_broker_is_runtime_arbitrary_arg_compatible(self) -> None:
        """Runtime / drain が ``BrokerPort`` 経由で受け取った broker を呼べることを
        構造的に検証する（None handlers を弾く属性セットの確認）。"""
        # 任意の BrokerPort 実装インスタンスを渡しても、最低限のメソッドが存在することを
        # 静的にチェックするヘルパー関数が inspect 経由で取得可能。
        port_methods = {"quotes", "place", "cancel", "poll_order", "positions", "cash"}
        sig = inspect.signature(BrokerPort.quotes)
        assert "symbols" in sig.parameters
        sig = inspect.signature(BrokerPort.place)
        assert "req" in sig.parameters
        # port_methods が Protocol に全て存在することを確認
        for m in port_methods:
            assert hasattr(BrokerPort, m), f"BrokerPort missing {m}"
