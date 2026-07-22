"""WP7 の Notifier: anomaly / no_change 5回連続 / reconcile drift を通知する。

設計:
- Notifier は Protocol で send() のみ。実装は例外を絶対に外に出さない
  （notify が呼ばれたルーチン (measure / improve) を止めない）。
- 既定実装は LoggingNotifier（stdout に JSON 1 行）と FileNotifier（debug 用）。
- WP7 では Slack 送信は実装しない（OQ-5 と同様の deferred）。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NotifyEvent:
    """1 つの通知イベント。"""

    kind: str  # "no_change_5x" / "reconcile_drift" / "measure_failed" / ...
    severity: str  # "info" | "warning" | "error"
    payload: dict[str, Any] = field(default_factory=dict)
    ts: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "severity": self.severity,
            "payload": dict(self.payload),
            "ts": self.ts or datetime.now().isoformat(),
        }


class Notifier(Protocol):
    """Notifier プロトコル。send() のみ。例外は呼び出し側の責務。"""

    def send(self, event: NotifyEvent) -> bool: ...


def safe_send(notifier: Notifier, event: NotifyEvent) -> bool:
    """send() を try/except でラップして send 結果を bool で返す。

    戻り値: `send()` の戻り値、または例外時は False。
    ルーチン側は ``safe_send`` を経由して呼べば、notify の障害でメイン
    ロジックが止まらないことを保証できる。
    """
    try:
        return bool(notifier.send(event))
    except Exception as exc:  # noqa: BLE001 - 例外を握りつぶして通知失敗として記録
        logger.warning(
            "Notifier %r raised an exception for %s: %s",
            notifier,
            event.kind,
            exc,
        )
        return False


class LoggingNotifier:
    """既定実装: logger で 'INFO' レベル出力 + stdout に JSON 1 行。"""

    name = "logging"

    def send(self, event: NotifyEvent) -> bool:
        try:
            line = json.dumps(event.to_dict(), sort_keys=True, default=str)
        except (TypeError, ValueError):
            line = json.dumps(
                {"kind": event.kind, "severity": event.severity}
            )
        logger.info("notify: %s", line)
        return True


class FileNotifier:
    """ファイル追記実装（JSONL）。

    テストやローカル運用で通知ログをファイルに残したいときに使う。
    """

    name = "file"

    def __init__(self, path: str) -> None:
        self._path = path

    def send(self, event: NotifyEvent) -> bool:
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event.to_dict(), sort_keys=True, default=str))
                f.write("\n")
            return True
        except OSError as exc:
            logger.warning(
                "FileNotifier(%s) failed to write: %s", self._path, exc
            )
            return False


class CompositeNotifier:
    """複数の Notifier を束ねる。1 つでも True を返せば success 扱い。"""

    name = "composite"

    def __init__(self, notifiers: list[Notifier]) -> None:
        self._notifiers = list(notifiers)

    def send(self, event: NotifyEvent) -> bool:
        ok_any = False
        for n in self._notifiers:
            try:
                if n.send(event):
                    ok_any = True
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "CompositeNotifier child %r raised for %s: %s",
                    n,
                    event.kind,
                    exc,
                )
        return ok_any


# ── 既定 Notifier 解決（config-driven でも manual でも使える） ──────


def default_notifier() -> Notifier:
    """LoggingNotifier を返すシンプル既定実装。

    環境変数 ``TRADE_CORE_NOTIFY_FILE`` が指定されていれば
    FileNotifier を追加した CompositeNotifier を返す。
    """
    notifiers: list[Notifier] = [LoggingNotifier()]
    extra = os.environ.get("TRADE_CORE_NOTIFY_FILE")
    if extra:
        notifiers.append(FileNotifier(extra))
    if len(notifiers) == 1:
        return notifiers[0]
    return CompositeNotifier(notifiers)


__all__ = [
    "NotifyEvent",
    "Notifier",
    "safe_send",
    "LoggingNotifier",
    "FileNotifier",
    "CompositeNotifier",
    "default_notifier",
]
