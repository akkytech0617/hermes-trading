#!/usr/bin/env bash
# shutdown.sh — trade-core 統合終了パイプライン
# 火-土 JST 06:00 頃に Hermes cron (tc:shutdown, no_agent) から実行される。
#
# Sequence:
#   [1] runtime-stop.sh — trade-core Runtime に graceful SIGTERM
#   [2] opend-stop.sh   — OpenD コンテナ停止
#
# 各 step は独立（1 つの失敗が次を阻害しない）。

set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

errors=0

echo "=========================================="
echo "trade-core shutdown — $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "=========================================="

# ── Step 1: Runtime stop (graceful SIGTERM) ──
echo ""
echo "--- [1/2] runtime-stop ---"
if bash runtime-stop.sh 2>&1; then
    echo "[OK] runtime-stop"
else
    echo "[WARN] runtime-stop failed (exit=$?) — continuing"
    errors=$((errors + 1))
fi

# ── Step 2: OpenD stop ──
echo ""
echo "--- [2/2] opend-stop ---"
if bash opend-stop.sh 2>&1; then
    echo "[OK] opend-stop"
else
    echo "[WARN] opend-stop failed (exit=$?) — continuing"
    errors=$((errors + 1))
fi

echo ""
if [ "$errors" -eq 0 ]; then
    echo "=========================================="
    echo "✅ shutdown pipeline complete (0 errors)"
    echo "=========================================="
else
    echo "=========================================="
    echo "⚠️ shutdown pipeline complete ($errors error(s))"
    echo "=========================================="
fi
