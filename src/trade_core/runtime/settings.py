"""Runtime の検証済み設定。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RuntimeSettings:
    env: str = "SIMULATE"
    cycle_sec: float = 120.0
    stale_intent_sec: int = 900
    max_positions: int = 3
    one_trade_cap: float = 0.05
    forced_dd_pct: float = -10.0
    blocklist: frozenset[str] = frozenset()

    @property
    def hard_dd(self) -> float:
        return abs(self.forced_dd_pct) / 100.0

    @classmethod
    def from_config(
        cls,
        config: dict[str, Any],
        blocklist: set[str] | None = None,
    ) -> RuntimeSettings:
        runtime = config.get("runtime", {}) or {}
        risk = config.get("risk", {}) or {}
        return cls(
            env=str(config.get("env", "SIMULATE")),
            cycle_sec=float(runtime.get("cycle_sec", 120)),
            stale_intent_sec=int(runtime.get("stale_intent_sec", 900)),
            max_positions=int(risk.get("max_positions", 3)),
            one_trade_cap=float(risk.get("one_trade_cap", 0.05)),
            forced_dd_pct=float(risk.get("forced_dd_pct", -10.0)),
            blocklist=frozenset(blocklist or set()),
        )
