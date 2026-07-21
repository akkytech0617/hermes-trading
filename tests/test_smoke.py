"""スモークテスト：trade-core パッケージのインポートと基本的な不変条件を確認。"""

import pytest

import trade_core
from trade_core.env import EnvironmentError_, assert_env_allowed


def test_version():
    assert trade_core.__version__ == "0.1.0"


def test_import_succeeds():
    # コアサブモジュールはエラーなくインポートできること
    import trade_core.cli  # noqa: F401
    import trade_core.config  # noqa: F401
    import trade_core.env  # noqa: F401


@pytest.mark.parametrize(
    "env,unlock,should_raise",
    [
        ("SIMULATE", False, False),
        ("REAL", False, True),
        ("REAL", True, False),
        ("PAPER", False, True),
    ],
)
def test_env_validation(env, unlock, should_raise):
    if should_raise:
        with pytest.raises(EnvironmentError_):
            assert_env_allowed(env, cli_unlock_real=unlock)
    else:
        assert assert_env_allowed(env, cli_unlock_real=unlock) == env


def test_env_case_sensitive():
    """小文字の 'simulate' は拒否される（大文字小文字を区別する照合）。"""
    with pytest.raises(EnvironmentError_, match="Unknown env"):
        assert_env_allowed("simulate")


def test_env_empty_string():
    """空文字列の env はエラーを発生させる。"""
    with pytest.raises(EnvironmentError_, match="Unknown env"):
        assert_env_allowed("")
