"""OpenDBroker のライブテスト（@pytest.mark.live）。

これらは **実 OpenD 環境（OpenD スクリプトが存在し、SIM 口座にアクセス可能）** で
のみ実行する。``pytest -q``（既定）ではスキップされる。
WP8 で実接続スモークを行う前に、構造の保証として残す。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from trade_core.broker.opend import OpenDBroker
from trade_core.broker.types import PlaceOrderRequest

pytestmark = pytest.mark.live


@pytest.fixture
def open_d_minimal(tmp_path: Path) -> OpenDBroker:
    """synthetic な opend_scripts_dir を tmp_path に作って OpenDBroker を初期化する。

    ライブテストで実 LEGACY スクリプトを差し替えたい場合に使われる。
    """
    fake_scripts_dir = tmp_path / "opend-scripts"
    fake_scripts_dir.mkdir()
    return OpenDBroker(
        config={
            "broker": {
                "opend_scripts_dir": str(fake_scripts_dir),
                "opend_host": "127.0.0.1",
                "opend_port": 11111,
                "market": "US",
                "marketish_slip": 0.005,
            },
            "python_path": "/bin/python3",
        },
        script_timeout=10.0,
    )


@pytest.mark.live
class TestOpenDLive:
    def test_config_resolution_uses_overrides(self, open_d_minimal: OpenDBroker):
        """config に指定した opend_host / opend_port / slip / market が反映される。"""
        assert open_d_minimal.opend_host == "127.0.0.1"
        assert open_d_minimal.opend_port == 11111
        assert open_d_minimal.slip == pytest.approx(0.005)
        assert open_d_minimal.market == "US"

    def test_open_d_is_protocol_compliant(self, open_d_minimal: OpenDBroker):
        """OpenDBroker は BrokerPort の全メソッドを持つ。"""
        for m in ("quotes", "place", "cancel", "poll_order", "positions", "cash"):
            assert hasattr(open_d_minimal, m), f"OpenDBroker missing {m}"

    def test_fake_quote_script_invocation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """模擬 ``get_snapshot.py`` を仕込んで、OpenDBroker.quotes が Quote を組み立てる。

        get_snapshot.py は positional args で銘柄コードを受け取り、
        ``{"data": [{"code": "US.XXX", "last_price": N}]}`` 形式で返す。
        """
        script_dir = tmp_path / "scripts"
        script_dir.mkdir()
        (script_dir / "quote").mkdir()
        snapshot = script_dir / "quote" / "get_snapshot.py"
        snapshot.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "data = {\n"
            "    'data': [\n"
            "        {'code': 'US.AAPL', 'last_price': 150.0},\n"
            "        {'code': 'US.MSFT', 'last_price': 280.0},\n"
            "    ]\n"
            "}\n"
            "sys.stdout.write(json.dumps(data))\n"
        )
        from trade_core.broker import cli_support

        monkeypatch.setattr(cli_support, "OPEND_SCRIPTS_DIR", script_dir)

        broker = OpenDBroker(
            config={
                "broker": {"opend_scripts_dir": str(script_dir), "market": "US"},
                "python_path": "/bin/python3",
            }
        )
        quotes = broker.quotes(["US.AAPL", "US.MSFT", "US.QQQ"])
        assert quotes["US.AAPL"].last == 150.0
        assert quotes["US.AAPL"].invalid is False
        assert quotes["US.MSFT"].last == 280.0
        # 未提供の symbol は invalid
        assert quotes["US.QQQ"].invalid is True

    def test_fake_place_script_invocation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """模擬 ``get_snapshot.py`` + ``place_order.py`` で place E2E を実行する。"""
        root = tmp_path / "scripts"
        (root / "quote").mkdir(parents=True)
        (root / "trade").mkdir(parents=True)

        snapshot = root / "quote" / "get_snapshot.py"
        snapshot.write_text(
            "import json, sys\n"
            "sys.stdout.write(json.dumps({'data': ["
            "{'code': 'US.AAPL', 'last_price': 100.0}]}))\n"
        )

        place = root / "trade" / "place_order.py"
        place.write_text(
            "import json, sys\n"
            "out = {'order_id': 'fake-ord-42', 'status': 'submitted'}\n"
            "sys.stdout.write(json.dumps(out))\n"
        )

        from trade_core.broker import cli_support

        monkeypatch.setattr(cli_support, "OPEND_SCRIPTS_DIR", root)

        broker = OpenDBroker(
            config={
                "broker": {"opend_scripts_dir": str(root), "market": "US"},
                "python_path": "/bin/python3",
            }
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=2,
            order_style="LIMIT",
            limit_price=99.0,
        )
        result = broker.place(req)
        assert result.broker_order_id == "fake-ord-42"
        assert result.status == "submitted"


# ── 実 LEGACY サブプロセス呼び出しスモーク ─────────────────────────────


@pytest.mark.live
@pytest.mark.skipif(
    not os.environ.get("OPEND_SCRIPTS_DIR")
    or not Path(
        os.environ.get(
            "OPEND_SCRIPTS_DIR",
            "~/.hermes/scripts/trading/opend-skills/skills/futuapi/scripts",
        )
    )
    .expanduser()
    .joinpath("trade/place_order.py")
    .exists(),
    reason="Real LEGACY scripts not available in this environment",
)
def test_real_place_order_help() -> None:
    """実 ``place_order.py --help`` が 0 で返ること（実行可能性の保証）。"""
    proc = subprocess.run(
        [
            os.environ.get("TRADE_CORE_PYTHON", "/bin/python3"),
            str(Path(os.environ["OPEND_SCRIPTS_DIR"]) / "trade" / "place_order.py"),
            "--help",
        ],
        capture_output=True,
        text=True,
        timeout=15.0,
    )
    assert proc.returncode == 0, proc.stderr
    # --help の出力に code / side / quantity パラメータが含まれることを確認
    expected_keys = {"code", "side", "quantity", "price"}
    help_text = (proc.stdout or "") + (proc.stderr or "")
    assert expected_keys.issubset(set(help_text.lower().split()))
    # JSON 形式フラグの存在
    assert "--json" in help_text
    # 余分な assert 抑制
    _ = json  # json import を live marker 内に残す
