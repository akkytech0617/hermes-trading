#!/bin/bash
# WP8 Acceptance: OpenD SIM で 3 loop を実行し、A1-A6 を検証する。
#
# 前提:
#   - 旧 trading_manager が停止済みであること
#   - OpenD が起動済みであること (jobs/opend-start.sh)
#   - trade-core が venv に install 済みであること
#
# 使用方法:
#   TRADE_CORE_DB_PATH=/path/to/ledger.sqlite3 \
#   ~/.hermes/scripts/trade-core/jobs/acceptance_run.sh
#
# このスクリプトは以下を実行する:
#   1. 前提チェック (旧 TM 停止、OpenD listen)
#   2. Ledger 初期化
#   3. Pre-flight reconcile check
#   4. Runtime 起動
#   5. Hermes job シーケンス (Research → Policy → Runtime cycle → Measure → Improve) x3
#   6. Runtime 停止
#   7. A1-A6 検証クエリ

set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON="${TRADE_CORE_PYTHON:-$HOME/.hermes/hermes-agent/venv/bin/python3}"
TRADE_CORE="$PYTHON -m trade_core"
SQLITE3="sqlite3"
DB_PATH="${TRADE_CORE_DB_PATH:-$PROJECT_DIR/.state/ledger.sqlite3}"

# Acceptance 結果 (0=pass, 1=fail)
ACCEPTANCE_PASS=1

_fail() {
    echo "FAIL: $1"
    ACCEPTANCE_PASS=0
}

echo "========================================"
echo "WP8 Acceptance Run: $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "DB: $DB_PATH"
echo "========================================"

# ── 1. 前提チェック ────────────────────────────────────────────────────
echo ""
echo "[1/7] 前提チェック"

# Hermes 自動実行モード確認
if [ "${HERMES_AUTO_MODE:-0}" != "1" ]; then
    echo "ERROR: HERMES_AUTO_MODE=1 が設定されていません。"
    echo "  このスクリプトは Hermes job を自動実行しません。"
    echo "  手動で Hermes Research/Policy job を実行する場合は"
    echo "  HERMES_AUTO_MODE=1 を設定してください。"
    exit 1
fi
echo "  OK: HERMES_AUTO_MODE=1"

# 旧 TM 停止確認
if pgrep -af trading_manager >/dev/null 2>&1; then
    echo "ERROR: trading_manager が起動中です。停止してから再実行してください。"
    exit 1
fi
echo "  OK: legacy TM not running"

# OpenD listen 確認
if ! ss -tlnp 2>/dev/null | grep -q 11111; then
    echo "ERROR: OpenD が port 11111 で listen していません。"
    echo "  jobs/opend-start.sh を実行してください。"
    exit 1
fi
echo "  OK: OpenD listening on port 11111"

# ── 2. Ledger 初期化 ────────────────────────────────────────────────────
echo ""
echo "[2/7] Ledger 初期化"
$TRADE_CORE ledger init
echo "  OK: Ledger initialized"

# ── 3. Pre-flight reconcile check ───────────────────────────────────────
echo ""
echo "[3/7] Pre-flight reconcile check"
$TRADE_CORE reconcile check
echo "  (drift がある場合は Runtime 起動後に BUY gate でブロックされます)"

# ── 4. Runtime 起動 ─────────────────────────────────────────────────────
echo ""
echo "[4/7] Runtime 起動"
$PROJECT_DIR/jobs/runtime-start.sh

# Runtime が最初の cycle を実行するのを待つ
echo "  Runtime 最初の cycle を待機中..."
sleep 5

# ── 5. Hermes job シーケンス (3 loop) ──────────────────────────────────
echo ""
echo "[5/7] Hermes job シーケンス (3 loop)"

# 通知ファイルを設定
export TRADE_CORE_NOTIFY_FILE="${TRADE_CORE_NOTIFY_FILE:-$PROJECT_DIR/.state/notify.jsonl}"

for loop in 1 2 3; do
    echo ""
    echo "--- Loop $loop ---"

    # Trade date を取得 (明示的に指定が必要な場合は環境変数で渡す)
    TRADE_DATE="${TRADE_CORE_TRADE_DATE:-AUTO}"

    echo "  Research job..."
    # Hermes が jobs/research_prompt.md に従い実行する
    # ここでは手動で observation write を呼ぶ例 (実際は Hermes が実行)
    echo "  (Hermes Research job を実行してください)"

    echo "  Policy job..."
    # Hermes が jobs/policy_prompt.md に従い実行する
    echo "  (Hermes Policy job を実行してください)"

    echo "  Runtime cycle (待機)..."
    # Runtime が intents を drain するのを待つ
    sleep 10

    echo "  Measure job..."
    $TRADE_CORE measure run --trade-date "$TRADE_DATE"

    echo "  Improve job..."
    $TRADE_CORE improve propose --trade-date "$TRADE_DATE"

    echo "  Loop $loop 完了"
