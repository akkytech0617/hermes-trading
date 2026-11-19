# Research Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Research ジョブを実行する
- OpenD (Broker) を直接呼び出してはならない。すべてのデータは trade-core CLI 経由で取得する
- 取引環境は SIMULATE のみ
- 最終応答はそのまま Slack に投稿される。`jobs/slack_report_format.md` を必ず読み、
  その契約に従って出力する (20 行以内、Markdown テーブル禁止)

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

**セクター駆動要因の記録 (必須)**: 保有中のセクター ETF がある場合
(XLE/XLK/XLF/XLV/XLI 等が positions に含まれる、または保有個別株の所属セクター)、
そのセクターの駆動要因の現状を market に記録する:
- エネルギー: 原油 (WTI/Brent) のレベルと直近の方向、金利の影響
- テック: 金利トレンド、主要銘柄の決算・AI 需要関連の材料
- 金融: 金利トレンド、景気見通し
- ヘルスケア: 政策・業績材料
- 資本財: 景気指標
記録形式は自由 (market オブジェクト内の `sector_drivers` キー等) だが、
**方向 (上昇/下落/横ばい) と根拠となった事実**を必ず含めること。
これにより policy/policy2 ジョブが駆動要因ベースの Exit 判断を行える。
外部ソース由来の近似値には出典と confidence を明記すること (既存の慣行どおり)。
駆動要因のデータが取得できない場合は、その旨を明記すること
(データなしを「問題なし」と解釈しない)。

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

### 6. 最終応答 (Slack 配信)
`jobs/slack_report_format.md` の書き方の原則と「tc:research（市場チェック）」の記載例に従う。要点:

- 1 行目: `<信号> 市場チェック MM/DD — <結論を平易な日本語で1行>`
- 本文は自然な文章 2〜3 段落。保有株・現金の現状と、前日の市場で目立った銘柄
  (強い 3〜4 / 弱い 2〜3、社名表記) を伝え、「市場が開く前なので売買しない」ことを
  理由とセットで書く
- ラベル (*事実*: 等)・章立て・値の羅列は使わない。全銘柄の列挙は禁止。
  リスク要因は high のみ 1 文で織り込む (medium/info は Ledger にあるので載せない)
- 用語翻訳表に従う。PRE / RTH / HOLD / obs_id / flags 等の内部用語・内部 ID は書かない
- 締めに「22:00 に今日の作戦を立てます」を 1 文
- 自己検証の内訳・実行した SQL は書かない
- **銘柄名・株数・金額はすべて当日の context / Ledger の実データから書く。
  記載例や前日の報告のサンプル値 (`〈…〉` プレースホルダの中身) を転記しない**

## 禁止事項
- OpenD スクリプトの直接実行
- Broker API の直接呼び出し
- observations テーブルへの直接 SQL 書き込み (CLI 経由のみ)
