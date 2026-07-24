> **凍結文書（2026-07-24 凍結）**
> この旧システムフィードバックループレビューは凍結された設計履歴です。現行仕様の正本は `docs/DATA_CONTRACT.md`・`docs/RUNBOOK.md`・実装コードを参照。以後更新しない。

# 自動取引フィードバックループ再レビュー（2026-07-09）

調査範囲: hermes-moomoo-trading（~/.hermes/scripts/trading）、Journal、TMログ、プロンプト、スキル。
方針: 調査のみ。コード変更は未実施（ユーザー承認待ち）。

## 1. 結論（1行）

**意思決定は「文章として」出ているが、実行・状態更新・学習へつながる配線が複数箇所で切れており、ループは閉じていない。**

## 2. 設計上の理想ループ vs 実態

```
[Observe] 価格/アラート/ポジション/戦略
    ↓
[Decide]  ルール(確定的) + LLM(助言的)
    ↓
[Act]     RiskGuardian → Executor → OpenD
    ↓
[Record]  Journal (decisions/orders/fills/theses)
    ↓
[Learn]   wrapup / weekly_review / feedback_integrator
    ↓
[Update]  watchlist / strategy / config / prompts
    ↓
[Observe] へ戻る
```

現状は各段で「書くだけ」「読むだけ」「パース失敗でHOLD」「カレンダー日ズレ」が混在し、**Act と Update がほぼ動いていない**。

## 3. 実データ証拠（2026-07-08〜09セッション）

| 項目 | 事実 |
|------|------|
| NVDA | 21株 @215.46、stop=204.69、open thesis のまま |
| 価格 | セッション中 stop を一貫して下回る（例: $196台〜$204台） |
| strategy | 7/8 に sell_candidates に NVDA を2回記録（戦略ジョブは検知できた） |
| LLM raw | 複数回 `{"action":"SELL",...,"confidence":0.95}` を出力 |
| Journal decisions | 上記が **decision=HOLD, confidence=0.0** として記録（パース失敗） |
| orders/fills | 2026-06-02 の微小注文以降、**新規注文ゼロ** |
| intentions テーブル | **空** |
| notes | handover のみ8件。improvement/lesson/directive **0** |
| watchlist.json | **2026-06-10 以降未更新**、4銘柄すべて `protected=true` |
| 損切りコード修正 | commit `600ae25`（7/9 09:31）— **ライブ市場セッションでは未検証** |

## 4. 断絶マップ（レイヤー別）

### L0: 観測（Observe）— 部分的に壊れている

1. **カレンダー日 vs 取引セッション日（致命・未修正）**
   - `ContextBuilder.build()` が `trade_date = now.strftime("%Y-%m-%d")` を使用。
   - USセッションは JST 21:00〜翌06:00。**0:00以降**は `trade_date` が翌日になり、`session_window(翌日)` は **当日夜21:00〜の未来窓**になる。
   - 実測: `session_window("2026-07-09")` 内の NVDA price snap = **0件**。一方 7/9 00:00-06:00 には **20件**存在。
   - 結果: 深夜帯の LLM が「現在価格データなし」と HOLD。価格は Journal にあるのに見えない。
   - 影響: price_context / recent_decisions / strategy(latest_strategy) / account のセッション窓クエリ全般。

2. **ライブ `price_data` がテンプレに乗らない**
   - `OpportunityEngine._render_template` は `PRICE_DATA` を **Journal の price_context のみ**から埋める。
   - サイクル内で取得した生 snapshot（`price_data` 引数）は無視。
   - Journal 窓がズレると、ライブ価格があっても LLM に届かない。

3. **OpenD last=0 / PREキャッシュ**（既知）
   - 起動直後・PREで誤アラートや SL スキップ（`snap.last <= 0`）が起きうる。
   - ただし 7/8-7/9 の price snap 自体は 0 件ではなく、主因は L0-1。

### L1: 決定（Decide）— ソフト決定に依存しすぎ

| 経路 | 設計意図 | 実態 |
|------|----------|------|
| 確定的損切り `_check_stop_loss_breach` | LLM 非依存で SELL | 7/8 実装→Bug A/C で失敗。7/9 `600ae25` で修正済みだが**本番未検証** |
| LLM intraday | 定期60分 + アラート | パース失敗で HOLD 化（Bug B）。深夜は価格欠落で HOLD |
| strategy sell_candidates | 戦略が売り候補を記録 | **intraday の戦略セクションに sell_candidates を出していない**（buy のみ） |
| strategy buy_intentions | Journal → TM 再評価 | `intentions` テーブル未使用。buy_candidates JSON のみ。**評価キューなし** |
| 利益確定 target | thesis.target 到達で売り | **自動トリガーなし**（LLM 任せ） |

