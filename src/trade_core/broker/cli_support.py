"""LEGACY `opend-skills` の subprocess ラッパ（RM-07 抜粋）。

OpenDBroker が LEGACY の Python スクリプトを呼ぶための共通基盤。
プロジェクト独自: ``trading_utils`` に直接依存しない（NEW の ``trade_core``
パッケージに閉じた import のみ）。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from trade_core.config import _HERMES_VENV_PYTHON, _LEGACY_OPEND_SCRIPTS

# ── 環境変数 fallback ──────────────────────────────────────────────────

PYTHON = os.environ.get("TRADE_CORE_PYTHON", _HERMES_VENV_PYTHON)
OPEND_SCRIPTS_DIR = Path(os.environ.get("OPEND_SCRIPTS_DIR", _LEGACY_OPEND_SCRIPTS))


_DEFAULT_TIMEOUT = 30.0


def run_cli(
    script: str,
    argv: list[str],
    cwd: Path | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> subprocess.CompletedProcess:
    """LEGACY の OpenD Python スクリプトを実行して ``CompletedProcess`` を返す。

    Parameters
    ----------
    script:
        ``OPEND_SCRIPTS_DIR`` からの相対スクリプトパス（例: ``"trade/place_order.py"``）。
    argv:
        スクリプトに渡すコマンドライン引数。
    cwd:
        作業ディレクトリ（任意）。
    timeout:
        秒単位のタイムアウト（既定 30s）。

    Returns
    -------
    subprocess.CompletedProcess
        ``returncode``, ``stdout``, ``stderr`` を含む結果オブジェクト。
    """
    return subprocess.run(
        [PYTHON, str(OPEND_SCRIPTS_DIR / script), *argv],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


__all__ = [
    "OPEND_SCRIPTS_DIR",
    "PYTHON",
    "run_cli",
]
