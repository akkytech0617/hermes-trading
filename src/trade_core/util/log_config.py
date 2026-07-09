"""Logging configuration for trade-core: console + daily-rotating file output.

Ported from legacy trading/utils/log_config.py (RM-03, COPY_EDIT).
Changes: LOG_FILE renamed to trade_core.log.

Usage:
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
    """Configure root logger with console + TimedRotatingFileHandler.

    - Console: stdout
    - File: ~/.hermes/logs/trade_core.log with daily rotation,
      keeping up to 14 days of history.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger()
    logger.setLevel(level)
    # Prevent duplicate handlers on repeated calls
    for h in logger.handlers[:]:
        h.close()
        logger.removeHandler(h)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

    # Console handler (stdout)
    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(formatter)
    logger.addHandler(console)

    # Daily-rotating file handler (14 days retention)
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
