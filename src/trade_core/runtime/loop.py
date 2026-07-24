"""AI を含まない常駐 Runtime loop。"""

from __future__ import annotations

import json
import logging
import signal
import threading
from dataclasses import dataclass
from datetime import datetime
from types import FrameType
from typing import Callable
from uuid import uuid4

from trade_core.broker import BrokerPort
from trade_core.env import assert_env_allowed
from trade_core.ledger.repository import LedgerRepository
from trade_core.runtime.queue_drain import (
    DrainResult,
    PollResult,
    drain_pending_intents,
    poll_inflight_orders,
)
from trade_core.runtime.reconcile import reconcile_positions
from trade_core.runtime.safety import enqueue_forced_sells
from trade_core.runtime.settings import RuntimeSettings
from trade_core.util.timebase import current_trade_date, is_holiday, now_jst

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CycleResult:
    cycle_id: str
    trade_date: str | None
    forced_sells: int
    drift_symbols: frozenset[str]
    drain: DrainResult
    poll: PollResult
    status: str = "completed"


class TradingRuntime:
    """BrokerPort と LedgerRepository を接続する常駐 Runtime。"""

    def __init__(
        self,
        repo: LedgerRepository,
        broker: BrokerPort,
        settings: RuntimeSettings,
        clock: Callable[[], datetime] = now_jst,
    ) -> None:
        assert_env_allowed(settings.env)
        self._repo = repo
        self._broker = broker
        self._settings = settings
        self._clock = clock
        self._stop_requested = threading.Event()

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested.is_set()

    def request_stop(self) -> None:
        self._stop_requested.set()

    def run_cycle(self, trade_date: str | None = None) -> CycleResult:
        """1 cycle を最後まで実行する。"""
        cycle_id = str(uuid4())
        now = self._clock()
        resolved_trade_date = trade_date or current_trade_date(now)
        if resolved_trade_date is None:
            result = CycleResult(
                cycle_id=cycle_id,
                trade_date=None,
                forced_sells=0,
                drift_symbols=frozenset(),
                drain=DrainResult(),
                poll=PollResult(),
                status="session_closed",
            )
            self._write_heartbeat(result, now)
            return result

        if is_holiday(resolved_trade_date):
            # 米国市場休日: session_closed と同じ idle 動作
            result = CycleResult(
                cycle_id=cycle_id,
                trade_date=resolved_trade_date,
                forced_sells=0,
                drift_symbols=frozenset(),
                drain=DrainResult(),
                poll=PollResult(),
                status="session_closed",
            )
            self._write_heartbeat(result, now)
            return result

        try:
            broker_positions = self._broker.positions()
            symbols = {str(row["symbol"]) for row in self._repo.get_open_positions()}
            symbols.update(
                str(row["symbol"]) for row in self._repo.list_pending_intents()
            )
            symbols.update(
                str(row["symbol"]) for row in self._repo.list_inflight_orders()
            )
            symbols.update(
                str(row["symbol"]) for row in self._repo.list_active_universe()
            )
            symbols.update(position.symbol for position in broker_positions)

            quotes = self._broker.quotes(sorted(symbols))
            self._repo.insert_market_snapshots(
                cycle_id,
                resolved_trade_date,
                [
                    (quote.symbol, quote.last, quote.invalid)
                    for quote in quotes.values()
                ],
            )
            for quote in quotes.values():
                if quote.invalid or quote.last <= 0:
                    self._repo.insert_market_flag(
                        "snapshot_bad",
                        severity="warning",
                        symbol=quote.symbol,
                        payload_json=json.dumps(
                            {"cycle_id": cycle_id, "last": quote.last},
                            sort_keys=True,
                        ),
                    )

            cash = self._broker.cash()
            market_value = 0.0
            for row in self._repo.get_open_positions():
                quote = quotes.get(str(row["symbol"]))
                mark = (
                    quote.last
                    if quote is not None and not quote.invalid and quote.last > 0
                    else float(row["avg_cost"])
                )
                market_value += int(row["qty"]) * mark
            self._repo.set_runtime_state(
                "account_snapshot",
                json.dumps(
                    {
                        "cash": cash,
                        "portfolio_value": cash + market_value,
                        "ts": now.isoformat(),
                        "cycle_id": cycle_id,
                    },
                    sort_keys=True,
                ),
            )

            drift_symbols = reconcile_positions(
                self._repo,
                broker_positions,
            )
            forced_sells = enqueue_forced_sells(
                self._repo,
                quotes,
                resolved_trade_date,
                self._settings.forced_dd_pct,
            )
            drain = drain_pending_intents(
                self._repo,
                self._broker,
                quotes,
                self._settings,
                drift_symbols,
                now,
            )
            poll = poll_inflight_orders(self._repo, self._broker)
            result = CycleResult(
                cycle_id=cycle_id,
                trade_date=resolved_trade_date,
                forced_sells=forced_sells,
                drift_symbols=frozenset(drift_symbols),
                drain=drain,
                poll=poll,
            )
            self._write_heartbeat(result, now)
            return result
        except Exception as exc:
            self._repo.insert_market_flag(
                "runtime_cycle_failed",
                severity="error",
                payload_json=json.dumps(
                    {
                        "cycle_id": cycle_id,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    },
                    sort_keys=True,
                ),
            )
            failed = CycleResult(
                cycle_id=cycle_id,
                trade_date=resolved_trade_date,
                forced_sells=0,
                drift_symbols=frozenset(),
                drain=DrainResult(),
                poll=PollResult(),
                status="failed",
            )
            self._write_heartbeat(failed, now)
            raise

    def run_forever(self) -> None:
        """停止要求まで cycle を反復する。SIGTERM は cycle 境界で反映する。"""
        previous_handlers = self._install_signal_handlers()
        try:
            while not self._stop_requested.is_set():
                try:
                    self.run_cycle()
                except Exception:
                    logger.exception("Runtime cycle failed")
                if self._stop_requested.wait(self._settings.cycle_sec):
                    break
        finally:
            self._restore_signal_handlers(previous_handlers)

    def _write_heartbeat(self, result: CycleResult, now: datetime) -> None:
        self._repo.set_runtime_state(
            "last_heartbeat",
            json.dumps(
                {
                    "cycle_id": result.cycle_id,
                    "status": result.status,
                    "trade_date": result.trade_date,
                    "ts": now.isoformat(),
                },
                sort_keys=True,
            ),
        )

    def _install_signal_handlers(
        self,
    ) -> dict[signal.Signals, signal.Handlers]:
        if threading.current_thread() is not threading.main_thread():
            return {}
        previous: dict[signal.Signals, signal.Handlers] = {}

        def handle_stop(signum: int, frame: FrameType | None) -> None:
            del signum, frame
            self.request_stop()

        for signum in (signal.SIGTERM, signal.SIGINT):
            previous[signum] = signal.getsignal(signum)
            signal.signal(signum, handle_stop)
        return previous

    @staticmethod
    def _restore_signal_handlers(
        previous: dict[signal.Signals, signal.Handlers],
    ) -> None:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
