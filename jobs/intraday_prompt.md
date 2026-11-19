# Intraday Job プロンプト (RTH 中モニタリング)

## 前提
- あなたは Hermes Agent として Intraday ジョブを実行する
- OpenD (Broker) を直接呼び出してはならない
- 取引環境は SIMULATE のみ
- 本ジョブは RTH 中 (00:00, 01:00, 02:00, 03:00 JST) に定期実行される
- 最大同時 Position 数は 5、空売り禁止、レバレッジ禁止
- 最終応答はそのまま Slack に投稿される。`jobs/slack_report_format.md` を必ず読み、
  その契約に従って出力する (20 行以内、Markdown テーブル禁止)

## trade_date (<D>) の決定 — 厳守

本ジョブはセッション窓 21:00-06:00 JST の内側 (深夜側) に実行される。
対象の trade_date は **前夜に始まったセッションの論理日付 (= 実行日の前日)** である。

- 必ず `--trade-date AUTO` (既定値) を使うこと。
- コマンド出力 JSON の `trade_date` を <D> として控え、以降の手順・SQL 検証に使う。

## 異常なし時の挙動 — 厳守

異常が検出されない場合は、**最終応答として空文字列のみを出力すること**。
空の出力は Slack に投稿されず、通知ノイズを抑える。
異常の有無にかかわらず、自己検証 (market_flags / snapshot 確認) は必ず実行すること。

## 手順

### 1. Context 取得
```bash
trade-core context policy --trade-date AUTO
```
出力には active policies、positions、cash、portfolio_value、observations、
market flags、hold_decisions、intents が含まれる。

### 2. 異常検知
以下を確認し、要対応の異常があるか判定する。

#### 2a. market_flags (error/severity)
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT kind, severity, symbol, payload_json, ts FROM market_flags
   WHERE severity='error'
     AND ts >= '<D>T21:00:00+09:00'
     AND ts < '<D+1>T06:00:00+09:00'
   ORDER BY id DESC"
```

#### 2b. Runtime cycle 異常
runtime_cycle_failed / reconcile_drift があれば要対応。

#### 2c. 価格急変の検出
直近の market_snapshots から、短期間の急変 (例: 15分以内に ±2% 超の変動) を検出する:
```bash
# 注意: datetime('now') は UTC を返すが ts は JST (+09:00) で格納されるため、
# strftime で JST 形式に変換してから比較すること
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT symbol, last, ts FROM market_snapshots
   WHERE trade_date='<D>'
     AND ts >= strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '-20 minutes', '9 hours')
   ORDER BY symbol, ts"
```
直近スナップショットとその 15 分前のスナップショットを比較し、
急変銘柄を特定する。sqlite3 CLI がない場合は venv python で同等のクエリを実行すること。

#### 2d. ポジション・建玉異常
context の positions と reconcile_drift を確認する。
reconcile_drift_symbols が空でなければ要対応。

### 3. 判定
以下のいずれかの場合は「異常あり」として手順 4 へ進む:
- error severity の market_flags が 1 件以上
- 価格急変 (±2% 超/15分) の銘柄が 1 つ以上
- reconcile_drift_symbols が空でない
- runtime_cycle_failed が直近 30 分以内に発生

いずれも該当しない場合は **空文字列を出力して終了** (Slack 投稿なし)。

### 4. 異常時の対応 (異常ありの場合のみ)

#### 4a. 観測
異常の内容を observation として記録する:
```bash
trade-core observation write --file obs.json
```
obs.json には異常の種類、対象銘柄、価格変動、市場状況を含める。

#### 4b. 判断
異常を踏まえて取引判断を行う:
- SELL: 急落・リスク急増で既存 Position の決済が適切な場合
- BUY: 急落で逆張りエントリーの機会と判断する場合 (慎重に)
- HOLD: 異常を認識するが取引不要と判断する場合

**保有 Position の Exit チェック (該当時のみ)**:
価格急変で保有銘柄が影響を受けている場合、policy2 と同じ仮説検証型 Exit 判定を
適用する (jobs/policy2_prompt.md の「保有 Position の Exit 判定」参照):
- 銘柄 vs 所属セクターETF (または主要指数) のエントリー時点比リターンを
  market_snapshots から計算し、相対劣後の方向・勢いと市況の因果を確認する
  (目安: -8pp。数値のみで判断せず、劣後の理由を obs で検証する)
- 急変が市場全体 (全セクター同時) の場合、個別劣後がなければ慌てて売らない
- セクターETF保有の場合、そのセクターの駆動要因 (エネルギー=原油・金利 等)
  のトレンド転換が急変の原因かを obs から確認する。駆動要因の下落トレンド
  転換は含み益があっても退出候補

SELL の場合は reason_code に判定根拠 (どの検証で崩れたか + 市況の事実) を含めること。

HOLD 必須契約: 取引不要の場合でも各 active policy について holds に記録すること。

```bash
trade-core intents write --file intents.json
```

### 5. 自己検証 (異常時のみ)
- observation write / intents write の exit code が 0 であることを確認
- 保存された observations / intents / hold_decisions を確認

### 6. 最終応答 (Slack 配信、異常時のみ)
`jobs/slack_report_format.md` の書き方の原則と「tc:intraday（監視アラート）」の記載例に従う。要点:

- 1 行目: `<信号> 監視アラート MM/DD HH:MM — <異常と対応を平易な日本語で1行>`
- 本文は自然な文章で「何がどれだけ動き、保有にいくら影響するか」(銘柄は社名表記) と、
  「判断基準 (売却ライン等) に対して今どこにいるから、こうする」という因果を書く
- ラベル (*事実*: 等)・章立ては使わない。flags / anomalies / HOLD 等の内部用語は書かない
- 締めに次のチェック時刻 (または 05:30 の成績集計) を 1 文
- **銘柄名・株数・価格・損益はすべて当日の context / Ledger の実データから書く。
  記載例や前日の報告のサンプル値 (`〈…〉` プレースホルダの中身) を転記しない。
  保有していない銘柄を「保有中」と書かないこと**

## 禁止事項
- OpenD スクリプトの直接実行
- Broker API の直接呼び出し
- 異常がないのに intents を書くこと (無駄な取引リスク)
- 異常がないのに Slack へ投稿すること (通知ノイズ)
- observations / intents テーブルへの直接 SQL 書き込み (CLI 経由のみ)
- MARKETISH BUY の指定
- blocklist 銘柄の指定
