"""Config loading tests."""

import json

from trade_core.config import (
    BLOCKLIST_PATH,
    HOLIDAYS_PATH,
    load_blocklist,
    load_config,
)


def test_default_env_is_simulate():
    cfg = load_config()
    assert cfg["env"] == "SIMULATE"


def test_risk_params():
    cfg = load_config()
    assert cfg["risk"]["max_positions"] == 3
    assert cfg["risk"]["forced_dd_pct"] == -10.0
    assert cfg["risk"]["allow_short"] is False


def test_blocklist_includes_spy_and_qqq():
    bl = load_blocklist()
    assert "SPY" in bl
    assert "QQQ" in bl
    assert "TQQQ" in bl  # leverage ETF


def test_ledger_path_resolved():
    cfg = load_config()
    assert cfg["ledger"]["db_path"] is not None
    assert "ledger.sqlite3" in cfg["ledger"]["db_path"]


def test_opend_scripts_dir_resolved():
    cfg = load_config()
    assert cfg["broker"]["opend_scripts_dir"] is not None
    assert "futuapi" in cfg["broker"]["opend_scripts_dir"]


def test_python_path_resolved():
    cfg = load_config()
    assert cfg["python_path"] is not None
    assert "python3" in cfg["python_path"]


def test_holidays_json_valid():
    with open(HOLIDAYS_PATH) as f:
        data = json.load(f)
    assert "holidays" in data
    assert isinstance(data["holidays"], dict)
    assert len(data["holidays"]) > 0
    # Spot check a known holiday
    assert "2026-07-03" in data["holidays"]  # Independence Day observed


# ── Environment variable override ────────────────────────────────────────────

def test_env_var_override_python_path(monkeypatch):
    """TRADE_CORE_PYTHON env var overrides python_path."""
    monkeypatch.setenv("TRADE_CORE_PYTHON", "/custom/python3")
    cfg = load_config()
    assert cfg["python_path"] == "/custom/python3"


def test_env_var_override_opend_scripts(monkeypatch):
    """OPEND_SCRIPTS_DIR env var overrides opend_scripts_dir."""
    monkeypatch.setenv("OPEND_SCRIPTS_DIR", "/custom/scripts")
    cfg = load_config()
    assert cfg["broker"]["opend_scripts_dir"] == "/custom/scripts"


def test_load_config_custom_path(tmp_path):
    """load_config accepts a custom YAML file path."""
    custom = tmp_path / "custom.yaml"
    custom.write_text("env: SIMULATE\n")
    cfg = load_config(custom)
    assert cfg["env"] == "SIMULATE"
