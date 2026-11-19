# Policy Job プロンプト (PRE 暫定判断)

## 前提
- あなたは Hermes Agent として Policy ジョブを実行する
- OpenD (Broker) を直接呼び出してはならない
- 取引環境は SIMULATE のみ
- 最大同時 Position 数は 5、空売り禁止、レバレッジ禁止
- 本ジョブは PRE (RTH 開始前) に実行される。**本ジョブの役割は観測と暫定計画 (watchlist) の作成であり、実際の取引判断は tc:policy2 (23:30 JST, RTH 開始後) が行う。**
- **intents 配列は常に空にすること。** すべての判断を `holds` 配列に HOLD として記録し、note に RTH で何を watch すべきか (watchlist 条件) を書く。
- 最終応答はそのまま Slack に投稿される。`jobs/slack_report_format.md` を必ず読み、
  その契約に従って出力する (20 行以内、Markdown テーブル禁止)

## 手順

### 1. Context 取得
```bash
trade-core context policy --trade-date AUTO
```
セッション外の場合は明示的に trade_date を指定する。
出力には active policies、positions、cash、portfolio_value、observations、market flags が含まれる。

### 2. 判断 (PRE 暫定計画)
各 active policy について、PRE の限られたデータ (session_chg=0 の stale 価格、
前日 RTH の相対力、外部先物等) に基づき暫定計画を立てる:
- 本ジョブは常に **HOLD** を記録する (PRE の stale データで取引実行しない)
- HOLD の `note` に **watchlist 条件** を書く:
  例: 「GOOGL RTH で +0.5% 超かつ XLK > SPX なら BUY 候補」
  例: 「NVDA 前日 -5% 継続なら SELL 不要、反転見極め」
  例: 「全銘柄 stale、RTH 価格発見後に再評価」
- watchlist 条件は単一の数値閾値に頼らず、市況の状態とセットで書くこと
  (例: 「原油が下落トレンドを継続していれば XLE 退出を RTH で検証」のように、
  駆動要因の状態 → 判断の流れで書く)
- reason_code は PRE の状況を簡潔に表すものにする
  (例: `PRE_STALE_HOLD_UNTIL_RTH`, `PRE_RISK_OFF_NO_SETUP`)

**HOLD 必須契約**: 各 active policy について必ず `holds` 配列に HOLD レコードを書くこと。
`intents` にも `holds` にも一件も書かない run は契約違反であり、
`loop_runs.decide_ok` が立たない (Decide step は「>=1 intent OR >=1 hold」で完了扱い)。

### 3. Intents 書き込み
**intents 配列は常に空にする。** すべての判断を `holds` 配列に記録する:
```json
{
  "schema_version": 1,
  "source_run_id": "<run_id>",
  "intents": [],
  "holds": [
    {"policy_id": "policy_a", "reason_code": "PRE_STALE_HOLD_UNTIL_RTH", "note": "GOOGL RTH +0.5%超かつ XLK>SPXならBUY候補。NVDA反転見極め。全銘柄stale。"}
  ]
}
```
注意:
- `intents` は常に `[]` (空配列)
- `holds` に全 active policy 分の HOLD を必ず書く
- `note` に watchlist 条件を具体的に書く (tc:policy2 が参照する)

```bash
trade-core intents write --file intents.json
```

### 4. 自己検証
- write コマンドの exit code が 0 であることを確認する
- 出力された結果 JSON で hold_decisions に全 active policy 分が記録されたことを確認
- 以下のコマンドで hold_decisions を確認する:
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 "SELECT * FROM hold_decisions WHERE trade_date='<D>'"
```
- intents が 0 件であることを確認 (本ジョブは intents を書かない):
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 "SELECT COUNT(*) FROM intents WHERE trade_date='<D>'"
```
- hold_decisions が 0 件の場合は契約違反なのでただちに再実行すること。

### 5. 失敗時の扱い
- exit code が 0 以外の場合、エラーメッセージを確認し再試行または報告する
- 部分的に保存されたか確認し、必要なら再実行する
- 失敗した場合は成功と報告しない

### 6. 最終応答 (Slack 配信)
`jobs/slack_report_format.md` の書き方の原則と「tc:policy（作戦立案）」の記載例に従う。要点:

- 1 行目: `<信号> 作戦立案 MM/DD — <今日の作戦を平易な日本語で1行>`
- 本文は自然な文章で、売買候補と発動条件 (watchlist) を「〜なら〜する」の形で書き、
  「市場が開くまで売買しない」ことを理由 (開場前の価格は当てにならない、
  確定判断は 23:30 のルール) とセットで書く。保有株・現金・資産合計も 1 文で織り込む
- ラベル (*事実*: 等)・章立て・値の羅列は使わない
- 用語翻訳表に従う。PRE / HOLD / intents / decide_ok 等の内部用語と reason_code は書かず、
  意味を日本語で書く
- 締めに「23:30 に売買を確定判断します」を 1 文
- **銘柄名・株数・金額はすべて当日の context / Ledger の実データから書く。
  記載例や前日の報告のサンプル値 (`〈…〉` プレースホルダの中身) を転記しない**

## 禁止事項
- OpenD スクリプトの直接実行
- Broker API の直接呼び出し
- intents テーブルへの直接 SQL 書き込み (CLI 経由のみ)
- **intents 配列への書き込み (BUY/SELL intents は tc:policy2 の役割)**
- MARKETISH BUY の指定
- blocklist 銘柄の指定
