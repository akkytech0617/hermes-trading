"""設定ファイル読み込み。

``config/default.yaml`` を読み込み、ledger、OpenD スクリプト、
OpenD サブプロセス呼び出しに使用する Python インタープリターのパスを解決する。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# このファイルから 2 階層上をプロジェクトルートとする（src/trade_core -> src -> root）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_CONFIG_PATH = CONFIG_DIR / "default.yaml"
BLOCKLIST_PATH = CONFIG_DIR / "symbols_blocklist.yaml"
HOLIDAYS_PATH = CONFIG_DIR / "us_market_holidays.json"
DEFAULT_DB_PATH = PROJECT_ROOT / ".state" / "ledger.sqlite3"

_UV_TOOL_PYTHON = str(
    Path.home()
    / ".local"
    / "share"
    / "uv"
    / "tools"
    / "trade-core"
    / "bin"
    / "python3"
)
# Legacy fallback (Hermes venv) — 過去互換性のため残すが使用されない想定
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
    """YAML 設定を読み込み、null または相対パスを解決する。

    Parameters
    ----------
    path:
        明示的な YAML 設定ファイルのパス。省略時は ``config/default.yaml``。
    """
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(config_path) as f:
        cfg = yaml.safe_load(f)

    # ledger の DB パスを解決する
    ledger_cfg = cfg.get("ledger", {})

    db_override = os.environ.get("TRADE_CORE_DB_PATH")
    if db_override:
        ledger_cfg["db_path"] = db_override
        cfg["ledger"] = ledger_cfg

    if not ledger_cfg.get("db_path"):
        ledger_cfg["db_path"] = str(DEFAULT_DB_PATH)
        cfg["ledger"] = ledger_cfg

    # OpenD サブプロセス呼び出し用の Python インタープリターを解決する
    # 優先順位: 環境変数 > config (default.yaml) > uv tool venv デフォルト
    env_python = os.environ.get("TRADE_CORE_PYTHON")
    if env_python:
        cfg["python_path"] = env_python
    elif not cfg.get("python_path"):
        cfg["python_path"] = _UV_TOOL_PYTHON

    # OpenD スクリプトディレクトリを解決する
    broker_cfg = cfg.get("broker", {})
    if not broker_cfg.get("opend_scripts_dir"):
        broker_cfg["opend_scripts_dir"] = os.environ.get(
            "OPEND_SCRIPTS_DIR", _LEGACY_OPEND_SCRIPTS
        )
        cfg["broker"] = broker_cfg

    return cfg


def load_blocklist(path: Path | str | None = None) -> set[str]:
    """ブロック対象銘柄（broad ETF + レバレッジ ETF）の集合を返す。"""
    return _load_blocklist(Path(path) if path else BLOCKLIST_PATH)


@lru_cache(maxsize=None)
def _load_blocklist(bl_path: Path) -> set[str]:
    with open(bl_path) as f:
        data = yaml.safe_load(f)
    symbols: set[str] = set()
    for key in ("broad_etfs", "leverage_etfs"):
        symbols.update(data.get(key, []))
    return symbols


def load_holidays(path: Path | str | None = None) -> dict[str, str]:
    """JSON から米国市場の休日を読み込む。

    ``YYYY-MM-DD`` から休日名文字列への dict を返す。
    """
    return _load_holidays(Path(path) if path else HOLIDAYS_PATH)


@lru_cache(maxsize=None)
def _load_holidays(holidays_path: Path) -> dict[str, str]:
    with open(holidays_path) as f:
        data = json.load(f)
    return data["holidays"]
