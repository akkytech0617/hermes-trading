"""Environment safety lock.

SIMULATE is the only allowed env in phase 1.  REAL requires BOTH a config
flag AND an explicit CLI ``--unlock-real`` flag to be present simultaneously.
"""

from __future__ import annotations

VALID_ENVS = ("SIMULATE", "REAL")


class EnvironmentError_(RuntimeError):
    """Raised when the trading env is not safely configured."""


def assert_env_allowed(config_env: str, cli_unlock_real: bool = False) -> str:
    """Validate the trading environment.

    Parameters
    ----------
    config_env:
        Value loaded from ``config/default.yaml`` (``env`` key).
    cli_unlock_real:
        Whether the CLI ``--unlock-real`` flag was passed.

    Returns
    -------
    str
        The validated env string (``"SIMULATE"`` or ``"REAL"``).

    Raises
    ------
    EnvironmentError_
        If REAL is requested without the double-lock, or env is unknown.
    """
    if config_env not in VALID_ENVS:
        raise EnvironmentError_(f"Unknown env: {config_env!r}")

    if config_env == "REAL" and not cli_unlock_real:
        raise EnvironmentError_(
            "REAL env requires BOTH config flag and CLI --unlock-real flag. "
            "Phase 1 must run in SIMULATE."
        )

    return config_env
