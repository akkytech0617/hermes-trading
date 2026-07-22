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

## 禁止事項
- Broker / OpenD への直接アクセス
- performance_snapshots への直接 SQL 書き込み (CLI 経由のみ)
- SELL 実行 (本ジョブは Measure のみで売買判断は禁止)
