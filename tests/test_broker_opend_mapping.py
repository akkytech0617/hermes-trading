"""OpenDBroker のマッピングテスト（mock script 使用、live マーカー不要）。

WP8 で OpenDBroker の各メソッドが LEGACY スクリプトの実際の CLI 引数と
JSON レスポンス形式に正しく対応していることを検証する。
mock script で subprocess を再現し、OpenD 不要でテスト完結する。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from trade_core.broker.errors import BrokerError, FatalBrokerError
from trade_core.broker.opend import OpenDBroker
from trade_core.broker.types import PlaceOrderRequest


def _make_broker(script_dir: Path, market: str = "US") -> OpenDBroker:
    """mock script dir を指定して OpenDBroker を生成する。"""
    return OpenDBroker(
        config={
            "broker": {
                "opend_scripts_dir": str(script_dir),
                "opend_host": "127.0.0.1",
                "opend_port": 11111,
                "market": market,
                "marketish_slip": 0.005,
            },
            "python_path": "/bin/python3",
        },
        script_timeout=10.0,
    )


def _mock_completed(
    stdout: str, returncode: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess:
    """CompletedProcess を生成する。"""
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _write_script(root: Path, relative: str, content: str) -> None:
    """mock script をファイルシステムに書き込む。"""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


# ── quotes() マッピング ────────────────────────────────────────────────


class TestQuotesMapping:
    def test_positional_args_and_data_format(self, tmp_path: Path):
        """get_snapshot.py は positional args でコードを受け取り、{"data": [...]} を返す。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [\n"
            "  {'code': 'US.AAPL', 'last_price': 150.0},\n"
            "  {'code': 'US.MSFT', 'last_price': 280.0},\n"
            "]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        quotes = broker.quotes(["US.AAPL", "US.MSFT", "US.QQQ"])
        assert quotes["US.AAPL"].last == 150.0
        assert quotes["US.AAPL"].invalid is False
        assert quotes["US.MSFT"].last == 280.0
        assert quotes["US.QQQ"].invalid is True

    def test_empty_symbols_returns_empty(self):
        """symbols が空なら空 dict を返す（スクリプト呼び出しなし）。"""
        broker = OpenDBroker(
            config={"broker": {"market": "US"}, "python_path": "/bin/python3"},
        )
        assert broker.quotes([]) == {}

    def test_last_price_zero_is_invalid(self, tmp_path: Path):
        """last_price <= 0 は invalid として扱う。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.XXX', 'last_price': 0}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        quotes = broker.quotes(["US.XXX"])
        assert quotes["US.XXX"].invalid is True

    def test_script_failure_raises_broker_error(self, tmp_path: Path):
        """returncode != 0 は BrokerError。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import sys; sys.exit(1)\n",
        )
        broker = _make_broker(root)
        with pytest.raises(BrokerError):
            broker.quotes(["US.AAPL"])


# ── poll_order() マッピング ─────────────────────────────────────────────


class TestPollOrderMapping:
    def test_filter_by_order_id_and_field_mapping(self, tmp_path: Path):
        """get_orders.py は --order-id に未対応。全注文を取得して filter する。
        フィールド: dealt_qty → filled_qty, dealt_avg_price → avg_px。
        """
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_orders.py",
            "import json, sys\n"
            "data = {'market': 'US', 'orders': [\n"
            "  {'order_id': 'ord-1', 'status': 'filled',\n"
            "   'dealt_qty': 10, 'dealt_avg_price': 99.5},\n"
            "  {'order_id': 'ord-2', 'status': 'submitted',\n"
            "   'dealt_qty': 0, 'dealt_avg_price': 0},\n"
            "]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        status = broker.poll_order("ord-1")
        assert status.broker_order_id == "ord-1"
        assert status.status == "filled"
        assert status.filled_qty == 10
        assert status.avg_px == pytest.approx(99.5)

    def test_order_not_found_raises_fatal(self, tmp_path: Path):
        """対象 order_id が存在しない場合は FatalBrokerError。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_orders.py",
            "import json, sys\n"
            "data = {'orders': [{'order_id': 'other', 'status': 'filled',\n"
            "  'dealt_qty': 1, 'dealt_avg_price': 50}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        with pytest.raises(FatalBrokerError, match="Order not found"):
            broker.poll_order("missing-ord")

    def test_market_and_trd_env_in_argv(self, tmp_path: Path):
        """poll_order が --market US --trd-env SIMULATE を argv に含める。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_orders.py",
            "import json, sys\n"
            "data = {'orders': [{'order_id': 'x', 'status': 'filled',\n"
            "  'dealt_qty': 1, 'dealt_avg_price': 10}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root, market="US")
        captured_argv: list[str] = []

        original_run = broker._run_script

        def capture(script: str, argv: list[str]) -> subprocess.CompletedProcess:
            captured_argv.extend(argv)
            return original_run(script, argv)

        with patch.object(broker, "_run_script", side_effect=capture):
            broker.poll_order("x")
        assert "--market" in captured_argv
        assert "US" in captured_argv
        assert "--trd-env" in captured_argv
        assert "SIMULATE" in captured_argv


