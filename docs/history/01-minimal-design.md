> **凍結文書（2026-07-24 凍結）**
> この最小設計図は凍結された設計履歴です。現行仕様の正本は `docs/DATA_CONTRACT.md`・`docs/RUNBOOK.md`・実装コードを参照。以後更新しない。

# 自律投資AI 最小設計図 v0.1

作成: 2026-07-09  
前提要件: `2026-07-09-autonomous-trading-requirements-draft.md` v0.3  
状態: 初版（実装着手前の骨格）

---

## 0. この文書の範囲

**やる:** フェーズ1（SIMULATEでループが3回欠落なく回る）を満たす最小アーキテクチャ  
**やらない:** 本格バックテスト、REAL、HFT、現行コードのリファクタ手順の詳細

現行 hermes-moomoo-trading の部品は **後段で再利用判断** する。まず正解形を書く。

長期ゴール（ユーザー以上の成績／人間がしにくい手法の許容）は  
**探索空間を狭めないこと** として設計に織り込むが、フェーズ1の合格条件は「ループ完全性」のみ。

---

## 1. 要件段階で残っていた論点 → 設計仮決定

| 未決 | 仮決定（後で変えてよい） |
|------|--------------------------|
| 広範ETF除外 | VTI, VT, SPY, QQQ, IWB, ITOT 等の **市場全体ベータETFは売買対象外**。SPY/QQQは **参照・ベンチ専用** |
| セクターETF | 非レバの主力セクターETF（XLK, XLF, XLE…）を許可。テーマ型・レバ付きは初期拒否 |
| -10%強制 | ポジション損益 ≤ -10% で **即時強制クローズ意図を生成**。AI裁量不可。執行失敗時は毎サイクル再試行＋異常通知 |
| 資金分割 | 活性仮説で **均等分割**（2なら50/50、3なら1/3）。枠が足りなければ新規BUY抑制 |
| 休場 | 米休場は Research/Improve のみ可、Decide/Act はスキップ（空の決定ではなく `session_closed` 記録） |
| サマリ項目 | 下節「通知」参照 |
| 人間超えの測り方 | フェーズ2以降。フェーズ1では測らない |

これらは実装前にユーザーが覆してよい。覆さない限りこの値で設計を進める。

---

## 2. 一句で言うアーキテクチャ

> **AIは仮説と意図を生む。確定的コアが約定と安全を握る。台帳がすべてを繋ぎ、改善はバージョン付きで戻せる。**

---

## 3. 全体図

```
                    ┌─────────────────────────────┐
                    │  Human / WP9 Operations     │
                    │  stop (cron + SIGTERM)       │
                    │  force-close all|symbol      │
                    │  override params/rules       │
                    │  approve dangerous changes   │
                    │  rollback / backup / restore │
                    └─────────────┬───────────────┘
                                  │
┌──────────────┐   features    ┌──▼──────────┐   intents    ┌─────────────┐
│ Research     │──────────────▶│ Policy      │────────────▶│ Intent Queue│
│ Agent        │               │ Engine      │              │ (durable)   │
│ (Hermes)     │◀──universe───│ (multi 2–3) │◀─outcomes───│             │
└──────┬───────┘               └──┬──────────┘              └──────┬──────┘
       │                          │                                │
       │ structured               │ active policies                │ dequeue
       │ observations             │ versions                       ▼
       │                   ┌──────▼──────┐               ┌─────────────────┐
       │                   │  Safety     │               │  Executor       │
       └──────────────────▶│  Hard Rules │──────────────▶│  (deterministic)│
                           │  (-10%,     │  allow/deny  │  OpenD SIM      │
                           │   max pos,  │               └────────┬────────┘
                           │   no short) │                        │ fills
                           └─────────────┘                        ▼
                                                         ┌─────────────────┐
                                                         │  Ledger         │
                                                         │  trades/pnls    │
                                                         │  intents/outs   │
                                                         └────────┬────────┘
                                                                  │
                           ┌─────────────┐   apply/rollback     │
                           │ Improve     │◀─────────────────────┘
                           │ Agent       │
                           │ (Hermes)    │──▶ Policy/Universe/Params
                           └──────┬──────┘     (versioned)
                                  │
                           daily/weekly summary
                           anomaly alerts
```

### レイヤの責任分離

