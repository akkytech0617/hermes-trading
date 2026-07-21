"""取引環境の安全ロック。

フェーズ 1 で許可される環境は SIMULATE のみ。
REAL を使用するには、config のフラグと CLI の ``--unlock-real`` フラグの両方が
同時に指定されている必要がある。
"""

from __future__ import annotations

VALID_ENVS = ("SIMULATE", "REAL")


class EnvironmentError_(RuntimeError):
    """取引環境が安全に設定されていない場合に発生する例外。"""


def assert_env_allowed(config_env: str, cli_unlock_real: bool = False) -> str:
    """取引環境を検証する。

    Parameters
    ----------
    config_env:
        ``config/default.yaml`` から読み込んだ ``env`` キーの値。
    cli_unlock_real:
        CLI に ``--unlock-real`` フラグが指定されたかどうか。

    Returns
    -------
    str
        検証済みの環境文字列（``"SIMULATE"`` または ``"REAL"``）。

    Raises
    ------
    EnvironmentError_
        REAL が二重ロックなしで要求された場合、または環境が不明な場合。
    """
    if config_env not in VALID_ENVS:
        raise EnvironmentError_(f"Unknown env: {config_env!r}")

    if config_env == "REAL" and not cli_unlock_real:
        raise EnvironmentError_(
            "REAL env requires BOTH config flag and CLI --unlock-real flag. "
            "Phase 1 must run in SIMULATE."
        )

    return config_env
