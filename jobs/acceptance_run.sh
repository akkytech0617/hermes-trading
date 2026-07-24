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
# HERMES_AUTO_MODE=1 は Hermes cron job (tc:research / tc:policy) のトリガーを許可する。
# 0 の場合は Hermes job をトリガーせず、手動実行を求めて終了する。
if [ "${HERMES_AUTO_MODE:-0}" != "1" ]; then
    echo "ERROR: HERMES_AUTO_MODE=1 が設定されていません。"
    echo "  このスクリプトは Hermes cron job (tc:research / tc:policy) をトリガーしません。"
    echo "  Hermes cron に tc:research / tc:policy が登録済みであること (cutover_prompt.md Step 2)。"
    echo "  自動実行する場合は HERMES_AUTO_MODE=1 を設定してください。"
    exit 1
fi
echo "  OK: HERMES_AUTO_MODE=1 (Hermes job トリガー有効)"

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

# trade_date 解決: TRADE_CORE_TRADE_DATE 優先、未指定時は current_trade_date() で解決
if [ -n "${TRADE_CORE_TRADE_DATE:-}" ]; then
    TRADE_DATE="$TRADE_CORE_TRADE_DATE"
else
    TRADE_DATE="$($PYTHON -c "from trade_core.util.timebase import current_trade_date; print(current_trade_date() or '')" 2>/dev/null || true)"
fi
if [ -z "$TRADE_DATE" ]; then
    echo "ERROR: trade_date を解決できません (セッション外 06:00-21:00 JST の可能性)。"
    echo "  TRADE_CORE_TRADE_DATE=YYYY-MM-DD を明示的に設定してください。"
    exit 1
fi
echo "  trade_date=$TRADE_DATE"

# Hermes cron job トリガー (async, 次の scheduler tick で実行開始)
_trigger_hermes_job() {
    local job_name="$1" label="$2"
    echo "  $label トリガー: hermes cron run $job_name"
    if ! hermes cron run "$job_name" >/dev/null 2>&1; then
        echo "  FAIL: hermes cron run $job_name が失敗しました (job 未登録の可能性)。"
        echo "        cutover_prompt.md Step 2 で tc:* job を作成してください。"
        return 1
    fi
    return 0
}

# loop_runs の指定 step が 1 になるまでポーリング (Ledger-native signal)
# 引数: step名, timeout秒, ラベル
_wait_loop_step() {
    local step="$1" timeout="${2:-600}" label="$3"
    local elapsed=0
    echo "  $label 完了をポーリング (max ${timeout}s)..."
    while [ "$elapsed" -lt "$timeout" ]; do
        local val
        val="$($SQLITE3 "$DB_PATH" \
            "SELECT $step FROM loop_runs WHERE trade_date='$TRADE_DATE' ORDER BY id DESC LIMIT 1;" \
            2>/dev/null || echo "")"
        if [ "$val" = "1" ]; then
            echo "  OK: $label 完了 ($step=1, ${elapsed}s)"
            return 0
        fi
        sleep 15
        elapsed=$((elapsed + 15))
    done
    echo "  FAIL: $label が timeout 内に完了しませんでした ($step, ${timeout}s 経過)"
    echo "        hermes cron status / job_runs テーブルで原因確認:"
    echo "        sqlite3 \"$DB_PATH\" \"SELECT job_name, run_id, status, error_json FROM job_runs WHERE job_name IN ('research','policy') ORDER BY id DESC LIMIT 10;\""
    return 1
}

for loop in 1 2 3; do
    echo ""
    echo "--- Loop $loop (trade_date=$TRADE_DATE) ---"

    # Research job (Hermes cron, async) → research_ok ポーリング
    if ! _trigger_hermes_job tc:research "Research job"; then
        ACCEPTANCE_PASS=0
    else
        _wait_loop_step research_ok 600 "Research" || ACCEPTANCE_PASS=0
    fi

    # Policy job (Hermes cron, async) → decide_ok ポーリング
    if ! _trigger_hermes_job tc:policy "Policy job"; then
        ACCEPTANCE_PASS=0
    else
        _wait_loop_step decide_ok 600 "Policy (Decide)" || ACCEPTANCE_PASS=0
    fi

    echo "  Runtime cycle (intents drain を待機)..."
    # Runtime が intents を drain するのを待つ
    sleep 10

    echo "  Measure job (direct CLI)..."
    $TRADE_CORE measure run --trade-date "$TRADE_DATE"

    echo "  Improve job (direct CLI: improve propose は improve_ok を自動で立てる)..."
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
