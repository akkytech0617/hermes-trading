# trade-core 実装手順書（スリム版）

最終更新: 2026-07-24

## 概要

WP0–WP8 は完了済みです。実行済み手順の全文（WP0–WP9 の詳細定義・横断ルール・依存関係図など）は凍結履歴 [`history/03-implementation-playbook.md`](history/03-implementation-playbook.md) を参照。

本書は進行中・未実行の WP のみを記載します:

- **WP8.5** — 無人ループ完成（フィードバックループを閉じる）← 現在進行中
- **WP9** — 運用・保守 API（未実行）

現行仕様の正本は [`DATA_CONTRACT.md`](DATA_CONTRACT.md)・[`RUNBOOK.md`](RUNBOOK.md)・実装コードを参照。

---

## WP8.5 — 無人ループ完成（フィードバックループを閉じる）

目的: SIMULATE で Research→Decide→Act→Measure→Improve が無人で完走し、`loop_runs.completed` が実運用で積み上がる状態にする。稼働切替の実行は `jobs/cutover_prompt.md` を Hermes がインタラクティブセッションで実行する（本リポジトリ作業では切替を行わない）。

作業項目:
1. ループ完走の配線 — observation write → research_ok、intents write（intent または hold 記録あり）→ decide_ok、improve propose/apply → improve_ok を本番経路で set。米祝日は Runtime が session_closed で idle。
2. policies / universe シード CLI — `trade-core policy upsert/list`、`trade-core universe add/remove/list`、初期シード案（未投入）。
3. Hermes ジョブプロンプト整備 — improve safe 提案の apply 自動化、market_flags / notify.jsonl の異常を Slack 配信へ相乗り、HOLD 記録の明確化、acceptance_run.sh の `hermes cron run` 化、`jobs/cutover_prompt.md`（レガシー trd:* pause、tc:* 8ジョブ登録 [research/policy/policy2/intraday/measure/improve/startup/shutdown]、シード投入、検証、ロールバック）。

DoD:
- FakeBroker e2e で本番経路のみで `completed=1` になるテストが green
- acceptance_run.sh に手動プレースホルダなし
- 全テスト + ruff green
- cutover_prompt.md が Hermes 単独で実行可能（検証・ロールバック込み）
- 初期シード案がリポジトリに存在（未投入）

---

## WP9 — 運用・保守 API

### 目的

Hermes が診断、停止、強制決済、承認、復旧を実行できる。

### 作業内容

1. service/schedule の状態確認、graceful start/stop、dead heartbeat recovery を追加する。
2. `force-close --all|--symbol` を追加し、P1 SELL Intent を enqueue する。
3. parameter、Policy status、dangerous improvement の監査付き変更・承認を追加する。
4. strategy rollback、backup、integrity check、guard 付き restore を追加する。
5. job failure、Runtime anomaly、loop、Intent、Order、Position、performance の
   diagnostics を追加する。
6. 全更新操作に idempotency key、JSON output、exit code、audit row を定義する。

### テスト

| ID | 内容 |
|----|------|
| O1 | force-close と更新操作を再実行しても重複しない |
| O2 | service stop が実行中 cycle を中断しない |
| O3 | override、approval、rollback、restore が原子的かつ監査可能である |
| O4 | operations command が Safety と Runtime を迂回できない |
| O5 | corrupt/incompatible backup の restore を拒否する |
| O6 | diagnostics が正常時・異常時とも安定した JSON を返す |

### DoD

- [ ] O1〜O6 が成功する
- [ ] ユーザーが SSH を直接操作せず、Hermes が診断と承認済み操作を実行できる
- [ ] REAL trading lock は維持し、OQ-5 は Phase 3 へ延期する

### 完了後の状態

通常ルーチンを変更せず、Hermes が診断、停止、強制決済、変更承認、rollback、
backup/restore を実行できる。