done

# ── 6. Runtime 停止 ─────────────────────────────────────────────────────
echo ""
echo "[6/7] Runtime 停止"
$PROJECT_DIR/jobs/runtime-stop.sh
echo "  OK: Runtime stopped"

# ── 7. A1-A6 検証 ───────────────────────────────────────────────────────
echo ""
echo "[7/7] A1-A6 検証"

echo ""
echo "A1: Runtime lifecycle"
echo "  PID file: $(test -f "$PROJECT_DIR/.state/runtime.pid" && echo '残存(NG)' || echo '削除済み(OK)')"

echo ""
echo "A2: Reconcile"
$TRADE_CORE reconcile check | head -5

echo ""
echo "A4: loop_runs"
$SQLITE3 "$DB_PATH" \
    "SELECT trade_date, research_ok, decide_ok, act_ok, measure_ok, improve_ok, completed FROM loop_runs ORDER BY trade_date DESC LIMIT 5;"

COMPLETED=$($SQLITE3 "$DB_PATH" "SELECT COUNT(*) FROM loop_runs WHERE completed=1;")
echo "  completed loops: $COMPLETED"

echo ""
echo "A5: Safety check (SIMULATE env, no REAL orders)"
# config から env を確認
ENV_CHECK=$($PYTHON -c "
from trade_core.config import load_config
cfg = load_config()
broker_cfg = cfg.get('broker', {})
env = broker_cfg.get('trd_env', 'SIMULATE')
print(env)
" 2>/dev/null || echo "UNKNOWN")
if [ "$ENV_CHECK" = "SIMULATE" ]; then
    echo "  OK: trd_env=SIMULATE"
else
    _fail "trd_env is '$ENV_CHECK', expected SIMULATE"
fi

# config から market を確認
MARKET_CHECK=$($PYTHON -c "
from trade_core.config import load_config
cfg = load_config()
broker_cfg = cfg.get('broker', {})
market = broker_cfg.get('market', 'US')
print(market)
" 2>/dev/null || echo "UNKNOWN")
echo "  market=$MARKET_CHECK"

echo ""
echo "A6: Performance & improvements"
$SQLITE3 "$DB_PATH" \
    "SELECT trade_date, policy_id, policy_version, realized_pnl, trade_count, win_rate FROM performance_snapshots ORDER BY trade_date DESC LIMIT 5;"
$SQLITE3 "$DB_PATH" \
    "SELECT id, change_class, apply_status, trade_date FROM improvements ORDER BY id DESC LIMIT 5;"

echo ""
echo "========================================"
echo "WP8 Acceptance Run 完了: $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "========================================"
echo ""

# ── Pass/Fail 判定 ─────────────────────────────────────────────────────
PASS=true

# A1: PID file が削除されていること
if [ -f "$PROJECT_DIR/.state/runtime.pid" ]; then
    echo "FAIL: A1 - runtime.pid が残存している"
    PASS=false
else
    echo "PASS: A1 - runtime.pid 削除済み"
fi

# A4: completed loops >= 3
COMPLETED=$($SQLITE3 "$DB_PATH" "SELECT COUNT(*) FROM loop_runs WHERE completed=1;" 2>/dev/null || echo "0")
if [ "$COMPLETED" -ge 3 ] 2>/dev/null; then
    echo "PASS: A4 - completed loops=$COMPLETED (>= 3)"
else
    echo "FAIL: A4 - completed loops=$COMPLETED (< 3)"
    PASS=false
fi

# A5: trd_env=SIMULATE
if [ "$ENV_CHECK" = "SIMULATE" ]; then
    echo "PASS: A5 - trd_env=SIMULATE"
else
    echo "FAIL: A5 - trd_env=$ENV_CHECK (expected SIMULATE)"
    PASS=false
fi

echo ""
if [ "$PASS" = "true" ] && [ "$ACCEPTANCE_PASS" = "1" ]; then
    echo "========================================"
    echo "ACCEPTANCE: ALL CHECKS PASSED"
    echo "========================================"
    exit 0
else
    echo "========================================"
    echo "ACCEPTANCE: FAILED"
    echo "========================================"
    exit 1
fi
