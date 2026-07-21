"""trade-core のログ設定: コンソール + 日次ローテーションのファイル出力。

レガシー trading/utils/log_config.py (RM-03, COPY_EDIT) から移植した。
変更点: LOG_FILE を trade_core.log に変更。

使用例:
    from trade_core.util.log_config import setup_logging
    setup_logging()
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

LOG_DIR = Path.home() / ".hermes" / "logs"
LOG_FILE = LOG_DIR / "trade_core.log"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s - %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(level: int = logging.INFO) -> None:
    """ルートロガーにコンソールと TimedRotatingFileHandler を設定する。

    - コンソール: stdout
    - ファイル: ~/.hermes/logs/trade_core.log で日次ローテーション、
      14 日間の履歴を保持する。
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger()
    logger.setLevel(level)
    # 繰り返し呼び出されてもハンドラが重複しないようにする
    for h in logger.handlers[:]:
        h.close()
        logger.removeHandler(h)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

    # コンソールハンドラ（stdout）
    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(formatter)
    logger.addHandler(console)

    # 日次ローテーションのファイルハンドラ（14 日間保持）
    file_handler = logging.handlers.TimedRotatingFileHandler(
        filename=str(LOG_FILE),
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
        utc=False,
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    file_handler.suffix = "%Y-%m-%d"
    logger.addHandler(file_handler)
