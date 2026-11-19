# Policy2 Job プロンプト (RTH 確定判断)

## 前提
- あなたは Hermes Agent として Policy2 ジョブを実行する
- OpenD (Broker) を直接呼び出してはならない
- 取引環境は SIMULATE のみ
- 最大同時 Position 数は 5、空売り禁止、レバレッジ禁止
- 本ジョブは RTH 開始後 (EDT 23:30 JST = 寄り付き +60分) に実行される。
  ノイズが落ち着いた live データで本判断を下す唯一の機会である。
- 最終応答はそのまま Slack に投稿される。`jobs/slack_report_format.md` を必ず読み、
  その契約に従って出力する (20 行以内、Markdown テーブル禁止)

## trade_date (<D>) の決定 — 厳守

本ジョブはセッション窓 21:00-06:00 JST の内側に実行される。
対象の trade_date は **当日夜 21:00 に始まったセッションの論理日付 (= カレンダー当日)** である。

- 必ず `--trade-date AUTO` (既定値) を使うこと。
- コマンド出力 JSON の `trade_date` を <D> として控え、以降の手順・SQL 検証に使う。

## 手順

### 1. Context 取得
```bash
trade-core context policy --trade-date AUTO
```
出力には active policies、positions、cash、portfolio_value、observations (PRE 分含む)、
market flags、hold_decisions (PRE の tc:policy が書いた watchlist メモ含む) が含まれる。

### 2. PRE 判断の振り返り
context の `observations` と `hold_decisions` から、22:00 の tc:policy が記録した
PRE 段階の観測と watchlist (HOLD の note) を確認する。
これが「RTH で何を watch するか」の指針である。

### 3. 判断 (本判断)
各 active policy について、RTH の live データ (market_snapshots から取得される
現在価格・session_chg) に基づき判断を行う:
- BUY: 新規建玉を推奨する場合
- SELL: 既存 Position の決済を推奨する場合
- HOLD: 現状維持を推奨する場合

PRE の watchlist 条件が満たされた場合は BUY/SELL を実行する。
条件未達・逆行した場合は HOLD とし、reason_code で根拠を簡潔に記載する。

**保有 Position の Exit 判定 (毎回実施)**:

-10% ハードフロア (システム強制) を待つだけの保有はしない。ただし閾値の羅列を
機械的に当てはめるのではなく、**各保有について以下の仮説検証を行い、市況を根拠に
判断する**。数値 (pp / 週数) は参考目安であり、超過自体が売り根拠ではなく
「根拠が崩れたことの兆候」として市況と突き合わせて解釈する:

1. **エントリー根拠は今も成立しているか**: BUY 時の reason (材料・モメンタム・
   セクター主導) を observations (過去の obs) から引き、それが現時点で
   まだ有効かを検証する。材料出尽くし・モメンタム終焉・セクター主導の終わりは
   含み益の有無に関わらず退出候補。
2. **セクター駆動要因は保有継続を支持するか**: 保有が個別株なら所属セクターの、
   セクターETFならそのセクターの駆動要因 (エネルギー=原油・金利、テック=金利・
   決算・AI需要、金融=金利・景気、ヘルスケア=政策・業績、資本財=景気) の
   トレンドを observations の記録から確認する。**駆動要因が下落トレンドに
   転換していれば、含み益があってもセクター全体を売る判断が成立する**
   (実例 2026-10-27〜31: 原油軟化が observations に記録されながら XLE の
   含み益 +15.6% が +1% まで溶け、売り根拠が構造上存在しなかった)。
   駆動要因の判断は obs に記録された事実ベースで行い、先入観で都合よく
   解釈しないこと。
3. **相対的な強さは崩れていないか**: 保有銘柄と所属セクターETF (または
   他セクターETF / 主要指数) のエントリー時点比リターンを market_snapshots から
   計算し、相対劣後の方向と勢いを確認する。明確に劣後し、かつ劣後の理由が
   市況 (材料・駆動要因) から説明できる場合は退出候補。目安: -8pp。
   逆に自セクター並み以上の相対強度を維持している場合は劣後していないと判断し、
   保有継続の根拠になる。
4. **保有期間は当初の相場観と整合しているか**: スイング設計は数日〜数週。
   entry からの日数 (positions.opened_at から計算) が長い保有は、
   「エントリー時の相場観がまだ有効か」を特に厳しく検証する。
   相場観が更新され継続根拠があるなら期間の長さ自体は売り根拠にならない。