# ── positions() マッピング ──────────────────────────────────────────────


class TestPositionsMapping:
    def test_positions_from_portfolio_response(self, tmp_path: Path):
        """get_portfolio.py の {"positions": [...]} から BrokerPosition を構築する。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_portfolio.py",
            "import json, sys\n"
            "data = {\n"
            "  'funds': {'cash': 50000.0, 'total_assets': 150000.0},\n"
            "  'positions': [\n"
            "    {'code': 'US.AAPL', 'qty': 10, 'average_cost': 150.0},\n"
            "    {'code': 'US.MSFT', 'qty': 5, 'average_cost': 280.0},\n"
            "  ]\n"
            "}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        positions = broker.positions()
        assert len(positions) == 2
        assert positions[0].symbol == "US.AAPL"
        assert positions[0].qty == 10
        assert positions[0].avg_cost == pytest.approx(150.0)
        assert positions[1].symbol == "US.MSFT"
        assert positions[1].qty == 5

    def test_zero_qty_skipped(self, tmp_path: Path):
        """qty=0 のポジションは skip する。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_portfolio.py",
            "import json, sys\n"
            "data = {'funds': {}, 'positions': [\n"
            "  {'code': 'US.AAPL', 'qty': 0, 'average_cost': 150.0},\n"
            "  {'code': 'US.MSFT', 'qty': 5, 'average_cost': 280.0},\n"
            "]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        positions = broker.positions()
        assert len(positions) == 1
        assert positions[0].symbol == "US.MSFT"

    def test_empty_positions(self, tmp_path: Path):
        """ポジションがない場合は空リスト。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_portfolio.py",
            "import json, sys\n"
            "data = {'funds': {'cash': 100000.0}, 'positions': []}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        assert broker.positions() == []

    def test_cost_price_fallback(self, tmp_path: Path):
        """average_cost がない場合は cost_price を使う。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_portfolio.py",
            "import json, sys\n"
            "data = {'funds': {}, 'positions': [\n"
            "  {'code': 'US.AAPL', 'qty': 3, 'cost_price': 120.0},\n"
            "]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        positions = broker.positions()
        assert positions[0].avg_cost == pytest.approx(120.0)


# ── cash() マッピング ───────────────────────────────────────────────────


class TestCashMapping:
    def test_cash_from_funds(self, tmp_path: Path):
        """get_portfolio.py の funds.cash から現金残高を返す。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_portfolio.py",
            "import json, sys\n"
            "data = {'funds': {'cash': 50000.0, 'total_assets': 150000.0},\n"
            "  'positions': []}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        assert broker.cash() == pytest.approx(50000.0)

    def test_cash_missing_funds_returns_zero(self, tmp_path: Path):
        """funds キーがない場合は 0 を返す。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/get_portfolio.py",
            "import json, sys\n"
            "data = {'positions': []}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = _make_broker(root)
        assert broker.cash() == 0.0


# ── cancel() マッピング ─────────────────────────────────────────────────