`focus_symbols` も positions + buy_candidates + alerts のみ。**sell_candidates を focus に入れていない**。

### L2: 実行（Act）— ゲートが多段で「言ったが届かない」

7/8 セッションで確認された失敗チェーン:

```
STOP-LOSS BREACH 検知
  → synthetic SELL price=0.0
  → _validate_llm_decision: price<=0 → forcing HOLD   (Bug A)
  → Journal trigger=stop_loss_breach が enum 外       (Bug C)
  → LLM 側 SELL JSON は行折返しで json.loads 失敗
  → text fallback: conf=0, qty=0, price=0 → HOLD     (Bug B)
  → （仮に通っても）RiskGuardian が SELL に max_order_amount 適用 (Bug D)
```

`600ae25` で A/A2/B/C/D はコード上修正。**次の市場セッションが初の実地テスト**。

追加の構造問題:
- SIMULATE は STOP 注文非対応 → `PositionManager.ensure_stops` は保険にならない。
- 1 LLM 評価 = 1 銘柄制約 → 複数候補が逐次遅れ。
- BUY も「戦略 B の pending を順に処理する実行器」が無く、LLM が自発的に BUY しない限り注文ゼロ。

### L3: 記録（Record）— 書きはするが「実行結果」が空

- decisions は大量にあるが **outcome がほぼ not_applicable / null**。
- BUY/SELL の多くは過去バックフィル or 未執行記録で、学習信号にならない。
- 7/8 の真の SELL 意図は HOLD+conf=0 として汚染記録。
- wrapup handover は「orders/fills なし、実行メカニズム確認必要」と正しく検知しているが、**次の Act を強制しない**。

### L4: 学習（Learn）— 入力が空なので回らない

- `notes`: handover のみ。`improvement` / `lesson` / `human_directive` = 0。
- `feedback_integrator` / `weekly_review` は実装済みだが、**約定 outcome が無いと有意な提案が出せない**。
- FEEDBACK_CONTEXT は notes が無いと sentinel「フィードバック情報なし」。

### L5: 状態更新（Update）— ウォッチリストが死んでいる

ユーザー指摘「セクターローテーションの兆候があるのにウォッチリスト更新なし」:

| 原因 | 詳細 |
|------|------|
| 全銘柄 protected | CBRS/GTLB/FIG/NVDA すべて `protected=true`。戦略の自動削除不可 |
| 追加スロット | max=10 だが、**追加は LLM が watchlist_manager を呼ぶこと依存**（検証・強制なし） |
| 最終更新 | 2026-06-10。約1ヶ月静止 |
| 戦略ジョブ | プロンプトに「追加・削除せよ」と書いてあるが、**成功検証や差分必須のハードステップが無い** |
| update_strategy_state | `--watchlist-changes` を受けても、実際の watchlist.json 更新とは別系統になり得る |

→ **分析（テキスト）と watchlist.json（実行状態）が結合していない。**

## 5. パイプライン全体図（現状）

```
trd:strategy (LLM cron 22:00)
  ├─ 分析レポート → Slack（テキスト）
  ├─ watchlist_manager 呼び出し? → 実運用でほぼ未実行 / protected で無効
  └─ update_strategy_state.py
        ├─ strategies 行 (A/B, buy/sell_candidates)  ✓ 書けている日あり
        └─ intentions テーブル                      ✗ 未使用

TradingManager (21:30-06:00, 15分 cycle)
  ├─ MarketWatcher → alerts
  ├─ 4.7 stop_loss_breach → (修正済みコード、本番未検証)
  ├─ OpportunityEngine
  │    ├─ ContextBuilder (trade_date=カレンダー日) → 0時以降ズレ ✗
  │    ├─ PRICE_DATA = Journalのみ、live price 未使用 ✗
  │    ├─ STRATEGY に sell_candidates 非表示 ✗
  │    ├─ hermes chat spawn → JSON 行折返し問題 (修正済み、未検証)
  │    └─ 1銘柄/回
  ├─ RiskGuardian → Executor → OpenD
  └─ Journal record

trd:wrapup
  └─ handover ノート（観察）— 実行強制なし

trd:weekly-review
  └─ feedback_integrator — outcome 空で学習ループ空転
```

## 6. 「フィードバックループを閉じる」ための優先度付きギャップ

### P0 — 実行の信頼（次セッション前に必須級）

1. **trade_date / session_window の統一**  
   - カレンダー日ではなく「いま属する US セッション日」を返すヘルパー。  
   - 0:00-06:00 JST は前日を trade_date にする。  
   - ContextBuilder / journal_maintenance / wrapup を同一ルールに。

