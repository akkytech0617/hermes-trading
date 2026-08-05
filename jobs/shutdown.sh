#!/usr/bin/env bash
# shutdown.sh — trade-core 統合終了パイプライン
# 火-土 JST 06:00 頃に Hermes cron (tc:shutdown, no_agent) から実行される。
# stdout はそのまま Slack スレッドに投稿されるため、平常時は 1 行に抑える。
# 各 step の詳細ログは .state/logs/shutdown-YYYYMMDD.log に残す。
#
# Sequence:
#   [1] runtime-stop.sh — trade-core Runtime に graceful SIGTERM
#   [2] opend-stop.sh   — OpenD コンテナ停止
#
# 各 step は独立（1 つの失敗が次を阻害しない）。

set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

LOG_DIR="$SCRIPT_DIR/../.state/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/shutdown-$(date '+%Y%m%d').log"

errors=0
detail=""

run_step() {
    local name="$1" script="$2" out rc
    out=$(bash "$script" 2>&1)
    rc=$?
    {
        echo "--- [${name}] $(date '+%Y-%m-%d %H:%M:%S %Z') (exit=${rc})"
        echo "${out}"
    } >> "$LOG_FILE"
    if [ "$rc" -ne 0 ]; then
        errors=$((errors + 1))
        detail="${detail}
${name} 失敗 (exit=${rc}):
${out}"
    fi
}

run_step "runtime-stop" runtime-stop.sh
run_step "opend-stop" opend-stop.sh

if [ "$errors" -eq 0 ]; then
    echo "✅ システム停止 $(date '+%m/%d %H:%M') — 本日のセッションを終了しました（エラー 0 件）"
else
    echo "⚠️ システム停止 $(date '+%m/%d %H:%M') — 停止処理で ${errors} 件のエラー。詳細: ${LOG_FILE}"
    echo "${detail}"
fi