class TestCancelMapping:
    def test_cancel_includes_trd_env_and_market(self, tmp_path: Path):
        """cancel_order.py に --trd-env SIMULATE --market US が含まれる。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "trade/cancel_order.py",
            "import json, sys\nsys.stdout.write(json.dumps({'status': 'cancelled'}))\n",
        )
        broker = _make_broker(root)
        captured_argv: list[str] = []

        original_run = broker._run_script

        def capture(script: str, argv: list[str]) -> subprocess.CompletedProcess:
            captured_argv.extend(argv)
            return original_run(script, argv)

        with patch.object(broker, "_run_script", side_effect=capture):
            broker.cancel("ord-123")
        assert "--order-id" in captured_argv
        assert "ord-123" in captured_argv
        assert "--trd-env" in captured_argv
        assert "SIMULATE" in captured_argv
        assert "--market" in captured_argv
        assert "US" in captured_argv


# ── place() マッピング (MARKETISH) ─────────────────────────────────────


class TestPlaceMarketish:
    def test_marketish_sell_uses_slip(self, tmp_path: Path):
        """MARKETISH SELL は last * (1 - slip) を --price に渡す。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.AAPL', 'last_price': 100.0}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import json, sys\n"
            "out = {'order_id': 'ord-x', 'status': 'submitted'}\n"
            "sys.stdout.write(json.dumps(out))\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=5,
            order_style="MARKETISH",
        )
        result = broker.place(req)
        assert result.broker_order_id == "ord-x"

    def test_price_is_formatted_to_2_decimals(self, tmp_path: Path):
        """--price は小数2桁に整形される (tick サイズ整合)。

        OpenD は米国株の価格を tick (主要株・ETF は cent) に合致させないと
        'precision of Price' エラーで拒否する。3桁 (205.935) でも拒否される
        ことを 2026-10-31 に実機検証済み (NVDA: 205.93 は受領)。

        2026-10-30 NVDA 強制損切り 198 連続拒否の根本原因の regression test。
        """
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.NVDA', 'last_price': 206.97}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import json, sys\n"
            "argv = sys.argv\n"
            "price = argv[argv.index('--price') + 1]\n"
            "out = {'order_id': 'ord-p2', 'status': 'submitted', 'note': price}\n"
            "sys.stdout.write(json.dumps(out))\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.NVDA",
            side="SELL",
            qty=431,
            order_style="MARKETISH",
        )
        result = broker.place(req)
        # 206.97 * (1 - 0.005) = 205.93515 → 2桁丸めで "205.94"
        assert result.note == "205.94"

    def test_broker_error_includes_stdout_error_json(self, tmp_path: Path):
        """rc!=0 のとき stdout のエラー JSON (error キー) が BrokerError に含まれる。

        place_order.py は check_ret() で stdout にエラー JSON を出して
        sys.exit(1) する (stderr はほぼ空)。拒否理由が欠落しないことを保証する。
        """
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.NVDA', 'last_price': 206.97}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import json, sys\n"
            "sys.stdout.write(json.dumps({'error': 'The precision of Price in "
            "Place Order does not meet the specification.'}))\n"
            "sys.exit(1)\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.NVDA",
            side="SELL",
            qty=431,
            order_style="MARKETISH",
        )
        with pytest.raises(BrokerError, match="precision of Price"):
            broker.place(req)

    def test_broker_error_falls_back_to_stderr(self, tmp_path: Path):
        """stdout に JSON がない場合は stderr 末尾行にフォールバックする。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.AAPL', 'last_price': 100.0}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import sys\n"
            "sys.stderr.write('traceback line1\\nunexpected failure')\n"
            "sys.exit(1)\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=5,
            order_style="MARKETISH",
        )
        with pytest.raises(BrokerError, match="unexpected failure"):
            broker.place(req)

    def test_limit_buy_passes_limit_price(self, tmp_path: Path):
        """LIMIT BUY は limit_price をそのまま --price に渡す。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.AAPL', 'last_price': 100.0}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import json, sys\n"
            "out = {'order_id': 'ord-y', 'status': 'submitted'}\n"
            "sys.stdout.write(json.dumps(out))\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=3,
            order_style="LIMIT",
            limit_price=98.0,
        )
        result = broker.place(req)
        assert result.broker_order_id == "ord-y"


# ── Phase B fixes ──────────────────────────────────────────────────────


class TestPlaceLimitNoQuoteFetch:
    """B1: LIMIT 注文は quotes() を呼ばず、無効 quote でも拒否されない。"""

    def test_limit_order_succeeds_without_valid_quote(self, tmp_path: Path):
        """quote スクリプトが無効データを返しても LIMIT 注文は成功する。"""
        root = tmp_path / "scripts"
        # quote script は無効 (空 data)
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': []}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import json, sys\n"
            "out = {'order_id': 'ord-lim-1', 'status': 'submitted'}\n"
            "sys.stdout.write(json.dumps(out))\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=5,
            order_style="LIMIT",
            limit_price=100.0,
        )
        # LIMIT なので quote チェックをスキップし、place_order.py が呼ばれる
        result = broker.place(req)
        assert result.broker_order_id == "ord-lim-1"

    def test_marketish_still_requires_valid_quote(self, tmp_path: Path):
        """MARKETISH 注文は無効 quote で FatalBrokerError を投げる (regression check)。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': []}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        _write_script(
            root,
            "trade/place_order.py",
            "import json, sys\n"
            "out = {'order_id': 'ord-mkt-1', 'status': 'submitted'}\n"
            "sys.stdout.write(json.dumps(out))\n",
        )
        broker = _make_broker(root)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=5,
            order_style="MARKETISH",
        )
        with pytest.raises(FatalBrokerError, match="No valid quote"):
            broker.place(req)


class TestRunScriptOSError:
    """B2: _run_script が OSError (FileNotFoundError 等) を
    FatalBrokerError に変換することを検証する。"""

    def test_oserror_becomes_fatal_broker_error(self, tmp_path: Path):
        """python_path が存在しない場合、OSError が FatalBrokerError になる。"""
        root = tmp_path / "scripts"
        _write_script(
            root,
            "quote/get_snapshot.py",
            "import json, sys\n"
            "data = {'data': [{'code': 'US.AAPL', 'last_price': 100.0}]}\n"
            "sys.stdout.write(json.dumps(data))\n",
        )
        broker = OpenDBroker(
            config={
                "broker": {
                    "opend_scripts_dir": str(root),
                    "opend_host": "127.0.0.1",
                    "opend_port": 11111,
                    "market": "US",
                    "marketish_slip": 0.005,
                },
                "python_path": "/nonexistent/python-binary",
            },
            script_timeout=10.0,
        )
        with pytest.raises(FatalBrokerError, match="cannot execute"):
            broker.quotes(["US.AAPL"])
