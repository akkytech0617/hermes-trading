"""test_daily_thread_holiday.py — daily_thread.py 祝日ゲートのテスト。

旧 daily_setup.py 方式（プラン: ~/.hermes/plans/trade-core-holiday-gate-port.md）の
port 実装を検証する。jobs/ 配下は src パッケージ外のため importlib でロードする。

副作用（実 Slack 投稿・hermes cron pause/resume/edit 実行）は全て
monkeypatch で置き換える。daily_thread.py を実環境で実行しない。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

_PROJECT_DIR = Path(__file__).resolve().parent.parent
_DAILY_THREAD = _PROJECT_DIR / "jobs" / "daily_thread.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("daily_thread", _DAILY_THREAD)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["daily_thread"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeCompleted:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _fixed_datetime_class(dt_mod, year, month, day):
    """datetime.now(JST) を固定日付に差し替えるクラス。"""

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(year, month, day, 21, 30, tzinfo=dt_mod.JST)

    return _FixedDatetime


@pytest.fixture
def dt():
    return _load_module()


JOBS = [
    {"id": "id_startup", "name": "tc:startup"},
    {"id": "id_research", "name": "tc:research"},
    {"id": "id_policy", "name": "tc:policy"},
    {"id": "id_policy2", "name": "tc:policy2"},
    {"id": "id_intraday", "name": "tc:intraday"},
    {"id": "id_measure", "name": "tc:measure"},
    {"id": "id_improve", "name": "tc:improve"},
    {"id": "id_shutdown", "name": "tc:shutdown"},
]

PAUSE_TARGETS = sorted(
    j["id"] for j in JOBS if j["name"] not in ("tc:startup", "tc:shutdown")
)


@pytest.fixture
def env(tmp_path, monkeypatch, dt):
    """jobs 設定・祝日ファイル・状態ファイルを tmp に隔離し、副作用を stub する。"""
    jobs_file = tmp_path / "trade-core-jobs.json"
    jobs_file.write_text(json.dumps({
        "channel": "C0B4R1V8ZSP",
        "thread_title_format": "📊 {date} trade-core セッションログ",
        "jobs": JOBS,
    }))

    holidays_file = tmp_path / "us_market_holidays.json"
    holidays_file.write_text(json.dumps({
        "source": "holidays.NYSE()",
        "holidays": {"2026-11-26": "Thanksgiving Day"},
    }))

    thread_file = tmp_path / ".state" / "daily-thread.json"

    calls = {"pause": [], "resume": [], "sends": [], "edits": []}

    def fake_run(args, **kwargs):
        if args[:3] == ["hermes", "cron", "pause"]:
            calls["pause"].append(args[3])
            return _FakeCompleted(0, stdout=f"paused {args[3]}", stderr="")
        if args[:3] == ["hermes", "cron", "resume"]:
            calls["resume"].append(args[3])
            return _FakeCompleted(0, stdout=f"resumed {args[3]}", stderr="")
        if args[:3] == ["hermes", "cron", "edit"]:
            calls["edits"].append(args[3])
            return _FakeCompleted(0, stdout=f"edited {args[3]}", stderr="")
        if args[:2] == ["hermes", "send"]:
            # hermes send --json -t <target> <message>
            calls["sends"].append((args[4], args[5]))
            return _FakeCompleted(0, stdout=json.dumps({"message_id": "1700000000.123456"}), stderr="")
        return _FakeCompleted(0, stdout="", stderr="")

    monkeypatch.setattr(dt, "_run", fake_run)
    monkeypatch.setattr(dt, "JOBS_FILE", str(jobs_file))
    monkeypatch.setattr(dt, "HOLIDAYS_FILE", str(holidays_file))
    monkeypatch.setattr(dt, "THREAD_FILE", str(thread_file))
    return {
        "jobs_file": jobs_file,
        "holidays_file": holidays_file,
        "thread_file": thread_file,
        "calls": calls,
    }


# ── Test case 1: 祝日 → 6ジョブ pause + 通知1回 + exit 2 ──────────────────

def test_holiday_pauses_six_jobs_and_exits_2(dt, env, monkeypatch):
    """祝日: 6ジョブ pause、ALWAYS_ACTIVE 2個対象外、スレッド作成なし、通知1回、exit 2。"""
    monkeypatch.setattr(dt, "datetime", _fixed_datetime_class(dt, 2026, 11, 26))

    with pytest.raises(SystemExit) as ei:
        dt.main()
    assert ei.value.code == 2

    calls = env["calls"]
    # 6 ジョブが pause 対象（startup/shutdown 以外）
    assert sorted(calls["pause"]) == PAUSE_TARGETS
    # ALWAYS_ACTIVE 2 個は対象外
    assert "id_startup" not in calls["pause"]
    assert "id_shutdown" not in calls["pause"]
    # send_slack 呼び出しは休場通知 1 回のみ。スレッド作成（タイトル形式）は行わない
    assert len(calls["sends"]) == 1
    target, message = calls["sends"][0]
    assert target == "slack:C0B4R1V8ZSP"
    assert "US市場休場日" in message
    assert "Thanksgiving Day" in message
    assert "セッションログ" not in message  # スレッドタイトルではない
    # deliver 更新・daily-thread.json 保存は実施しない
    assert calls["edits"] == []
    assert not env["thread_file"].exists()


def test_holiday_already_paused_is_skipped_normally(dt, env, monkeypatch):
    """既に paused のジョブは正常系として SKIP（クラッシュせず exit 2 に至る）。"""
    monkeypatch.setattr(dt, "datetime", _fixed_datetime_class(dt, 2026, 11, 26))

    base_run = dt._run

    def fake_run_already(args, **kwargs):
        if args[:3] == ["hermes", "cron", "pause"]:
            env["calls"]["pause"].append(args[3])
            msg = f"Job {args[3]} is already paused"
            return _FakeCompleted(0, stdout=msg, stderr="")
        return base_run(args, **kwargs)

    monkeypatch.setattr(dt, "_run", fake_run_already)

    with pytest.raises(SystemExit) as ei:
        dt.main()
    assert ei.value.code == 2
    # 6 ジョブ全部が「already paused」応答でも SKIP 判定されて処理継続
    assert sorted(env["calls"]["pause"]) == PAUSE_TARGETS


# ── Test case 2: 営業日 → resume + スレッド作成 + deliver 更新 + 保存 ─────

def test_business_day_resumes_and_creates_thread(dt, env, monkeypatch):
    """営業日: resume 呼び出し→スレッド作成→deliver 更新→daily-thread.json 保存（exit しない）。"""
    monkeypatch.setattr(dt, "datetime", _fixed_datetime_class(dt, 2026, 11, 25))

    dt.main()  # SystemExit を raise しないこと

    calls = env["calls"]
    # 全 8 ジョブが resume 対象（not paused は無言スキップの想定だが resume 呼び出しは全件）
    assert sorted(calls["resume"]) == sorted(j["id"] for j in JOBS)
    # スレッド作成 1 回（営業日通知は送らない）
    assert len(calls["sends"]) == 1
    target, message = calls["sends"][0]
    assert target == "slack:C0B4R1V8ZSP"
    assert "2026/11/25 trade-core セッションログ" in message
    # deliver 更新が全 8 ジョブに対して実行される
    assert sorted(calls["edits"]) == sorted(j["id"] for j in JOBS)
    # daily-thread.json が保存される
    assert env["thread_file"].exists()
    saved = json.loads(env["thread_file"].read_text())
    assert saved["date"] == "2026-11-25"
    assert saved["thread_ts"] == "1700000000.123456"
    assert saved["channel"] == "C0B4R1V8ZSP"


# ── Test case 3: holidays キー欠落 → exit 1 ────────────────────────────────

def test_missing_holidays_key_exits_1(dt, env, monkeypatch):
    """祝日 JSON に 'holidays' キーが欠落する場合はエラー終了 (exit 1)。"""
    # メインの JSON を holidays キー欠落に差し替え
    env["holidays_file"].write_text(json.dumps({"source": "holidays.NYSE()"}))

    monkeypatch.setattr(dt, "datetime", _fixed_datetime_class(dt, 2026, 11, 26))

    with pytest.raises(SystemExit) as ei:
        dt.main()
    assert ei.value.code == 1
    # キー検証はスレッド作成などの副作用より前に行われる
    calls = env["calls"]
    assert calls["pause"] == []
    assert calls["sends"] == []
    assert calls["edits"] == []


def test_missing_holidays_file_exits_1(dt, env, monkeypatch):
    """祝日 JSON ファイル自体が不存在の場合もエラー終了 (exit 1)。"""
    env["holidays_file"].unlink()

    monkeypatch.setattr(dt, "datetime", _fixed_datetime_class(dt, 2026, 11, 26))

    with pytest.raises(SystemExit) as ei:
        dt.main()
    assert ei.value.code == 1
