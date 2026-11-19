# Improve Job プロンプト雛形

## 前提
- あなたは Hermes Agent として Improve ジョブを実行する
- OpenD を呼び出してはならない。strategy 更新は trade-core CLI 経由 (Ledger のみ)
- 取引環境は SIMULATE のみ
- Phase 1 では safe improvement のみ自動適用する。dangerous は `awaiting_human` のまま残し、
  Phase 3 で WP9 の operations CLI から承認する
- 本ジョブはセッション最後の LLM ジョブであり、Slack への出力は 2 通に分かれる:
  1. improve 自体の報告（ふりかえり）→ 手順 9 で `hermes send` によりスレッドへ直接投稿
  2. **最終応答 = 📋 本日のまとめ**（1 日のサマリー報告）→ deliver 経由でスレッドの最後に投稿
- `jobs/slack_report_format.md` を必ず読み、その契約 (結論ファーストの自然な文章、
  用語翻訳表、ラベル・章立て禁止) に従って出力する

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

### 1b. 敗北取引の分析 (必須 — 該当日のみスキップ禁止)

trades テーブルで `trade_date_close='<D>'` かつ `pnl_abs<0` の取引が閉じた日は、
propose の前に必ず敗北分析を行う。**該当取引があるのに no_change を出すことは禁止**
(分析の結果「戦略変更不要」と客観的に判断できた場合のみ、その理由を analysis に
明記した上で no_change を許容する)。

```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT symbol, qty, entry_px, exit_px, pnl_abs, pnl_pct, exit_reason,
          trade_date_open, holding_seconds/86400
   FROM trades WHERE trade_date_close='<D>' AND pnl_abs<0"
```

分析観点 (3 点セット):
1. **エントリー根拠の検証**: 当該銘柄の intents.reason_code (trade_date_open 当日) を引き、
   エントリー時に想定した材料・モメンタムが実際に機能したかを
   market_snapshots の価格推移と照合する。
2. **相対的敗北の切り分け**: 保有期間の銘柄リターンと、その所属セクターETF
   (XLK=テック, XLF=金融, XLE=エネルギー, XLV=ヘルスケア, XLI=資本財) の
   リターンを market_snapshots から比較する。
   - 銘柄が自セクターETFに大きく劣後 (目安 -5pp 以下) → **個別選定の問題**
     → universe_adjust (弱い銘柄の除外) や rule_param_update を検討
   - 銘柄はセクター並みだがセクター全体が下落 → **セクター選択の問題**
     → universe_adjust (強いセクターETFへの入替) や仮説更新を検討
   - 市場全体 (全セクター) が下落 → 事象として受容し、撤退基準の見直しのみ検討
3. **Exit の質**: 損切りが -10% ハードフロア到達 (forced_drawdown) まで粘っていないか、
   より早い退出シグナル (相対劣後拡大・保有期間過大) を捉えられたかを評価する。

分析結果は proposal JSON の `analysis` フィールドに日本語で記載する
(CLI が analysis を improvements.analysis 列に記録する。**changes に analysis を
入れてはならない** — apply 対象から除外される)。

### 1c. 含み益消失 (give-back) の分析 (週次 — 金曜閉鎖日に実施)

負け取引がなくても、**大きい含み益を利益のまま確定できなかった保有**は機会損失として
週次で見直す。金曜 (trade_date の曜日が金) の日は、オープン中の各 position と
直近クローズ分について以下を確認する:

```bash
DB=~/.hermes/scripts/trade-core/.state/ledger.sqlite3
# オープン position のエントリー以降の最高値 (含み益ピーク) と現在値
sqlite3 "$DB" "SELECT p.symbol, p.avg_cost, p.opened_at,
   (SELECT MAX(m.last) FROM market_snapshots m WHERE m.symbol=p.symbol AND m.ts>=p.opened_at),
   (SELECT m.last FROM market_snapshots m WHERE m.symbol=p.symbol ORDER BY m.id DESC LIMIT 1)
 FROM positions p WHERE p.status='open'"
```

