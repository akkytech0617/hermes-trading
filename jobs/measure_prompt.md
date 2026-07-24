# Measure Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Measure ジョブを実行する
- OpenD (Broker) を呼び出してはならない。すべての集計は trade-core CLI 経由で行う
- 取引環境は SIMULATE のみ
- 当該 trade_date の Research / Decide / Act が完了していることを前提とする

## 手順

### 1. Trades 確認
直前までに SELL が完了していることを確認する:
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT intent_id_open, intent_id_close, symbol, qty, entry_px, exit_px,
          pnl_abs, pnl_pct, exit_reason FROM trades WHERE trade_date_close='<D>'"
```
行が 0 件でも正常 (その日はトレードなし)。集計結果は空でも記録されるので必ず step 4 まで進める。

### 2. Performance 再計算
```bash
trade-core measure run --trade-date <D>
```
出力 JSON の `snapshots` が `performance_snapshots` に書き込まれた行数。
`act_ok`, `measure_ok` の値も確認する。

- `act_ok=false` の場合は Measure 失敗扱い。原因 (pending intent の stale,
  reconcile_drift_symbols など) を記録して step 4 へ進む。
- `measure_ok=true` のときだけ loop_runs.measure_ok=1。

### 3. 自己検証
- exit code が 0 であることを確認する。
- 以下の SQL で performance_snapshots を確認する:
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT trade_date, policy_id, policy_version, realized_pnl,
          trade_count, win_count, loss_count, win_rate
   FROM performance_snapshots WHERE trade_date='<D>'"
```

### 4. Job 結果の監査
- job_runs に measure job の success/failed 記録が残っていることを確認する。
- measure_ok=true / act_ok 同値のときは loop_runs の一貫性が次の Improve
  job を待たずとも満たせる状態。失敗時は原因をログに残す。

### 5. 異常レポート (Slack 配信前に必ず実行)
本日の異常を収集し、最終応答 (Slack 配信) の冒頭に目立つように掲載する。
trade-core は異常を `market_flags` テーブル (severity=error: runtime_cycle_failed,
reconcile_drift など) と NotifyEvents (`$TRADE_CORE_NOTIFY_FILE` の JSONL) に記録する。

```bash
# 本日分の error 異常を market_flags から取得 (ts は JST ISO)
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT kind, severity, symbol, payload_json, ts FROM market_flags
   WHERE severity='error' AND ts LIKE '<D>T%' ORDER BY id DESC"

# notify.jsonl の本日分 (error 行) を読む
grep '"severity":"error"' ~/.hermes/scripts/trade-core/.state/notify.jsonl 2>/dev/null | tail -20
```

- 異常があれば種別・発生時刻・概要を最終応答にまとめる。
- 異常がない場合は「異常なし」と簡潔に明記する。
- このステップを省略してはならない (異常の見逃しを防ぐため)。

## 禁止事項
- Broker / OpenD への直接アクセス
- performance_snapshots への直接 SQL 書き込み (CLI 経由のみ)
- SELL 実行 (本ジョブは Measure のみで売買判断は禁止)