| レイヤ | 誰 | 決定論？ | 責務 |
|--------|-----|----------|------|
| Research | Hermes | いいえ | 市況・銘柄の **構造化観測** を書く |
| Policy Engine | ルール＋Hermes | 混合 | 活性仮説に基づき **意図** を出す |
| Intent Queue | システム | はい | 意図の永続化・重複排除・未消化検知 |
| Safety | システム | **完全にYes** | hard floor、上限、禁止商品 |
| Executor | システム | **完全にYes** | 注文・約定確認・結果記録 |
| Ledger | システム | はい | 唯一の真実 |
| Improve | Hermes＋ゲート | 混合 | 成績→変更案。危険は人間承認 |
| Human | ユーザー | — | 停止・全閉・上書き・危険承認 |

**原則:** LLMは「意図を生む／改善案を生む」。  
**注文・-10%・禁止ルール違反の阻止は LLM を通さない。**

---

## 4. コア概念（最小データ）

### 4.1 Observation（研究出力）

```
observation_id, ts, trade_date,
market: { indices, vix, rates, events, sector_breadth },
symbols: [{ symbol, bars_summary, news_bullets, scores... }],
source_run_id
```

散文レポートはあってもよいが、**後段が読む主入力は構造化 Observation**。

### 4.2 Policy（仮説＝採用セット）

```
policy_id, version, status: proposed|active|paused|rejected,
hypothesis_text,
rules_ref or prompt_ref,
params: { ... },
capital_share: 0.0–1.0,   # 活性仮説で正規化
created_at, parent_version
```

- 同時 active ≤ 3  
- 全体ポジション ≤ 3（仮説横断）  
- 初期は AI が複数 proposed → SIM で active を選ぶ（または初期ブートストラップで 1–2 を active）

### 4.3 Intent（機械可読な意思）— 最重要

```
intent_id, ts, trade_date, policy_id, policy_version,
symbol, side: BUY|SELL,
qty or notional,
limit_price? , tif?,
reason_code, reason_text,
priority: normal|forced,     # forced = -10% 等
status: pending|submitted|filled|partial|rejected|expired|cancelled,
broker_order_id?,
result_note?
```

**HOLD/見送りも記録する**（intent なし日を「動いてない」と誤認しないため）:

```
decision_id: HOLD|SKIP, policy_id, reason_code, context_ref
```

### 4.4 Trade / Outcome

```
trade_id, intent_id_open, intent_id_close?,
symbol, qty, entry_px, exit_px?,
pnl_abs, pnl_pct, holding_seconds,
exit_reason: ai|forced_dd|manual|target|other,
policy_id, policy_version
```

### 4.5 Improvement

```
improvement_id, based_on_trade_date_range,
analysis,
changes: [{ target, before, after }],
class: safe|dangerous,
apply_status: applied|rejected|awaiting_human|no_change,
rollback_ref?
```

`no_change` 連続 5 回 → 異常通知。

---

## 5. メインループ（1営業セッション）

システムは通常運用（WP5〜WP8）と運用・保守（WP9）の 2 系統に分かれる。
通常運用は常駐 Runtime と Hermes 定期ジョブの 2 層で構成する。

### 5.1 常駐 Runtime cycle（LLM なし・決定論的）

cron が Runtime を開始・停止し、Runtime は SIGTERM 受信時に実行中 cycle を
終えて終了する。cycle 順序:

```
1. quote（universe + open positions の価格取得）
2. reconcile（ブローカーポジション ⇔ Ledger 突合、差異は記録して BUY gate）
3. Safety scan（毎 Cycle・LLMなし）:
     - 含み損 ≤ -10% → forced SELL intent を Queue へ
4. intent drain（priority 順: forced > sell > buy、発注直前に BUY clamp 再検証）
5. order poll（submitted order の継続 poll）
6. heartbeat + metrics
```

Runtime は LLM を呼ばず、Ledger 更新は Repository API のみに限定する。
価格記録は専用 `market_snapshots` に保存し、Research observation と分離する。

### 5.2 Hermes 定期ジョブ（AI）

```
セッション前 / セッション中（間隔は cron schedule）
  Research: 構造化 Observation を Ledger へ書く
  Policy:   活性ポリシーごとに Intent/HOLD を Ledger へ書く
  Measure:  日次成績集計（trades, performance_snapshots）
  Improve:  safe は新 version 自動適用 / dangerous は awaiting_human
```

Hermes ジョブは OpenD を直接叩かず、Ledger 契約経由のみ。

### 5.3 ループ1回の完了条件

1. Research: その期間の Observation が Ledger にある  
2. Decide: Intent または HOLD 記録がある  
3. Act: 各 Intent が終端 status（filled/rejected/expired/cancelled）を持つ  
4. Measure: トレード or 見送りに outcome/振り返りが付く  
5. Improve: Improvement レコード（変更 or 明示 no_change）がある  