- 含み益ピーク (avg_cost 比) が高く (目安 +8% 超) 現在までに大部分を戻している銘柄、
  および直近クローズで同様のパターンがあった場合:
  - その時点で observations に駆動要因の転換記録 (原油軟化・金利上昇等) は
    あったか → **あったのに売れなかった場合は判断経路の問題**であり、
    update_hypothesis (仮説の Exit 条項強化) を検討
  - そもそも駆動要因の記録がなかった場合 → research の記録範囲の問題として
    analysis に明記する (観測の網羅性は人間への報告事項)
- 数値の超過自体は根拠ではない。「ピーク時に比べ市況の何が変わったか」を
  obs で検証し、変わっていないのに溶けたのか、変わったのに売れなかったのかを
  切り分けること。

### 2. Proposal 作成
変更内容に応じて以下の JSON を作る。

**提案アクション一覧** (2026-09-29 拡張):

| action | 分類 | 用途 | 主なフィールド |
|--------|------|------|---------------|
| (省略) | no_change | 変更なし | なし |
| `capital_share_bump` | safe | 資金配分の微調整 | `new_capital_share`, `new_hypothesis`, `delta` |
| `update_hypothesis` | safe | 戦略仮説テキストの更新 | `new_hypothesis` |
| `universe_adjust` | safe | 対象銘柄の追加/除外 | `add` (symbol/kind/reason), `remove` (symbol) |
| `rule_param_update` | dangerous | exit rule 等のパラメータ変更 | `params` (既存 params にマージ) |
| `retire_policy` | dangerous | ポリシー廃止 | `policy_id` |

注意:
- `rule_param_update` は dangerous 分類 → 自動適用されず `awaiting_human` になる。
  それ自体は正常な動作であり、報告で 🚨 + 承認依頼を行うこと。
- `universe_adjust` で **protected 銘柄を remove しようとすると dangerous に
  エスカレートされる**。open position のある銘柄・手動保護銘柄は remove しないこと。
- safe 提案 (`update_hypothesis` / `universe_adjust` / `capital_share_bump`) は
  手順 3 でただちに適用する。

通常は no_change 提案 (``{...}`` 省略) で propose を実行:
  ```bash
  trade-core improve propose --trade-date AUTO
  ```
  出力 JSON の `trade_date` が <D> と一致することを確認する。

safe 提案の例 (analysis は日本語の分析結果を入れる):

```bash
cat > proposal.json <<'JSON'
{
  "action": "update_hypothesis",
  "policy_id": "P1",
  "new_hypothesis": "〈更新後の戦略仮説を具体的に書く〉",
  "analysis": "〈敗北分析または調整理由を日本語で書く〉"
}
JSON
trade-core improve propose --trade-date AUTO --proposal-file proposal.json
```

```bash
cat > proposal.json <<'JSON'
{
  "action": "universe_adjust",
  "policy_id": "P1",
  "add": [{"symbol": "US.XXX", "kind": "sector_etf", "reason": "〈追加理由〉"}],
  "remove": ["US.YYY"],
  "analysis": "〈敗北分析または調整理由を日本語で書く〉"
}
JSON
trade-core improve propose --trade-date AUTO --proposal-file proposal.json
```

- dangerous 提案 (``delta > 0.05`` の capital_share_bump / ``rule_param_update`` /
  ``retire_policy``) は自動適用しない。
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

### 8. 本日のまとめ用データの収集 (最終応答の前に必ず実行)
📋 本日のまとめには当日セッション**全体**の事実が必要。以下を収集する
(手順 1 の context と手順 7 の異常収集の結果は再利用してよい):

