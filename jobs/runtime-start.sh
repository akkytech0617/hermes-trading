#!/bin/bash
# trade-core Runtime をバックグラウンドで起動する。
# cron がセッション開始前（JST 20:55 頃）に呼び出す。
# PID ファイル (.state/runtime.pid) で二重起動を防止する。

set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PID_FILE="$PROJECT_DIR/.state/runtime.pid"
LOG_FILE="$PROJECT_DIR/.state/runtime.log"
STATE_DIR="$PROJECT_DIR/.state"

mkdir -p "$STATE_DIR"

# 二重起動チェック
if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE" 2>/dev/null || echo "")
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
        echo "Runtime は既に起動中 (PID=$OLD_PID)。起動を中止する。"
        exit 0
    fi
    echo "古い PID ファイルを削除 (PID=$OLD_PID は存在しない)"
    rm -f "$PID_FILE"
fi

# uv tool で隔離された trade-core を使用（Hermes venv に非依存）
PYTHON="${TRADE_CORE_PYTHON:-$HOME/.hermes/hermes-agent/venv/bin/python3}"
TRADE_CORE="${TRADE_CORE_BIN:-$HOME/.local/bin/trade-core}"

# 通知ファイルを設定（指定されていない場合はデフォルトパス）
export TRADE_CORE_NOTIFY_FILE="${TRADE_CORE_NOTIFY_FILE:-$STATE_DIR/notify.jsonl}"

# バックグラウンドで Runtime を起動
nohup $TRADE_CORE runtime run >> "$LOG_FILE" 2>&1 &
RUNTIME_PID=$!
echo "$RUNTIME_PID" > "$PID_FILE"

echo "Runtime 起動完了: PID=$RUNTIME_PID ($(date '+%Y-%m-%d %H:%M:%S %Z'))"
echo "ログ: $LOG_FILE"
echo "PID file: $PID_FILE"