**これが 3 回** でフェーズ1合格。

---

## 6. コンポーネント詳細（最小）

### C1 Research Agent（Hermes）

**入力:** 日付、active universe、前回 handover  
**出力:** Observation（構造化）  
**禁止:** 直接注文しない。watchlist を「文章でそう思う」だけで終わらせない。

Universe 変更が必要なら:

- `UniverseChangeRequest` を出す → Improve/Confirm 経由で適用  
  または Research 末尾で **専用 CLI（確定的）** が JSON を受けて書き込む  

フェーズ1最小: Research が `universe_delta.json` を必ず出力し、適用器が書く。

### C2 Policy Engine

- active policy 2–3 を並列評価  
- 各 policy の capital_share と **残り枠（ポジション数・現金）** を見る  
- 出力は Intent のみ（Slack 作文は副産物）  
- スタイル固定なし → policy の中身がスタイルになる  

**マルチ仮説と max3 の解法:**

- 仮設Aが2枠、Bが1枠、など動的でもよいが、初期は単純に  
  **グローバル空き枠を priority で割り当て**（forced SELL > SELL > BUY）

### C3 Intent Queue（新規の心臓）

現行システムの最大欠損をここで潰す。

必須性質:

- 永続（プロセス再起動で消えない）  
- 同一 (policy, symbol, side, reason_window) の重複抑制  
- pending 放置の SLA（例: 15分超えで anomaly）  
- forced intent はキュー先頭  

### C4 Safety（ハード）

常時 enforced:

| ルール | 動作 |
|--------|------|
| SIMULATE only | REAL 経路はコード上閉じる |
| no short / no lev | 対象外 symbol side を reject |
| max positions = 3 | 新規 BUY を reject |
| 1-trade risk cap 5% | 想定 stop 距離 or notional から size 制限（stop無し時は max loss@-10% で逆算 size） |
| position pnl ≤ -10% | forced close intent |

stop 必須ではないが、**サイズ計算の参照損失は -10% ハードフロア** を使う（攻撃的キャップ5%と整合させる設計）。

### C5 Executor

- Intent → 注文 → ポーリング → fill/reject  
- 部分約定も Ledger に正直に書く  
- リトライ方針: 一時失敗は N 回、恒久失敗は rejected + anomaly  
- **「意図あり・結果なし」はバグ扱い**

### C6 Ledger

単一の問い合わせ面:

- いまのポジションと thesis  
- 未消化 intent  
- policy 別成績  
- ループ完走カウンタ（フェーズ1判定用）

実装は SQLite で十分（現行 Journal 思想を流用可）。

### C7 Improve Agent

頻度: 週次本格 ＋ 日次は簡潔で可  

safe auto-apply 例:

- policy params の微小調整  
- universe の数銘柄入替  
- prompt 文言の軽微修正（差分上限つきでも可）  

dangerous（自動禁止・人間承認）:

- リスク上限緩和  
- short/lev/REAL 解禁  
- 資金規模拡大  

すべて `parent_version` 付き。rollback 1 コマンド相当。

### C8 Notify

| 種別 | 内容 |
|------|------|
| 日次 | 損益、ポジション、消化 rate（intent終端）、エラー、policy別サマリ |
| 週次 | 仮説ランキング、採用/棄却、改善一覧、ループ完走数 |
| 異常即時 | 執行失敗、-10%強制発火、pending滞留、連続no_change=5、突合不一致、プロセス死亡 |

判断ごとの通知はしない。

### C9 Human / WP9 Operations API

`pause` / `resume` は廃止。通常停止は cron 停止と graceful SIGTERM。

- stop（cron 停止 + graceful SIGTERM）
- force-close --all | --symbol（全銘柄または指定銘柄の SELL forced intents）
- set-param / set-policy-status（監査付き）
- approve-dangerous-change
- rollback / backup / restore
- diagnostics（job failure, Runtime anomaly, loop, intent, position, performance）

全更新操作に idempotency key、JSON output、exit code、audit row を定義する。
CLI または確定スクリプトでよい。チャット合意だけに依存しない。
詳細は WP9。

---

## 7. AI に任せること / 任せないこと

| 任せない（確定的） | 任せる（Hermes） |
|--------------------|------------------|
| 注文送信・約定確認 | 市況・銘柄の意味づけ |
| -10% 強制クローズ | 通常の买卖判断と理由 |
| 禁止商品・ショート拒否 | 複数仮説の提案文面 |
| 意図キューの消化 | 週次の敗因分析 |
| バージョン付き保存 | safe 範囲の改善案生成 |
| 突合・死活 | — |

