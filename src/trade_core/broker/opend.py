"""OpenDBroker — LEGACY `opend-skills` の Python スクリプト群に対する薄いラッパ。

WP8 で OpenD SIM マッピングを検証・補強した。各 LEGACY スクリプトの
実際の CLI 引数と JSON レスポンス形式に合わせている。

設計（D6 / RM-09 に整合）:

- ``place_order.py``: ``--code / --side / --quantity / --price / --trd-env / --json``
  を維持。market は code prefix から自動推論される。
- ``get_snapshot.py``: positional args で銘柄コードを渡す。
  レスポンスは ``{"data": [{"code", "last_price", ...}]}`` 形式。
- ``get_orders.py``: ``--market US --trd-env SIMULATE --json`` で当日全注文を取得。
  ``--order-id`` は未対応のため呼び出し側で filter する。
  フィールド: ``dealt_qty`` → filled_qty, ``dealt_avg_price`` → avg_px。
- ``get_portfolio.py``: ``--market US --trd-env SIMULATE --json`` で
  ``{"funds": {"cash": ...}, "positions": [{"code", "qty", "average_cost"}]}`` を取得。
- ``cancel_order.py``: ``--order-id X --trd-env SIMULATE --market US --json``。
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
from pathlib import Path
from typing import Any

from trade_core.broker.cli_support import OPEND_SCRIPTS_DIR, PYTHON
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
_GET_PORTFOLIO_SCRIPT = "trade/get_portfolio.py"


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
        self._market = str(broker_cfg.get("market", "US"))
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

    @property
    def market(self) -> str:
        return self._market

    # ── Quotes ──────────────────────────────────────────────────────────

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """LEGACY ``get_snapshot.py`` を呼んで Quote を返す。

        ``get_snapshot.py`` は銘柄コードを positional args で受け取り、
        ``{"data": [{"code": "US.XXX", "last_price": 123.45, ...}]}`` を返す。
        """
        if not symbols:
            return {}

        norm = [normalize_symbol(s) for s in symbols]
        # positional args で銘柄コードを渡す（--codes ではない）
        argv = [*norm, "--json"]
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
        rows = data.get("data") or []
        if not isinstance(rows, list):
            rows = [rows]
        # code → row の lookup map を構築
        row_map: dict[str, dict[str, Any]] = {}
        for row in rows:
            if isinstance(row, dict):
                code = str(row.get("code", "")).upper()
                if code:
                    row_map[code] = row

        result: dict[str, Quote] = {}
        for sym in norm:
            row = row_map.get(sym)
            if row is None:
                result[sym] = Quote(symbol=sym, last=0.0, invalid=True)
                continue
            try:
                # get_snapshot.py は last_price フィールドを使用
                last = float(
                    row.get("last_price") or row.get("last") or row.get("price") or 0.0
                )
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
        if req.order_style == OrderStyle.MARKETISH:
            last_quotes = self.quotes([sym])
            if last_quotes[sym].invalid:
                raise FatalBrokerError(
                    f"No valid quote for {sym}; cannot determine MARKETISH price"
                )
            last = last_quotes[sym].last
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
            # moomoo OpenD は米国株の価格を tick サイズ (主要株・ETF は cent=2桁)
            # に合致させる必要がある。3桁でも tick 非整合なら
            # "The precision of Price" で拒否される (2026-10-31 実機検証:
            # NVDA 205.935 は拒否、205.93 は受領)。
            f"{price:.2f}",
            "--trd-env",
            "SIMULATE",
            "--json",
        ]
        try:
            proc = self._run_script(_PLACE_ORDER_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"place_order.py timeout for {sym}: {e}") from e

        if proc.returncode != 0:
            # place_order.py は API 拒否時にエラー JSON を stdout に出し rc=1 で
            # 終了する（stderr はほぼ空）。拒否理由を欠落させないため stdout を優先。
            detail = self._extract_error_detail(proc.stdout, proc.stderr)
            raise BrokerError(f"place_order.py failed (rc={proc.returncode}): {detail}")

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
        """``get_orders.py`` で当日全注文を取得し、order_id で filter する。

        ``get_orders.py`` は ``--order-id`` に未対応のため、
        ``--market US --trd-env SIMULATE --json`` で全注文を取得して
        呼び出し側で filter する。
        フィールドマッピング: ``dealt_qty`` → filled_qty, ``dealt_avg_price`` → avg_px。
        """
        argv = [
            "--market",
            self._market,
            "--trd-env",
            "SIMULATE",
            "--json",
        ]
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
        rows = data.get("orders") or []
        if not isinstance(rows, list):
            rows = [rows]
        row = next(
            (
                r
                for r in rows
                if isinstance(r, dict) and str(r.get("order_id", "")) == broker_order_id
            ),
            None,
        )
        if row is None:
            raise FatalBrokerError(f"Order not found in OpenD: {broker_order_id}")
        status = str(row.get("status", "unknown"))
        try:
            # get_orders.py は dealt_qty / dealt_avg_price フィールドを使用
            filled_qty = int(row.get("dealt_qty", 0) or row.get("filled_qty", 0) or 0)
        except (TypeError, ValueError) as e:
            raise FatalBrokerError(
                f"get_orders.py returned non-integer filled_qty: {e}"
            ) from e
        avg_px_raw = row.get("dealt_avg_price") or row.get("avg_px") or row.get("price")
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
        argv = [
            "--order-id",
            broker_order_id,
            "--trd-env",
            "SIMULATE",
            "--market",
            self._market,
            "--json",
        ]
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
        """``get_portfolio.py`` で建玉一覧を取得する。

        ``{"positions": [{"code": "US.XXX", "qty": N, "average_cost": P, ...}]}``
        から ``BrokerPosition`` のリストを構築する。qty=0 は skip する。
        """
        argv = [
            "--market",
            self._market,
            "--trd-env",
            "SIMULATE",
            "--json",
        ]
        try:
            proc = self._run_script(_GET_PORTFOLIO_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"get_portfolio.py timeout: {e}") from e

        if proc.returncode != 0:
            raise BrokerError(
                f"get_portfolio.py failed (rc={proc.returncode}): "
                f"{(proc.stderr or '')[:200]}"
            )

        data = self._parse_json(proc.stdout, "get_portfolio.py")
        raw_positions = data.get("positions") or []
        if not isinstance(raw_positions, list):
            raw_positions = [raw_positions]
        result: list[BrokerPosition] = []
        for p in raw_positions:
            if not isinstance(p, dict):
                continue
            code = str(p.get("code", ""))
            if not code:
                continue
            try:
                qty = int(float(p.get("qty", 0) or 0))
            except (TypeError, ValueError) as e:
                raise FatalBrokerError(
                    f"get_portfolio.py returned non-integer qty for {code}: {e}"
                ) from e
            if qty <= 0:
                continue
            # average_cost を優先し、fallback で cost_price を使う
            avg_cost_raw = p.get("average_cost") or p.get("cost_price") or 0
            try:
                avg_cost = float(avg_cost_raw)
            except (TypeError, ValueError) as e:
                raise FatalBrokerError(
                    f"get_portfolio.py returned non-numeric avg_cost for {code}: {e}"
                ) from e
            result.append(BrokerPosition(symbol=code, qty=qty, avg_cost=avg_cost))
        return result

    def cash(self) -> float:
        """``get_portfolio.py`` の funds.cash から現金残高を返す。"""
        argv = [
            "--market",
            self._market,
            "--trd-env",
            "SIMULATE",
            "--json",
        ]
        try:
            proc = self._run_script(_GET_PORTFOLIO_SCRIPT, argv)
        except subprocess.TimeoutExpired as e:
            raise TransientBrokerError(f"get_portfolio.py timeout: {e}") from e

        if proc.returncode != 0:
            raise BrokerError(
                f"get_portfolio.py failed (rc={proc.returncode}): "
                f"{(proc.stderr or '')[:200]}"
            )

        data = self._parse_json(proc.stdout, "get_portfolio.py")
        funds = data.get("funds") or {}
        if not isinstance(funds, dict):
            funds = {}
        try:
            return float(funds.get("cash", 0) or 0)
        except (TypeError, ValueError) as e:
            raise FatalBrokerError(
                f"get_portfolio.py returned non-numeric cash: {e}"
            ) from e

    # ── 内部 helper ────────────────────────────────────────────────────

    def _run_script(self, script: str, argv: list[str]) -> subprocess.CompletedProcess:
        """LEGACY スクリプトを実行する。

        インスタンスの ``_opend_scripts_dir`` と ``_python_path`` を優先し、
        module-level の fallback は使わない。
        OSError (FileNotFoundError, PermissionError) は FatalBrokerError に
        変換して BrokerError 契約を維持する。
        """
        script_path = str(Path(self._opend_scripts_dir) / script)
        try:
            return subprocess.run(
                [self._python_path, script_path, *argv],
                capture_output=True,
                text=True,
                timeout=self._script_timeout,
            )
        except subprocess.TimeoutExpired:
            raise  # 呼び出し側が TransientBrokerError に変換
        except OSError as e:
            raise FatalBrokerError(
                f"cannot execute {script} via {self._python_path}: {e}"
            ) from e

    @staticmethod
    def _extract_error_detail(stdout: str, stderr: str) -> str:
        """失敗した LEGACY スクリプトのエラー詳細を抽出する。

        place_order.py 等は ``check_ret()`` で API 拒否時にエラー JSON を
        stdout に出して ``sys.exit(1)`` する。stderr はほぼ空のため、
        stdout の JSON (``error`` / ``retMsg`` キー) を優先して返す。
        """
        for stream in (stdout, stderr):
            for line in (stream or "").strip().splitlines():
                stripped = line.strip()
                if not stripped.startswith("{"):
                    continue
                try:
                    data = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict):
                    msg = data.get("error") or data.get("retMsg") or ""
                    if msg:
                        return str(msg)[:300]
        # JSON が見つからなければ stderr 末尾行 → stdout 末尾行の順でフォールバック
        for stream in (stderr, stdout):
            lines = (stream or "").strip().splitlines()
            if lines:
                return lines[-1][:300]
        return "(no error detail captured)"

    @staticmethod
    def _parse_json(stdout: str, source: str) -> dict[str, Any]:
        """stdout から JSON dict を抽出する。

        LEGACY OpenD スクリプトは loguru ログを stdout に混ぜるため、
        素の json.loads(stdout) は失敗する。行ごとにパースを試み、
        最初に成功した JSON オブジェクトを返す (フォールバックで全体)。
        """
        lines = (stdout or "").strip().splitlines()
        # 複数行にまたがる JSON も拾えるよう、全行スキャン
        for line in lines:
            stripped = line.strip()
            if not stripped or not stripped.startswith("{"):
                continue
            try:
                data = json.loads(stripped)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                continue
        # フォールバック: 全体をパース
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
