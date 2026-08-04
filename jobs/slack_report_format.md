# Slack 最終応答フォーマット契約

tc:research / tc:policy / tc:policy2 / tc:intraday / tc:measure / tc:improve の **最終応答**は、そのまま
Slack スレッドに投稿される（deliver = `slack:<channel>:<thread_ts>`）。
Slack は Markdown を描画しないため、以下の契約を厳守する。

## 0. 大原則

**「スクロールせずに 3 秒で状況が分かる」ことが唯一の目的。**
監査ログは Ledger にある。Slack は監査ログの置き場ではない。

- 全体で **20 行以内 / 1200 文字以内**。超えたら削る（詳細ではなく行数を削る）。
- 読み手は「異常はないか」「何が起きたか」「自分は何かすべきか」の 3 点だけを知りたい。
- 途中の思考過程・実行したコマンド・SQL・自己検証の詳細は **書かない**。
  自己検証は実施必須だが、結果は 1 行に圧縮する。

## 1. Slack 記法（Markdown ではない）

| 使う | 使わない |
|------|----------|
| `*bold*`（アスタリスク 1 個） | `**bold**`、`__bold__` |
| `` `code` `` | ```` ```code fence```（3行以上のみ許可） ```` |
| `•` または `-` の箇条書き | `#` `##` `###` 見出し |
| 素の改行 | Markdown テーブル `\| a \| b \|` |
| `<!here>`（要対応時のみ） | 絵文字の多用（信号 3 種のみ許可） |

**Markdown テーブルは絶対に使わない。** Slack では桁が揃わず崩れる。
表にしたい内容は `label: value` を ` / ` で連結した 1 行にする。

```
NG:  | 項目 | 値 |
     |------|-----|
     | cash | $1,000,127 |
     | 建玉 | 0 |

OK:  cash $1,000,127 / 建玉 0 / pending 0
```

**強調の乱用禁止。** `*bold*` は 1 メッセージあたり最大 3 箇所。
数値をいちいち太字にすると、どこが重要か分からなくなる。

## 2. 信号（先頭 1 文字目）

| 記号 | 意味 | 使う場面 |
|------|------|----------|
| `✅` | 正常完了・要対応なし | 平常時 |
| `⚠️` | 注意（自動継続済み、人の対応は任意） | degraded / stale / skip あり |
| `🚨` | 要対応（人の判断・操作が必要） | job failed / dangerous 承認待ち / reconcile drift |

`🚨` のときだけ `<!here>` を付ける。それ以外では付けない。

## 3. 共通構造

```
<信号> <job名> <日付> — <結論を1行で>

<状態行: 1〜3行、label value を / 区切り>

<本文: 箇条書き 3〜6行。事実→影響の順>

次: <次に何が起きる / 人が何をすべきか。1行>
```

1 行目（サマリ行）だけで意味が通ること。Slack の通知プレビューは 1 行目しか出ない。

## 4. ジョブ別テンプレート

### tc:research

```
✅ research 07/28 — PRE、価格発見前。エントリー根拠なし

obs_id 3 / job_run 9 success / 銘柄 10 / flags 0

• PRE 23サイクル全銘柄 session_chg=0 → キャッシュ値、αとして扱わない
• 前日RTH強: GOOGL +2.1% MSFT +1.9% AAPL +1.2% XLF +1.0%
• 前日RTH弱: NVDA -5.0% XLE -2.1%
• リスク: nvda_prior_rth_hard_sell (high)、pre_stale_prints (high)

次: policy が本 observation を消費。PRE 段階なので HOLD 想定
```

サマリ行は「市場がどうで、だから何なのか」。observation_id を主役にしない。
銘柄一覧の全列挙は禁止。**強い 3〜4 / 弱い 2〜3 のみ**。

### tc:policy

```
✅ policy 07/28 — 全 policy HOLD、PRE stale で RTH まで待機

intents 0 / holds 1 / decide_ok 1

• p1 v1: HOLD (pre_stale_hold_until_rth) — GOOGL/MSFT/AAPL RTH+0.5%超でBUY候補
• 建玉 0 / cash $1,000,127 → ギャップリスクなし

次: policy2 (23:30) が RTH live データで本判断
```

