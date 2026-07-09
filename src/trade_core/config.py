"""Configuration loader.

Reads ``config/default.yaml`` and resolves paths for ledger, OpenD scripts,
and the Python interpreter used for OpenD subprocess calls.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

# Project root is two levels up from this file (src/trade_core -> src -> root)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_CONFIG_PATH = CONFIG_DIR / "default.yaml"
BLOCKLIST_PATH = CONFIG_DIR / "symbols_blocklist.yaml"
HOLIDAYS_PATH = CONFIG_DIR / "us_market_holidays.json"
DEFAULT_DB_PATH = PROJECT_ROOT / ".state" / "ledger.sqlite3"

_HERMES_VENV_PYTHON = str(
    Path.home() / ".hermes" / "hermes-agent" / "venv" / "bin" / "python3"
)
_LEGACY_OPEND_SCRIPTS = str(
    Path.home()
    / ".hermes"
    / "scripts"
    / "trading"
    / "opend-skills"
    / "skills"
    / "futuapi"
    / "scripts"
)


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """Load the YAML configuration and resolve null/relative paths.

    Parameters
    ----------
    path:
        Optional explicit path to a YAML config file.  Defaults to
        ``config/default.yaml``.
    """
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(config_path) as f:
        cfg = yaml.safe_load(f)

    # Resolve ledger db path
    ledger_cfg = cfg.get("ledger", {})
    if not ledger_cfg.get("db_path"):
        ledger_cfg["db_path"] = str(DEFAULT_DB_PATH)
        cfg["ledger"] = ledger_cfg

    # Resolve Python interpreter for OpenD subprocess calls
    if not cfg.get("python_path"):
        cfg["python_path"] = os.environ.get(
            "TRADE_CORE_PYTHON", _HERMES_VENV_PYTHON
        )

    # Resolve OpenD scripts dir
    broker_cfg = cfg.get("broker", {})
    if not broker_cfg.get("opend_scripts_dir"):
        broker_cfg["opend_scripts_dir"] = os.environ.get(
            "OPEND_SCRIPTS_DIR", _LEGACY_OPEND_SCRIPTS
        )
        cfg["broker"] = broker_cfg

    return cfg


def load_blocklist(path: Path | str | None = None) -> set[str]:
    """Return the set of all blocked symbols (broad + leverage ETFs)."""
    bl_path = Path(path) if path else BLOCKLIST_PATH
    with open(bl_path) as f:
        data = yaml.safe_load(f)
    symbols: set[str] = set()
    for key in ("broad_etfs", "leverage_etfs"):
        symbols.update(data.get(key, []))
    return symbols
