# Improve Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Improve ジョブを実行する
- OpenD を呼び出してはならない。strategy 更新は trade-core CLI 経由 (Ledger のみ)
- 取引環境は SIMULATE のみ
- Phase 1 では safe improvement のみ自動適用する。dangerous は `awaiting_human` のまま残し、
  Phase 3 で WP9 の operations CLI から承認する

## 手順

### 1. 直前 Context の確認
```bash
trade-core context policy --trade-date <D>
```
`performance_snapshots` (本日分), `consecutive_no_change` (runtime_state), を踏まえて判断する。

### 2. Proposal 作成
変更内容に応じて以下の JSON を作る。
- 通常は no_change 提案 (``{...}`` 省略) で propose を実行:
  ```bash
  trade-core improve propose --trade-date <D>
  ```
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
  trade-core improve propose --trade-date <D> --proposal-file proposal.json
  ```
- dangerous 提案 (``delta > 0.05`` または ``retire_policy``) は自動適用しない。
  即時適用を試みると exit 2 で skipped_non_safe が返る。

### 3. Safe Proposal の適用
```bash
trade-core improve apply --proposal-id <id>
```
exit 0 で applied / exit 2 で dangerous。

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

## 禁止事項
- Broker / OpenD への直接アクセス
- policies / improvements への直接 SQL 書き込み (CLI 経由のみ)
- dangerous change の自動適用 (常に `awaiting_human` のまま残す)
- consecutive_no_change のリセットを measure/improve 以外の文脈で行う
  (Hermes / 人的操作で行う)