これが「人間以上」を狙うときも崩さない骨格。  
探索を広げても、**牙（強制ロス・執行・禁止）は機械** のまま。

---

## 8. フェーズ1の最小出荷物（MVP）

実装単位。これ以外は後回し。

1. **Ledger + Intent Queue**（スキーマと CLI）  
2. **Executor パス**（BUY/SELL 1本が intent→fill まで）  
3. **Safety -10% 強制**（LLMなし）  
4. **Research → Observation 書く Hermes ジョブ 1本**  
5. **Policy → Intent 書く Hermes ジョブ 1本**（最初は policy 1本でも可。枠は2–3対応）  
6. **日次 Measure + Improve ジョブ**（no_change 可）  
7. **Human stop / force-close**（WP9 で拡張: rollback, backup/restore, diagnostics）
8. **ループ完走カウンタとフェーズ1判定表示**

**意図的に後回し:**

- 洗練された複数タイムフレーム分析  
- 美しいレポート  
- 高度な自己プロンプト進化  
- バックテストエンジン  

---

## 9. 現行システムとの対応（再利用の目安・今は移植しない）

| 最小設計 | 現行で近いもの | 判定 |
|----------|----------------|------|
| Executor / OpenD | opend-skills, Executor | 流用候補 |
| Ledger | journal.sqlite3 | 流用・拡張候補 |
| Intent Queue | なし（strategies/intentions は不完全） | **新設が本質** |
| Safety -10% | stop-loss 経路（壊れていた） | 作り直し前提で概念のみ |
| Research/Policy | trd:strategy + TM LLM | 責務再分割 |
| Improve | weekly_review + feedback_integrator | 流用候補 |
| Watchlist更新 | watchlist_manager（使われず死んでいた） | 適用を確定的に |

「改善の先」では Intent Queue と Safety hard path が無いと要件を満たせない、というのが設計上の結論。

---

## 10. リスクと緊張への答え

| 要件の緊張 | 設計での解 |
|------------|------------|
| AI主出口 × 放置禁止 | 通常出口はAI Intent、**床は -10% forced** |
| 2–3仮説 × max3 | グローバル枠＋均等 capital_share。空きがなければ BUY しない |
| 広い自己改善 × 危険 | 変更分類 + バージョン + 危険は人間承認 |
| スタイル未固定 | Policy がスタイルを担う。エンジンはジェネリック |
| 儲け不要フェーズ1 | 合格はループ3回の監査ログで判定 |
| 人間超え（長期） | Policy 探索をユーザー手癖に閉じない。模倣は候補の一つ |

---

## 11. 成功の測り方（フェーズ1）

運用ダッシュボード（テキストで可）に常時出す:

```
loops_completed: 0/3
last_loop: { research:ok, decide:ok, act:ok, measure:ok, improve:ok|no_change }
intents_pending: N
intents_stale: N
open_positions: N
forced_closes_today: N
consecutive_no_change: N
system: running|stopped|error
```

`loops_completed == 3` かつ致命 anomaly なし → フェーズ1完了レビュー。

---

## 12. 次の実装順番（承認後）

```
Step A  データ契約（Observation/Intent/Policy/Trade/Improvement）を固定
Step B  Intent Queue + Executor + Ledger の垂直スライス（1銘柄手動intentで約定）
Step C  Safety -10% を自動挿入
Step D  Research/Policy の Hermes ジョブを接続
Step E  Improve + 通知 + 人間制御
Step F  実際のセッションでループ1→3を監視
```

各 Step の完了条件は「動く証跡（Ledger行 + ログ）」であり、文書だけは不可。

---

## 13. あえて捨てるもの（最小のため）

- re-evaluator 的な多数の時刻分岐  
- 毎判断 Slack  
- LLM に注文ツールを直接持たせる設計  
- 「分析Markdownが成果物」という文化（成果物は Intent と Ledger）  
- 完璧なエッジの事前定義  

---

## 14. まとめ

最小設計の中心は次の4点だけ:

1. **Intent Queue** — 意思決定を約定可能サイズにする  
2. **Deterministic Executor + Safety** — 牙を機械が持つ  
3. **Ledger** — 学習と監査の唯一の入力  
4. **Versioned Improve** — 人間超え探索を安全に広げる口  

これが回って初めて、「ユーザー以上」は検証可能な問になる。
