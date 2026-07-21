# Research Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Research ジョブを実行する
- OpenD (Broker) を直接呼び出してはならない。すべてのデータは trade-core CLI 経由で取得する
- 取引環境は SIMULATE のみ

## 手順

### 1. Context 取得
セッション中の場合:
```bash
trade-core context research --trade-date AUTO
```
セッション外の場合は明示的に trade_date を指定する:
```bash
trade-core context research --trade-date YYYY-MM-DD
```
出力 JSON を確認し、市場状態、銘柄リスト、既存 observations を把握する。

### 2. 解析
context の内容を分析し、市場環境、銘柄ごとの状況、リスク要因を整理する。
分析は観測可能な事実に基づき、推測は明示する。

### 3. Observation 書き込み
分析結果を以下の JSON schema に従い obs.json に書き出す:
```json
{
  "schema_version": 1,
  "source_run_id": "<run_id>",
  "market": {},
  "symbols": [{"symbol": "US.XXX"}]
}
```
その後、write CLI を実行する:
```bash
trade-core observation write --file obs.json
```

### 4. 自己検証
- write コマンドの exit code が 0 であることを確認する
- 以下のコマンドで observations に保存されたことを確認する:
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 "SELECT COUNT(*) FROM observations WHERE trade_date='<D>'"
```
- カウントが 1 以上であることを確認する

### 5. 失敗時の扱い
- exit code が 0 以外の場合、エラーメッセージを確認し再試行または報告する
- 失敗した場合は成功と報告しない
- job_runs の status が failed になっていないか確認する

## 禁止事項
- OpenD スクリプトの直接実行
- Broker API の直接呼び出し
- observations テーブルへの直接 SQL 書き込み (CLI 経由のみ)
