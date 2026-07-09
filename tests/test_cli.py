"""Tests for the CLI entry point (cli.py)."""

import json

import pytest

from trade_core.cli import main


def test_main_no_args_returns_1(capsys):
    """No arguments -> exit 1, help printed to stderr."""
    rc = main([])
    assert rc == 1
    captured = capsys.readouterr()
    assert "usage:" in captured.err


def test_main_version_flag(capsys):
    """--version -> exit 0, version string printed."""
    rc = main(["--version"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "0.1.0" in captured.out


def test_main_status_command(capsys):
    """status subcommand -> exit 0, valid JSON output."""
    rc = main(["status"])
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["version"] == "0.1.0"
    assert "paused" in data


def test_main_ledger_without_subcommand(capsys):
    """ledger without subcommand -> exit 1 (no func set)."""
    rc = main(["ledger"])
    assert rc == 1


def test_main_unknown_command(capsys):
    """Unknown command -> SystemExit(2) from argparse."""
    with pytest.raises(SystemExit) as exc_info:
        main(["nonexistent"])
    assert exc_info.value.code == 2
