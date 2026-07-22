#!/bin/bash
# trade-core Runtime に graceful SIGTERM を送信する。
# cron がセッション終了後（JST 06:05 頃）に呼び出す。
# Runtime は実行中 cycle を終えてから終了する（graceful shutdown）。

set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PID_FILE="$PROJECT_DIR/.state/runtime.pid"

if [ ! -f "$PID_FILE" ]; then
    echo "PID ファイルが見つからない: $PID_FILE"
    echo "Runtime は起動していない可能性がある"
    exit 0
fi

PID=$(cat "$PID_FILE" 2>/dev/null || echo "")
if [ -z "$PID" ]; then
    echo "PID ファイルが空です。削除して終了"
    rm -f "$PID_FILE"
    exit 0
fi

if ! kill -0 "$PID" 2>/dev/null; then
    echo "Runtime (PID=$PID) は既に終了している"
    rm -f "$PID_FILE"
    exit 0
fi

echo "Runtime (PID=$PID) に SIGTERM を送信: $(date '+%Y-%m-%d %H:%M:%S %Z')"
kill -TERM "$PID"

# プロセス終了を最大 30 秒待機
for i in $(seq 1 30); do
    if ! kill -0 "$PID" 2>/dev/null; then
        echo "Runtime は正常に終了した (${i}秒)"
        rm -f "$PID_FILE"
        exit 0
    fi
    sleep 1
done

echo "WARN: Runtime が 30 秒以内に終了しなかった。SIGKILL を送信"
kill -KILL "$PID" 2>/dev/null || true
rm -f "$PID_FILE"
echo "Runtime を強制終了した"
