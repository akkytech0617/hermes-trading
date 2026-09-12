# Measure Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Measure ジョブを実行する
- OpenD (Broker) を呼び出してはならない。すべての集計は trade-core CLI 経由で行う
- 取引環境は SIMULATE のみ
- 当該 trade_date の Research / Decide / Act が完了していることを前提とする
- 最終応答はそのまま Slack に投稿される。`jobs/slack_report_format.md` を必ず読み、
  その契約に従って出力する (20 行以内、Markdown テーブル禁止)

## trade_date (<D>) の決定 — 厳守

本ジョブは朝 05:30-06:00 JST (セッション窓 21:00-06:00 の内側) に実行される。
対象の trade_date は **前夜に始まったセッションの論理日付 (= 実行日の前日)** であり、
実行時点のカレンダー日付ではない。

- 必ず `--trade-date AUTO` (既定値) を使うこと。AUTO はセッション窓内なら
  正しいセッション trade_date に解決される。
- カレンダー日付から自分で <D> を計算して明示指定してはならない。
- コマンド出力 JSON の `trade_date` を <D> として控え、以降の手順・SQL 検証に使う。
- 06:00 JST 以降に遅延実行され AUTO がエラーになる場合のみ、
  <D> = 実行日の前日 (前夜 21:00 のカレンダー日付) を明示指定する。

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
trade-core measure run --trade-date AUTO
```
出力 JSON の `trade_date` が <D> と一致することを確認する。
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

### 5. 異常の収集 (最終応答の前に必ず実行)
本日の異常を収集する。trade-core は異常を `market_flags` テーブル
(severity=error: runtime_cycle_failed, reconcile_drift など) と
NotifyEvents (`$TRADE_CORE_NOTIFY_FILE` の JSONL) に記録する。

```bash
# 本日分の error 異常を market_flags から取得 (ts は JST ISO)
# 注意: ts LIKE '<D>T%' は深夜以降(00:00-05:59)のレコードを取りこぼすため
# session_window の時間範囲 (<D>T21:00 〜 <D+1>T06:00) で検索すること
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT kind, severity, symbol, payload_json, ts FROM market_flags
   WHERE severity='error'
     AND ts >= '<D>T21:00:00+09:00'
     AND ts < '<D+1>T06:00:00+09:00'
   ORDER BY id DESC"

# notify.jsonl の本日分 (error 行) を読む
grep '"severity":"error"' ~/.hermes/scripts/trade-core/.state/notify.jsonl 2>/dev/null | tail -20
```

- このステップを省略してはならない (異常の見逃しを防ぐため)。

### 6. 最終応答 (Slack 配信)
`jobs/slack_report_format.md` の書き方の原則と「tc:measure（成績集計）」の記載例に従う。要点:

- 1 行目: `<信号> 成績集計 MM/DD — <損益の結論を平易な日本語で1行>`
- 本文は自然な文章 1〜2 段落で、売買件数・確定損益・資産合計 (前日比)・保有株・
  異常の有無を伝える。集計のみで判断を伴わないため、事実と次の予定だけでよい
- 異常があれば信号を `⚠️` (自動継続) / `🚨` (要対応) に変え、
  種別・発生時刻・内容を日本語の文章で本文に書く
- `act_ok=false` の場合は必ず `🚨` にし、原因 (注文の宙づり、口座残高と帳簿のズレなど) を
  1 文で明示する
- ラベル (*事実*: 等)・章立て・値の羅列は使わない。snapshots / act_ok / measure_ok 等の
  内部用語は書かない
- 締めに「05:40 にふりかえりと本日のまとめを投稿します」を 1 文
- 実行した SQL・snapshot の全カラムは書かない
- **売買件数・確定損益・資産合計 (前日比)・保有株は、当日の trades / orders / fills /
  performance_snapshots の実データから書く。記載例や前日の報告のサンプル値
  (`〈…〉` プレースホルダの中身) を転記しない**

## 禁止事項
- Broker / OpenD への直接アクセス
- performance_snapshots への直接 SQL 書き込み (CLI 経由のみ)
- SELL 実行 (本ジョブは Measure のみで売買判断は禁止)
