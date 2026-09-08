#!/usr/bin/env python3
"""daily_thread.py — trade-core 日次 Slack スレッド作成 + deliver 更新 + 祝日ゲート.

startup.sh の Step 1 (JST 21:30 月-金) で実行される。
旧 trading/daily_setup.py から祝日チェック・pause/resume を port した
（プラン: ~/.hermes/plans/trade-core-holiday-gate-port.md）。

Flow:
  1. trade-core-jobs.json 読み込み + us_market_holidays.json で祝日判定
  2. 祝日: ALWAYS_ACTIVE 以外を pause -> Slack 通知 -> exit 2
     (startup.sh が opend-start / runtime-start をスキップ)
  3. 営業日: 全ジョブ resume -> スレッド作成 -> deliver 更新 -> 保存
  4. .state/daily-thread.json に {date, thread_ts, channel} を保存

Exit codes:
  0 — スレッド作成・deliver 更新完了
  1 — エラー（設定ファイル不存在・スレッド作成失敗など）
  2 — 本日 (JST) が US 市場祝日（startup.sh は後続ステップをスキップ）

Invoked by: startup.sh (step 1)
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
JOBS_FILE = os.path.join(SCRIPT_DIR, "trade-core-jobs.json")
HOLIDAYS_FILE = os.path.join(SCRIPT_DIR, "..", "config", "us_market_holidays.json")
THREAD_FILE = os.path.join(SCRIPT_DIR, "..", ".state", "daily-thread.json")

# 祝日でも pause しないジョブ（デッドロック防止の教訓: 2026-07-06 旧 daily_setup）
# - tc:startup は翌営業日の resume 担当
# - tc:shutdown は安全側の停止系
ALWAYS_ACTIVE_NAMES = {"tc:startup", "tc:shutdown"}


# -- CLI helpers ----------------------------------------------------------

def _run(args: list) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True)


def cron_pause(job_id: str):
    """hermes cron pause <id> を実行し (ok, msg) を返す。"""
    r = _run(["hermes", "cron", "pause", job_id])
    return r.returncode == 0, (r.stderr.strip() or r.stdout.strip())


def cron_resume(job_id: str):
    """hermes cron resume <id> を実行し (ok, msg) を返す。"""
    r = _run(["hermes", "cron", "resume", job_id])
    return r.returncode == 0, (r.stderr.strip() or r.stdout.strip())


def cron_edit_deliver(job_id: str, deliver: str):
    r = _run(["hermes", "cron", "edit", job_id, "--deliver", deliver])
    return r.returncode == 0, (r.stderr.strip() or r.stdout.strip())


def send_slack(target: str, message: str):
    """Slack にメッセージを送信し、message_id (= thread_ts) を返す。"""
    r = _run(["hermes", "send", "--json", "-t", target, message])
    if r.returncode != 0:
        print(f"[ERROR] hermes send failed: {r.stderr.strip()}", file=sys.stderr)
        return None
    try:
        return json.loads(r.stdout).get("message_id")
    except json.JSONDecodeError:
        print(f"[ERROR] Bad JSON from hermes send: {r.stdout}", file=sys.stderr)
        return None


def load_holidays(path: str) -> dict:
    """us_market_holidays.json を読み、{date: name} 辞書を返す。

    ファイル不存在や 'holidays' キー欠落は FileNotFoundError/KeyError を
    呼び出し元 (main) に伝播させる -> exit 1。
    """
    with open(path) as f:
        return json.load(f)["holidays"]


# -- Main -------------------------------------------------------------------

def main() -> None:
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    today_display = now.strftime("%Y/%m/%d")

    print(f"[INFO] daily_thread: today={today}")

    # -- Load config ----------------------------------------------------
    with open(JOBS_FILE) as f:
        cfg = json.load(f)
    channel = cfg.get("channel", "C0B4R1V8ZSP")
    thread_fmt = cfg.get("thread_title_format", "📊 {date} trade-core セッションログ")
    jobs = cfg.get("jobs", [])

    # -- Holiday check (port of legacy daily_setup.py) -------------------
    try:
        holidays = load_holidays(HOLIDAYS_FILE)
    except FileNotFoundError:
        print(f"[ERROR] Holidays file not found: {HOLIDAYS_FILE}")
        sys.exit(1)
    except KeyError:
        print(f"[ERROR] Holidays file missing 'holidays' key: {HOLIDAYS_FILE}")
        sys.exit(1)
    holiday_name = holidays.get(today, "")

    # ====================================================================
    # HOLIDAY BRANCH
    # ====================================================================
    if holiday_name:
        print(f"[INFO] Today ({today}) is US market holiday: {holiday_name}")

        for job in jobs:
            jid, jname = job["id"], job["name"]
            if jname in ALWAYS_ACTIVE_NAMES:
                print(f"  [SKIP] {jname} ({jid}) — always active")
                continue
            ok, msg = cron_pause(jid)
            if ok:
                print(f"  [OK] Paused: {jname} ({jid})")
            elif "already" in msg.lower() or "paused" in msg.lower():
                print(f"  [SKIP] {jname} ({jid}) — already paused")
            else:
                print(f"  [WARN] {jname} ({jid}): {msg}")

        send_slack(
            f"slack:{channel}",
            f"🔴 本日（{today_display}）は US市場休場日（{holiday_name}）\n"
            f"trade-core の取引ジョブを一時停止しました。翌営業日の21:30に自動再開されます。",
        )
        print(f"[DONE] Holiday handling complete: {today} ({holiday_name})")
        sys.exit(2)

    # ====================================================================
    # BUSINESS DAY BRANCH
    # ====================================================================
    print(f"[INFO] Today ({today}) is a business day")

    # Step 1: Resume any paused jobs (quiet on normal days)
    for job in jobs:
        jid, jname = job["id"], job["name"]
        ok, _msg = cron_resume(jid)
        if ok:
            print(f"  [OK] Resumed: {jname} ({jid})")
        # Silently skip "not paused" — expected on normal days

    # Step 2: Create Slack thread
    thread_title = thread_fmt.replace("{date}", today_display)
    print(f"[INFO] Creating thread: {thread_title}")
    thread_ts = send_slack(f"slack:{channel}", thread_title)
    if not thread_ts:
        print("[ERROR] Failed to create Slack thread — aborting")
        sys.exit(1)
    print(f"  [OK] Thread ts={thread_ts}")

    # Step 3: Update all job deliver targets
    deliver = f"slack:{channel}:{thread_ts}"
    print(f"[INFO] Updating delivers -> {deliver}")
    errors = 0
    for job in jobs:
        jid, jname = job["id"], job["name"]
        ok, msg = cron_edit_deliver(jid, deliver)
        if ok:
            print(f"  [OK] {jname} ({jid})")
        else:
            print(f"  [ERROR] {jname} ({jid}): {msg}")
            errors += 1
    if errors:
        print(f"[WARN] {errors} deliver update(s) failed")

    # Step 4: Save daily-thread.json
    os.makedirs(os.path.dirname(THREAD_FILE), exist_ok=True)
    with open(THREAD_FILE, "w") as f:
        json.dump(
            {"date": today, "thread_ts": thread_ts, "channel": channel},
            f, indent=2, ensure_ascii=False,
        )
    print(f"  [OK] Saved {THREAD_FILE}")

    print(f"[DONE] ✅ {today} daily-thread 完了: \"{thread_title}\", ts={thread_ts}")


if __name__ == "__main__":
    main()