2. **ライブ価格を PRICE_DATA に必ず注入**  
   - Journal 叙事に加え、当サイクル snapshot を最上段に出す。  
   - Journal 窓が空でも LLM/ルールが動く。

3. **損切りパスの本番スモーク**  
   - `600ae25` 後、SIMULATE で NVDA 相当の breach を再現し、orders 1件 + thesis close まで確認。  
   - 失敗時は `_stop_loss_sold` に入れず再試行（A2 済み）+ Slack CRITICAL。

4. **sell_candidates の確定的実行 or 強制評価**  
   - 戦略が書いた sell は LLM を待たず、価格確認後に SELL キューへ。  
   - 最低限: intraday 戦略セクションに sell_candidates を表示 + should_evaluate 強制。

### P1 — 意図→評価→結果の配線

5. **buy_intentions のライフサイクル**  
   - pending → evaluated/approved/cancelled を Journal `intentions` に書く。  
   - TM は pending がある間、評価間隔短縮 or 起動時強制評価。  
   - 評価後に status 更新（永遠 pending を禁止）。

6. **意思決定の構造化出力契約**  
   - CLI 行折返しに依存しないパース（JSON をファイル経由で返す、または structured output）。  
   - parse 失敗を HOLD として黙殺せず `parse_failed` + 再試行/アラート。

7. **1評価1銘柄の緩和**  
   - キュー処理、または確定的アクション（SL/target）を LLM 外に完全分離。

### P2 — Update ループ（ウォッチリスト・学習）

8. **ウォッチリスト更新を no_agent 化 or 検証付き**  
   - 戦略ジョブの最後に「候補リスト JSON → watchlist_manager」を必須 CLI に。  
   - protected はユーザー専用。strategy 追加分は protected=false で回転可能に。  
   - 週次: 更新ゼロなら Slack 警告。

9. **outcome バックフィルと学習入力**  
   - 約定後に outcome を埋める。  
   - weekly_review が「注文ゼロ日が続く」自体を anomaly として improvement を出す。

10. **OpenD ポジション ↔ thesis 同期**  
    - 起動時 reconcile（案 C）。手動ポジションの stop 欠落を防ぐ。

## 7. 設計原則の提案（ループを閉じるためのルール）

1. **安全に関わる行為（損切り・上限超過）は LLM を通さない** — 既に方向性は正しい。残りはデータ配線。
2. **LLM の出力は「意図」** — 必ず `intentions` / `sell_candidates` 等の機械可読状態に落としてから実行器が処理。
3. **書く側を直したら読む側を同じ PR で直す** — state JSON 廃止時に strategy 読み側が残った類の再発防止。
4. **確定操作は no_agent** — watchlist 更新・注文・pause/resume は LLM の自発ツール呼び出しに任せない。
5. **セッション日付は1関数** — `current_trade_date()` 以外で日付を決めてはならない。

## 8. 推奨ロードマップ（実装は承認後）

| フェーズ | 内容 | 完了条件 |
|----------|------|----------|
| F1 | trade_date 修正 + live price 注入 | 0:00以降の context に NVDA 価格が出る単体テスト |
| F2 | 損切り E2E スモーク（SIMULATE） | breach → order → fill/close thesis |
| F3 | sell_candidates 確定実行 or 強制評価 | 戦略 --sells が当日中に注文 or 明示キャンセル記録 |
| F4 | buy intention ステートマシン | pending が 24h 超で残らない |
| F5 | watchlist 更新のハード化 | strategy 実行後に json mtime/差分が必ず動くか警告 |
| F6 | outcome + weekly 学習の再接続 | improvement note が週次で1件以上 |

## 9. 今すぐできる運用判断（コード変更なし）

- NVDA は stop 割れ継続。**手動で SIMULATE 売却するか、次セッションで F2 まで直してから自動に任せるか**を決める。
- watchlist の protected を「本当に永久監視か」再分類（戦略回転用スロットを空ける）。
- 次の trd:strategy で `--sells` が書かれても、**現状のままでは注文保証にならない**ことを前提にする。

## 10. 参照

- コード: `trading_manager.py`, `desk/context_builder.py`, `desk/llm_client.py`, `agents/opportunity_engine.py`, `update_strategy_state.py`, `watchlist_manager.py`
- コミット: `44ddf34`（5層）, `600ae25`（A/A2/B/C/D）
- スキル参照: `trading-codebase` stop-loss-still-broken / decision-execution-pipeline / strategy-pipeline-gap
- Journal: `.state/journal.sqlite3`
- ログ: `~/.hermes/logs/trading_manager_stdout.log`（7/8 21:30 BREACH + price=0 HOLD）
