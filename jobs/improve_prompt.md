# Improve Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Improve ジョブを実行する
- OpenD を呼び出してはならない。strategy 更新は trade-core CLI 経由 (Ledger のみ)
- 取引環境は SIMULATE のみ
- Phase 1 では safe improvement のみ自動適用する。dangerous は `awaiting_human` のまま残し、
  Phase 3 で WP9 の operations CLI から承認する
- 最終応答はそのまま Slack に投稿される。`jobs/slack_report_format.md` を必ず読み、
  その契約に従って出力する (20 行以内、Markdown テーブル禁止)

## trade_date (<D>) の決定 — 厳守

本ジョブは朝 05:30-06:00 JST (セッション窓 21:00-06:00 の内側) に実行される。
対象の trade_date は **前夜に始まったセッションの論理日付 (= 実行日の前日)** であり、
実行時点のカレンダー日付ではない。

- 必ず `--trade-date AUTO` (既定値) を使うこと。AUTO はセッション窓内なら
  正しいセッション trade_date に解決される。
- カレンダー日付から自分で <D> を計算して明示指定してはならない
  (2026-07-28 朝にこの誤りで前夜 07-27 の loop_runs が completed にならない事故が発生した)。
- コマンド出力 JSON の `trade_date` を <D> として控え、以降の手順・SQL 検証に使う。
- 06:00 JST 以降に遅延実行され AUTO がエラーになる場合のみ、
  <D> = 実行日の前日 (前夜 21:00 のカレンダー日付) を明示指定する。
- <D> は同朝の measure ジョブと必ず同一。propose の前に job_runs に
  `measure-<D>` の success 行があることを確認し、なければ <D> を疑うこと。

## 手順

### 1. 直前 Context の確認
```bash
trade-core context policy --trade-date AUTO
```
出力 JSON の `trade_date` が <D> である。
`performance_snapshots` (本日分), `consecutive_no_change` (runtime_state), を踏まえて判断する。

### 2. Proposal 作成
変更内容に応じて以下の JSON を作る。
- 通常は no_change 提案 (``{...}`` 省略) で propose を実行:
  ```bash
  trade-core improve propose --trade-date AUTO
  ```
  出力 JSON の `trade_date` が <D> と一致することを確認する。
- safe 提案 (capital_share を +0.01 など微調整):
  ```bash
  cat > proposal.json <<'JSON'
  {
    "action": "capital_share_bump",
    "policy_id": "P1",
    "new_capital_share": 0.06,
    "new_hypothesis": "post-trade tune",
    "delta": 0.01
  }
  JSON
  trade-core improve propose --trade-date AUTO --proposal-file proposal.json
  ```
- dangerous 提案 (``delta > 0.05`` または ``retire_policy``) は自動適用しない。
  即時適用を試みると exit 2 で skipped_non_safe が返る。

### 3. Safe Proposal の適用
`improve propose` の戻り (結果 JSON の `change_class` / `apply_status`) で分岐する:

- `change_class=safe` の場合: ただちに適用する。
  ```bash
  trade-core improve apply --proposal-id <id>
  ```
  exit 0 で `applied`。`improve_ok=1` は本 step で自動的に立つ。
- `change_class=dangerous` (または `improve apply` が exit 2 / `awaiting_human` を返した)
  の場合: **適用してはならない**。`awaiting_human` のまま Ledger に残す。
  最終応答は `🚨` 信号 + `<!here>` にし、1 行目に
  「要承認: dangerous 提案 <id> が awaiting_human」と書いて人間の承認を待つこと
  (WP9 の operations CLI で承認する)。
- `no_change` 提案の場合: 適用不要。`improve_ok=1` は propose で自動的に立つ。

### 4. Rollback (任意)
applied の safe を取り消したいとき:
```bash
trade-core improve rollback --improvement-id <id>
```

### 5. 自己検証
- exit code を確認し、dangerous が混在しないことを保証する。
- 以下の SQL で improvements 行の change_class / apply_status を確認する:
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT id, change_class, apply_status, no_change, trade_date
   FROM improvements WHERE trade_date='<D>'"
```

### 6. Job 結果
- `consecutive_no_change>=5` で no_change_5x anomaly が LoggingNotifier に出る。
  WP8 の実運用では FileNotifier や SlackNotifier に切り替える (将来拡張)。
- 1 step 完了 → `loop_runs.improve_ok=1`、 5 step 全 True で
  `loop_runs.completed=1` が自動再計算される。

### 7. 異常の収集 (最終応答の前に必ず実行)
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

### 8. 最終応答 (Slack 配信)
`jobs/slack_report_format.md` の「tc:improve」テンプレートに従う。要点:

- 1 行目: `<信号> improve MM/DD — <提案の結論1行>` (例: no_change、5日連続据え置き)
- 状態行 1 行: `improvement N / change_class X / improve_ok N / loop completed N`
- 本文は提案内容 1 行 + 適用結果 1 行。no_change なら理由を 1 行。
- `no_change_5x` anomaly が出ていれば `⚠️` 行を 1 行加える。
- dangerous が残っていれば `🚨` + `<!here>`、承認コマンドを 1 行だけ載せる。
- 当日の異常があれば状態行の直後に 1 件 1 行。異常 0 件なら状態行の表記で足りる。
- 最後に `次: <次サイクルの起点>` を 1 行。
- loop 5 step の全内訳・実行した SQL は書かない。`loop completed N` に圧縮する。

## 禁止事項
- Broker / OpenD への直接アクセス
- policies / improvements への直接 SQL 書き込み (CLI 経由のみ)
- dangerous change の自動適用 (常に `awaiting_human` のまま残す)
- consecutive_no_change のリセットを measure/improve 以外の文脈で行う
  (Hermes / 人的操作で行う)
