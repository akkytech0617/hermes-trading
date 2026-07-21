"""OpenDBroker — LEGACY `opend-skills` の Python スクリプト群に対する薄いラッパ。

WP4 では Protocol 充足とサブプロセス呼び出し構造の確保を目標とし、
実 OpenD 環境での接続確認は WP8（live marker）に分離する。

設計（D6 / RM-09 に整合）:

- ``place_order.py`` の ``--code / --side / --quantity / --price / --trd-env / --json``
  を維持して ``place`` が同じ argv を組む。
- ``LIMIT`` は ``--price`` に ``limit_price`` をそのまま渡す。
- ``MARKETISH SELL`` は ``last * (1 - slip)`` を ``--price`` に渡して
  「SIM の成行代替」として扱う。
- ``MARKETISH BUY`` は ``last * (1 + slip)`` を渡す（WP5 では通常使われない、
  防御的にのみ実装）。
- ``last <= 0`` は ``Quote.invalid=True`` として返す（RM-08 固定仕様）。
- subprocess の ``returncode != 0`` / timeout / パース失敗は:
  - TimeoutExpired → ``TransientBrokerError``
  - JSONDecodeError / 空 stdout / 不正キー → ``FatalBrokerError``
  - ``returncode != 0`` → ``BrokerError``、stderr の先頭行を ``note`` に詰める
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from trade_core.broker.cli_support import OPEND_SCRIPTS_DIR, PYTHON, run_cli
from trade_core.broker.errors import (
    BrokerError,
    FatalBrokerError,
    TransientBrokerError,
)
from trade_core.broker.types import (
    BrokerPosition,
    OrderStatus,
    PlaceOrderRequest,
    PlaceOrderResult,
    Quote,
)
from trade_core.domain.intent import OrderStyle, Side
from trade_core.domain.symbols import normalize_symbol

_DEFAULT_SCRIPT_TIMEOUT = 30.0
_PLACE_ORDER_SCRIPT = "trade/place_order.py"
_GET_SNAPSHOT_SCRIPT = "quote/get_snapshot.py"
_GET_ORDERS_SCRIPT = "trade/get_orders.py"
_CANCEL_ORDER_SCRIPT = "trade/cancel_order.py"


class OpenDBroker:
    """OpenD スクリプト群への薄いラッパ。BrokerPort を実装する。"""

    def __init__(
        self,
        config: dict[str, Any],
        script_timeout: float = _DEFAULT_SCRIPT_TIMEOUT,
    ) -> None:
        """OpenDBroker を初期化する。

        Parameters
        ----------
        config:
            ``trade_core.config.load_config()`` で読み込んだ設定 dict。
            ``broker.*`` と ``python_path`` を読む。
        script_timeout:
            各 LEGACY サブプロセス呼び出しの秒単位タイムアウト（既定 30s）。
        """
        self._config = config
        self._script_timeout = float(script_timeout)
        broker_cfg = config.get("broker", {}) or {}
        self._opend_scripts_dir = broker_cfg.get("opend_scripts_dir") or str(
            OPEND_SCRIPTS_DIR
        )
        self._opend_host = broker_cfg.get("opend_host", "127.0.0.1")
        self._opend_port = int(broker_cfg.get("opend_port", 11111))
        self._slip = float(broker_cfg.get("marketish_slip", 0.005))
        self._python_path = config.get("python_path") or PYTHON

    @property
    def opend_host(self) -> str:
        return self._opend_host

    @property
    def opend_port(self) -> int:
        return self._opend_port

    @property
    def slip(self) -> float:
        return self._slip

    # ── Quotes ──────────────────────────────────────────────────────────

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """LEGACY ``get_snapshot.py`` を呼んで Quote を返す。"""

        if not symbols:
            return {}

        norm = [normalize_symbol(s) for s in symbols]
        argv = ["--codes", ",".join(norm), "--json"]
        try:
            proc = self._run_script(_GET_SNAPSHOT_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"get_snapshot.py timeout: {e}") from e

        if proc.returncode != 0:
            raise BrokerError(
                f"get_snapshot.py failed (rc={proc.returncode}): "
                f"{(proc.stderr or '')[:200]}"
            )

        data = self._parse_json(proc.stdout, "get_snapshot.py")
        result: dict[str, Quote] = {}
        for sym in norm:
            entries = data.get(sym) or data.get("snapshots") or []
            row = next(
                (
                    e
                    for e in (entries if isinstance(entries, list) else [entries])
                    if isinstance(e, dict) and str(e.get("code", "")).upper() == sym
                ),
                None,
            )
            if row is None:
                result[sym] = Quote(symbol=sym, last=0.0, invalid=True)
                continue
            try:
                last = float(row.get("last") or row.get("price") or 0.0)
            except (TypeError, ValueError) as e:
                raise FatalBrokerError(
                    f"get_snapshot.py returned non-numeric last for {sym}: {e}"
                ) from e
            if last <= 0:
                result[sym] = Quote(symbol=sym, last=0.0, invalid=True)
            else:
                result[sym] = Quote(symbol=sym, last=last)
        return result

    # ── Place ──────────────────────────────────────────────────────────

    def place(self, req: PlaceOrderRequest) -> PlaceOrderResult:
        sym = normalize_symbol(req.symbol)
        last_quotes = self.quotes([sym])
        last = last_quotes[sym].last
        if last_quotes[sym].invalid:
            raise FatalBrokerError(
                f"No valid quote for {sym}; cannot determine MARKETISH price"
            )

        if req.order_style == OrderStyle.MARKETISH:
            if req.side == Side.BUY:
                price = last * (1.0 + self._slip)
            else:
                price = last * (1.0 - self._slip)
        else:  # LIMIT
            assert req.limit_price is not None and req.limit_price > 0
            price = float(req.limit_price)

        argv: list[str] = [
            "--code",
            sym,
            "--side",
            str(req.side),
            "--quantity",
            str(int(req.qty)),
            "--price",
            f"{price:.4f}",
            "--trd-env",
            "SIMULATE",
            "--json",
        ]
        try:
            proc = self._run_script(_PLACE_ORDER_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"place_order.py timeout for {sym}: {e}") from e

        if proc.returncode != 0:
            raise BrokerError(
                f"place_order.py failed (rc={proc.returncode}): "
                f"{(proc.stderr or '').splitlines()[-1] if proc.stderr else ''}"
            )

        data = self._parse_json(proc.stdout, "place_order.py")
        broker_order_id = str(data.get("order_id") or data.get("id") or "")
        if not broker_order_id:
            raise FatalBrokerError(
                f"place_order.py returned no order_id: {proc.stdout[:200]}"
            )
        status = str(data.get("status", "submitted"))
        return PlaceOrderResult(
            broker_order_id=broker_order_id,
            status=status,
            note=str(data.get("note", "")) if data.get("note") else "",
        )

    # ── Poll ───────────────────────────────────────────────────────────

    def poll_order(self, broker_order_id: str) -> OrderStatus:
        argv = ["--order-id", broker_order_id, "--json"]
        try:
            proc = self._run_script(_GET_ORDERS_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"get_orders.py timeout: {e}") from e

        if proc.returncode != 0:
            raise BrokerError(
                f"get_orders.py failed (rc={proc.returncode}): "
                f"{(proc.stderr or '')[:200]}"
            )

        data = self._parse_json(proc.stdout, "get_orders.py")
        rows = data.get("orders") or data.get("rows") or []
        row = next(
            (
                r
                for r in (rows if isinstance(rows, list) else [rows])
                if isinstance(r, dict) and str(r.get("order_id", "")) == broker_order_id
            ),
            None,
        )
        if row is None:
            raise FatalBrokerError(f"Order not found in OpenD: {broker_order_id}")
        status = str(row.get("status", "unknown"))
        try:
            filled_qty = int(row.get("filled_qty", 0) or 0)
        except (TypeError, ValueError) as e:
            raise FatalBrokerError(
                f"get_orders.py returned non-integer filled_qty: {e}"
            ) from e
        avg_px_raw = row.get("avg_px") or row.get("price")
        avg_px: float | None
        try:
            avg_px = float(avg_px_raw) if avg_px_raw is not None else None
        except (TypeError, ValueError) as e:
            raise FatalBrokerError(
                f"get_orders.py returned non-numeric avg_px: {e}"
            ) from e
        return OrderStatus(
            broker_order_id=broker_order_id,
            status=status,
            filled_qty=filled_qty,
            avg_px=avg_px,
            note=str(row.get("note", "")) if row.get("note") else "",
        )

    # ── Cancel ─────────────────────────────────────────────────────────

    def cancel(self, broker_order_id: str) -> None:
        argv = ["--order-id", broker_order_id, "--json"]
        try:
            proc = self._run_script(_CANCEL_ORDER_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"cancel_order.py timeout: {e}") from e

        if proc.returncode != 0:
            raise BrokerError(
                f"cancel_order.py failed (rc={proc.returncode}): "
                f"{(proc.stderr or '')[:200]}"
            )

        # 成功時は stdout が空でもキャンセル成功とみなす（JSON 必須ではない）

    # ── Positions / Cash ────────────────────────────────────────────────

    def positions(self) -> list[BrokerPosition]:
        raise NotImplementedError(
            "OpenDBroker.positions() is not implemented in WP4 skeleton"
        )

    def cash(self) -> float:
        raise NotImplementedError(
            "OpenDBroker.cash() is not implemented in WP4 skeleton"
        )

    # ── 内部 helper ────────────────────────────────────────────────────

    def _run_script(self, script: str, argv: list[str]) -> subprocess.CompletedProcess:
        """LEGACY スクリプトを実行する（transaction 時刻で timeout 共有）。"""
        return run_cli(
            script,
            argv,
            timeout=self._script_timeout,
        )

    @staticmethod
    def _parse_json(stdout: str, source: str) -> dict[str, Any]:
        try:
            data = json.loads(stdout or "{}")
        except json.JSONDecodeError as e:
            raise FatalBrokerError(
                f"{source} returned non-JSON output: {(stdout or '')[:200]}"
            ) from e
        if not isinstance(data, dict):
            raise FatalBrokerError(
                f"{source} returned non-object JSON: {type(data).__name__}"
            )
        return data


__all__ = ["OpenDBroker"]
