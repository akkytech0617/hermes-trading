"""CLI エントリポイント（cli.py）のテスト。"""

import json

import pytest

from trade_core.cli import main


def test_main_no_args_returns_1(capsys):
    """引数なし → 終了コード 1、stderr にヘルプが出力される。"""
    rc = main([])
    assert rc == 1
    captured = capsys.readouterr()
    assert "usage:" in captured.err


def test_main_version_flag(capsys):
    """--version → 終了コード 0、バージョン文字列が出力される。"""
    rc = main(["--version"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "0.1.0" in captured.out


def test_main_status_command(capsys):
    """status サブコマンド → 終了コード 0、有効な JSON が出力される。"""
    rc = main(["status"])
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["version"] == "0.1.0"
    assert "paused" not in data


def test_main_ledger_without_subcommand(capsys):
    """ledger サブコマンドなし → 終了コード 1（func が未設定）。"""
    rc = main(["ledger"])
    assert rc == 1


def test_main_unknown_command(capsys):
    """不明なコマンド → argparse から SystemExit(2) が発生する。"""
    with pytest.raises(SystemExit) as exc_info:
        main(["nonexistent"])
    assert exc_info.value.code == 2


@pytest.mark.parametrize("command", [["pause"], ["resume"], ["runtime", "once"]])
def test_removed_runtime_commands_are_rejected(command):
    with pytest.raises(SystemExit) as exc_info:
        main(command)
    assert exc_info.value.code == 2