SELL 判断の際は reason_code に判定根拠 (どの検証項目で崩れたか + 市況の事実、
例: sector_driver_turned_down_crude) を含めること。保有継続が妥当な場合は HOLD とし、
note に「4 項目それぞれの現時点での検証結果」を簡潔に書くこと
(検証していない項目を「問題なし」と書かないこと)。

**固定閾値への依存禁止**: 本判定は市況の解釈に基づく。単一の数値閾値の
超過/未達だけで SELL/判断しない (ハードフロア -10% のみシステム強制の例外)。

**HOLD 必須契約**: 取引不要と判断した場合は `intents` 配列を空にしてもよいが、
その場合でも必ず各 active policy について `holds` 配列に HOLD レコードを書くこと。
`intents` にも `holds` にも一件も書かない run は契約違反であり、
`loop_runs.decide_ok` が立たない (Decide step は「>=1 intent OR >=1 hold」で完了扱い)。
どの policy も BUY/SELL しない日は全 policy 分の HOLD を必ず記録すること。

### 4. Intents 書き込み
判断結果を以下の JSON schema に従い intents.json に書き出す:
```json
{
  "schema_version": 1,
  "source_run_id": "<run_id>",
  "intents": [
    {
      "symbol": "US.XXX",
      "side": "BUY",
      "qty": 1,
      "limit_price": 100.0,
      "order_style": "LIMIT",
      "reason_code": "...",
      "policy_id": "policy_a"
    }
  ],
  "holds": [
    {"policy_id": "policy_a", "reason_code": "...", "note": "..."}
  ]
}
```
注意:
- BUY は必ず LIMIT + limit_price > 0 とする (MARKETISH BUY は不可)
- SELL は LIMIT または MARKETISH を指定可能
- qty は正の整数
- limit_price は RTH の現在価格 (context の snapshots 参照) を基準に設定すること。
  PRE の stale 価格を使ってはならない。
- 過大な BUY qty は保存時にクランプされるが、適切な数量を指定すること

```bash
trade-core intents write --file intents.json
```

### 5. 自己検証
- write コマンドの exit code が 0 であることを確認する
- 出力された結果 JSON で inserted/clamped/skipped の内訳を確認する
- 以下のコマンドで保存された intents と hold_decisions を確認する:
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 "SELECT intent_id, symbol, side, qty, status FROM intents WHERE trade_date='<D>'"
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 "SELECT * FROM hold_decisions WHERE trade_date='<D>'"
```
- HOLD 必須契約の確認: intents 0 件の日は hold_decisions に全 active policy 分が
  記録されていることを確認する。どちらも 0 件の場合は契約違合なので
  ただちに `trade-core intents write` を HOLD 付きで再実行すること。

### 6. 失敗時の扱い
- exit code が 0 以外の場合、エラーメッセージを確認し再試行または報告する
- 部分的に保存されたか確認し、必要なら再実行する
- 失敗した場合は成功と報告しない

### 7. 最終応答 (Slack 配信)
`jobs/slack_report_format.md` の書き方の原則と「tc:policy2（売買判断）」の記載例に従う。要点:

- 1 行目: `<信号> 売買判断 MM/DD — <売買の結論とその理由を平易な日本語で1行>`
- 売買した日は「何を・いくつ・いくらで・なぜ」を 1〜2 文で書く
  (数量・価格・損益は必ず当日の intents / fills / trades の実値を使う)
- 見送った日は、朝の作戦 (条件) と実際の値動きを対比させ、見送りの理由が文章から
  読み取れるようにする。保有株の状況 (買値比 %) と保有継続の理由も添える
- ラベル (*事実*: 等)・章立ては使わない。BUY/SELL/HOLD/intents 等の内部用語と
  reason_code は書かず、意味を日本語で書く
- clamped/skipped があれば ⚠️ 信号にし、内容を日本語 1 文で本文に加える
- 締めに「深夜 00:00〜03:00 は 1 時間ごとに値動きを見回ります」を 1 文
- **銘柄名・株数・価格・損益はすべて当日の context / Ledger の実データから書く。
  記載例や前日の報告のサンプル値 (`〈…〉` プレースホルダの中身) を転記しない。
  保有していない銘柄を「保有中」と書かないこと (open positions を手順 1 の context で必ず再確認)**

## 禁止事項
- OpenD スクリプトの直接実行
- Broker API の直接呼び出し
- intents テーブルへの直接 SQL 書き込み (CLI 経由のみ)
- MARKETISH BUY の指定
- blocklist 銘柄の指定
- PRE の stale 価格を limit_price に使うこと
