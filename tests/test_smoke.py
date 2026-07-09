"""Smoke test: verify trade-core package imports and basic invariants hold."""

import trade_core
from trade_core.env import EnvironmentError_, assert_env_allowed


def test_version():
    assert trade_core.__version__ == "0.1.0"


def test_import_succeeds():
    # Core submodules should import without errors
    import trade_core.cli  # noqa: F401
    import trade_core.config  # noqa: F401
    import trade_core.env  # noqa: F401


def test_simulate_allowed():
    assert assert_env_allowed("SIMULATE") == "SIMULATE"


def test_real_without_unlock_raises():
    try:
        assert_env_allowed("REAL", cli_unlock_real=False)
        assert False, "should have raised"
    except EnvironmentError_:
        pass


def test_real_with_unlock_allowed():
    assert assert_env_allowed("REAL", cli_unlock_real=True) == "REAL"


def test_unknown_env_raises():
    try:
        assert_env_allowed("PAPER")
        assert False, "should have raised"
    except EnvironmentError_:
        pass
