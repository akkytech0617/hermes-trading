#!/usr/bin/env python3
"""daily_thread.py — trade-core 日次 Slack スレッド作成 + deliver 更新.

startup.sh の Step 1 として JST 21:30 (月-金) に実行される。
旧 trading/daily_setup.py から祝日チェック・pause/resume を削除し、
スレッド作成と deliver 更新のみに簡略化した版。

Flow:
  1. trade-core-jobs.json 読み込み
  2. Slack スレッド（親メッセージ）作成
  3. 戻り値の message_id (= thread_ts) を取得
  4. 各 tc:* ジョブの deliver を slack:<channel>:<thread_ts> に更新
  5. .state/daily-thread.json に {date, thread_ts, channel} を保存

Exit codes:
  0 — スレッド作成・deliver 更新完了
  1 — エラー（設定ファイル不存在・スレッド作成失敗など）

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
THREAD_FILE = os.path.join(SCRIPT_DIR, "..", ".state", "daily-thread.json")


# ── CLI helpers ──────────────────────────────────────────────────────────

def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True)


def cron_edit_deliver(job_id: str, deliver: str) -> tuple[bool, str]:
    r = _run(["hermes", "cron", "edit", job_id, "--deliver", deliver])
    return r.returncode == 0, (r.stderr.strip() or r.stdout.strip())


def send_slack(target: str, message: str) -> str | None:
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


# ── Main ─────────────────────────────────────────────────────────────────

def main() -> None:
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    today_display = now.strftime("%Y/%m/%d")

    print(f"[INFO] daily_thread: today={today}")

    # ── Load config ──────────────────────────────────────────────────────
    with open(JOBS_FILE) as f:
        cfg = json.load(f)
    channel = cfg.get("channel", "C0B4R1V8ZSP")
    thread_fmt = cfg.get("thread_title_format", "📊 {date} trade-core セッションログ")
    jobs = cfg.get("jobs", [])

    # ── Create Slack thread ──────────────────────────────────────────────
    thread_title = thread_fmt.replace("{date}", today_display)
    print(f"[INFO] Creating thread: {thread_title}")
    thread_ts = send_slack(f"slack:{channel}", thread_title)
    if not thread_ts:
        print("[ERROR] Failed to create Slack thread — aborting")
        sys.exit(1)
    print(f"  [OK] Thread ts={thread_ts}")

    # ── Update all job deliver targets ───────────────────────────────────
    deliver = f"slack:{channel}:{thread_ts}"
    print(f"[INFO] Updating delivers → {deliver}")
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

    # ── Save daily-thread.json ───────────────────────────────────────────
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
