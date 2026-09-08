#!/usr/bin/env bash
# startup.sh — trade-core 統合起動パイプライン
# 月-金 JST 21:30 に system crontab から実行される。
#
# Sequence:
#   [1] daily_thread.py  — Slack スレッド作成 + tc:* deliver 更新
#   [2] opend-start.sh   — OpenD コンテナ起動
#   [3] sleep 60         — OpenD 安定待ち
#   [4] runtime-start.sh — trade-core Runtime 起動
#
# 各 step は独立（1 つの失敗が次を阻害しない）。

set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PY="${TRADE_CORE_PYTHON:-$HOME/.hermes/hermes-agent/venv/bin/python3}"
errors=0

echo "=========================================="
echo "trade-core startup — $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "=========================================="

# ── Step 1: daily_thread (祝日ゲート + Slack スレッド作成 + deliver 更新) ──
echo ""
echo "--- [1/4] daily_thread ---"
$PY daily_thread.py 2>&1
ds_exit=$?
if [ "$ds_exit" -eq 2 ]; then
    echo "[STOP] daily_thread: US market holiday — skipping opend-start and runtime-start"
    # holiday — no trading で exit 0 (cron を失敗扱いにしない)
    exit 0
elif [ "$ds_exit" -eq 0 ]; then
    echo "[OK] daily_thread"
else
    echo "[WARN] daily_thread failed (exit=$ds_exit) — continuing"
    errors=$((errors + 1))
fi

# ── Step 2: OpenD start ──
echo ""
echo "--- [2/4] opend-start ---"
if bash opend-start.sh 2>&1; then
    echo "[OK] opend-start"
else
    echo "[WARN] opend-start failed (exit=$?) — continuing"
    errors=$((errors + 1))
fi

# ── Step 3: OpenD 安定待ち ──
echo ""
echo "--- [3/4] sleep 60 (OpenD 安定待ち) ---"
sleep 60
echo "[OK] wait complete"

# ── Step 4: Runtime start ──
echo ""
echo "--- [4/4] runtime-start ---"
if bash runtime-start.sh 2>&1; then
    echo "[OK] runtime-start"
else
    echo "[ERROR] runtime-start failed (exit=$?)"
    errors=$((errors + 1))
fi

echo ""
if [ "$errors" -eq 0 ]; then
    echo "=========================================="
    echo "✅ startup pipeline complete (0 errors)"
    echo "=========================================="
else
    echo "=========================================="
    echo "⚠️ startup pipeline complete ($errors error(s))"
    echo "=========================================="
fi