```bash
DB=~/.hermes/scripts/trade-core/.state/ledger.sqlite3
# 当日の売買 (注文と約定)
sqlite3 "$DB" "SELECT symbol, side, qty, status FROM intents WHERE trade_date='<D>'"
sqlite3 "$DB" "SELECT symbol, qty, entry_px, exit_px, pnl_abs, exit_reason FROM trades WHERE trade_date_close='<D>'"
# 当日の判断と理由 (様子見の根拠、watchlist の顛末)
sqlite3 "$DB" "SELECT policy_id, reason_code, note FROM hold_decisions WHERE trade_date='<D>'"
# 保有株・現金・資産合計は手順 1 の context 出力から
# 異常 (急変・error flags) は手順 7 の結果から
```

### 9. ふりかえり報告のスレッド投稿 (hermes send)
最終応答は「本日のまとめ」に充てるため、improve 自体の報告はスレッドへ直接投稿する:

```bash
TARGET=$(python3 -c "import json,os;d=json.load(open(os.path.expanduser('~/.hermes/scripts/trade-core/.state/daily-thread.json')));print(f\"slack:{d['channel']}:{d['thread_ts']}\")")
hermes send -t "$TARGET" "<ふりかえり報告本文>"
```

- 本文は `jobs/slack_report_format.md` の書き方の原則と「tc:improve（ふりかえり）」の
  記載例に従う (結論ファーストの自然な文章、判断には必ず理由を添える、内部用語は日本語に翻訳)
- 手順 1b で敗北分析を実施した日は、その分析結果 (なぜ負けたか・何を変える/変えないか)
  をふりかえり本文に織り込む。「損切りした」だけで終わらせない
- 手順 1c (金曜) で含み益消失分析を実施した日は、その結果 (溶けた含み益と
  判断経路の問題の有無) をふりかえり本文に 1〜2 文で織り込む
- `no_change_5x` anomaly が出ていれば ⚠️ 信号にし、
  「5 営業日続けて変更がないため、方針を一度見直す価値があります」のように本文に 1 文加える
- dangerous が awaiting_human で残っていれば `🚨` + `<!here>` とし、
  承認コマンドを 1 行だけ載せる (フォーマット契約の 🚨 例を参照)
- `hermes send` が失敗した場合は、最終応答を「ふりかえり報告 → 本日のまとめ」の順で
  連結して 1 メッセージにする (まとめを必ず最後に置く)

### 10. 最終応答 (Slack 配信) — 📋 本日のまとめ
`jobs/slack_report_format.md` の書き方の原則と「📋 本日のまとめ」の記載例に従い、
当日セッション全体を総括する。要点:

- 1 行目: `📋 本日のまとめ MM/DD — <1 日の結論を平易な日本語で 1 行>`。
  要対応事項が残っている日は先頭を `🚨` にする
- 本文は自然な文章 2〜3 段落。書く順序は時系列ではなく読み手の関心の順
  (結果 → 売買の顛末 → 保有の状況 → システム)
- 売買件数と確定損益、保有株と含み損益 (買値比 %)、資産合計 (前日比)、
  特筆すべき出来事 (急変・異常) を、判断の理由とセットで文章に織り込む。
  理由の書かれていない判断を残さない
- research〜improve の判断と intraday の異常を**すべて統合**する
  (このまとめだけ読めば 1 日が分かる文章にする)
- ラベル (*事実*: 等)・章立ては使わない。reason_code・内部 ID・loop step の内訳・SQL は書かない
- 締めに「次のセッションは今晩 21:30 に始まります」を 1 文 (金曜セッションは「月曜 21:30」)
- **売買件数・確定損益・保有株・資産合計はすべて当日の trades / performance_snapshots /
  context の実データから書く。記載例や前日の報告のサンプル値 (`〈…〉` プレースホルダの
  中身) を転記しない。売買があった日に「売買なし」、保有していない銘柄を「保有中」と
  書かないこと (手順 1 の context と手順 8 の SQL 結果で必ず再確認)**

## 禁止事項
- Broker / OpenD への直接アクセス
- policies / improvements への直接 SQL 書き込み (CLI 経由のみ)
- dangerous change の自動適用 (常に `awaiting_human` のまま残す)
- consecutive_no_change のリセットを measure/improve 以外の文脈で行う
  (Hermes / 人的操作で行う)