tc:policy は PRE 暫定判断のため **intents は常に 0**。
HOLD の watchlist 要約 (注目銘柄・条件) を 1 行で書く。

### tc:policy2

```
✅ policy2 07/28 — GOOGL 買い追加、それ以外 HOLD

intents 1 / holds 1 / decide_ok 1

• BUY US.GOOGL 3 @ LIMIT 178.50 (rth_rs_breakout_xlk_above_spx)
• p1 v1: HOLD (no_setup_remaining) — NVDA/XLE 弱含み、エントリー見送り
• PRE watchlist GOOGL 条件達成 → BUY 確定

次: intraday が 00:00 から監視開始
```

BUY/SELL が出た場合は、intent ごとに 1 行で
`BUY US.GOOGL 3 @ LIMIT 326.50 (reason_code)` の形で書く。
PRE (tc:policy) の watchlist との変化があれば 1 行で示す。

### tc:intraday

```
⚠️ intraday 07/29 01:00 — NVDA 急落 -3.2%/15分、XLE 連動安

flags 0 / anomalies 2 / intents 0 / holds 1

• NVDA -3.2% (15min)、XLE -1.8% 連動 — マクロ要因疑い
• p1 v1: HOLD (watch_further) — ポジション0で緊急対応不要

次: 次の intraday チェック (02:00)
```

異常時のみ投稿。異常なしの場合は空文字列を出力し Slack 投稿しない。
ポジションクローズ・新規エントリー時は intents 行を追加する。

### tc:measure

```
✅ measure 07/28 — トレード 0 件、実現損益 $0

snapshots 1 / act_ok 1 / measure_ok 1 / 異常 0

• trades 0 件（当日エントリーなし）
• p1 v1: realized $0 / win_rate — / 累計トレード 0

次: improve が no_change 提案を作成予定
```

異常があれば `⚠️`/`🚨` にして、異常行を状態行の直後に置く:

```
🚨 measure 07/28 — reconcile drift 2銘柄、act_ok=0

• 異常 runtime_cycle_failed x3 (21:14, 21:29, 21:44)
• 異常 reconcile_drift US.NVDA US.XLE → 建玉照合不一致
```

### tc:improve

```
✅ improve 07/28 — no_change、5日連続据え置き

improvement 12 / change_class no_change / improve_ok 1 / loop completed 1

• 提案なし: トレード 0 件で調整根拠なし（consecutive_no_change=5）
• ⚠️ no_change_5x: 5営業日変更なし。方針の妥当性を人が一度見る価値あり

次: 明日 21:30 の daily_thread から次サイクル
```

dangerous 提案が残った場合:

```
🚨 improve 07/28 — 要承認: dangerous 提案 #14 が awaiting_human <!here>

• 提案 #14 retire_policy p1 → 自動適用せず保留
• 承認する場合: `trade-core improve apply --proposal-id 14`（WP9 operations CLI）
```

## 5. 禁止事項

- Markdown テーブル
- `###` 見出し
- 実行したコマンド / SQL の列挙（要承認時の承認コマンド 1 行のみ例外）
- 「1. 市場環境」「6. 自己検証」のような番号付き章立て（Slack では冗長）
- 同じ数値を複数箇所で繰り返す
- 「〜という想定」「〜と思われる」の重ね書き。推測は `(推測)` の 1 語で足りる
- 内部 ID の羅列（source_run_id、cycle_id、observation_id 以外の UUID は載せない）
- 20 行超・1200 文字超

## 6. 出力前セルフチェック（必須）

最終応答を出す直前に、以下を自問する:

1. 1 行目だけ読んで、今日何が起きたか分かるか
2. 20 行 / 1200 文字以内か
3. Markdown テーブルと `###` を使っていないか
4. 人が対応すべきことがあるなら `🚨` と `次:` に書いてあるか
5. 対応すべきことがないのに `🚨` や `<!here>` を使っていないか

1 つでも NO なら書き直す。
