> **凍結文書（2026-07-24 凍結）**
> この方式決定・詳細設計文書は凍結された設計履歴です。現行仕様の正本は `docs/DATA_CONTRACT.md`・`docs/RUNBOOK.md`・実装コードを参照。以後更新しない。

# 新取引システム — 方式決定・流用整理・新規詳細設計 v0.1

作成: 2026-07-09  
前提:
- 要件: `2026-07-09-autonomous-trading-requirements-draft.md` v0.3
- 最小設計: `2026-07-09-autonomous-trading-minimal-design.md` v0.1  
状態: 方式確定済み。実装未着手。  
方針: **別リポジトリ新規**。部品は現行から選んで移植。

---

# Part A — 方式決定（Architecture Decision Record）

## A0. 決定サマリ

| ID | 論点 | 決定 |
|----|------|------|
| D1 | 稼働形態 | **ハイブリッド** — 常駐コア（確定的）＋ Hermes 定時ジョブ（AI） |
| D2 | 常駐駆動 | **単一プロセス段階ループ**（価取→Safety→Queue消化→心拍） |
| D3 | AI⇔コア契約 | **SQLite Ledger が唯一の窓口** |
| D4 | Policy 呼出 | **定時ジョブのみ。常駐は LLM を呼ばない** |
| D5 | 複数仮説 | **1 Policy ジョブが全 active を順評価** |
| D6 | 注文タイプ | **BUY=指値 / SELL（特に forced）=成行優先** |
| D7 | Ledger | **SQLite 単一ファイル** |
| D8 | リポジトリ | **別リポジトリ新規**。現行は部品カタログとして参照・移植 |
| D9 | Intent 中心 | 判断の成果物は Markdown ではなく **Intent 行** |
| D10 | Safety 牙 | -10% forced close / max3 / no short / no lev / SIM only は **LLM 外** |

---

## A1. D1 ハイブリッド

```
[Hermes cron jobs]          [Runtime daemon]
 Research  ──writes──┐      ┌─ cycle loop ─┐
 Policy    ──writes──┼─ DB ─┤ price        │
 Improve   ──writes──┘      │ safety       │
 Human CLI ──writes─────────┤ drain queue  │
                            │ execute      │
                            │ heartbeat    │
                            └──────────────┘
```

**採用理由**
- -10% と pending 消化には常時スキャンが必要
- AI は高コスト・失敗モードが違う → 常駐に同居させない
- 現行「TM が LLM spawn まで抱える」一体型が断絶の温床だった

**棄却**
- 常駐一体型: 境界再汚染
- 常駐なし: forced exit の即応不足

---

## A2. D2 段階ループ（Runtime）

cron が Runtime を開始・停止し、Runtime は SIGTERM 受信時に実行中 cycle を
終えて終了する。1 サイクル（推奨 interval: 60–180s、設定可）:

```
1. quote（universe + open positions の価格取得）
2. reconcile（ブローカーポジション ⇔ Ledger 突合、差異は記録して BUY gate）
3. fetch quotes → market_snapshots へ記録（Research observation と分離）
4. Safety.scan → 必要なら forced SELL intents enqueue
5. IntentQueue.drain (priority: forced > sell > buy、BUY clamp 発注直前再検証)
6. order status poll (in-flight)
7. heartbeat + metrics
```

**AI 呼び出しなし。** Ledger 更新は Repository API のみ。
`pause` / `resume` は廃止。通常停止は cron 停止と graceful SIGTERM。
Policy が書いた intent は次 drain で消化される。

---

## A3. D3 Ledger = 唯一契約

- Research / Policy / Improve / Runtime / Human は **すべて SQLite に読む・書く**
- ファイルドロップを正規経路にしない（緊急人手は CLI → DB）
- 「メールの散文」「Slack の感想」は監査補助。執行入力ではない

**AI ジョブの必須出口**
- 成功: 規定テーブルへの INSERT/UPDATE が存在する
- 失敗: エラージョブランになって end。黙って「完了」テキスト禁止（検証は DB 側）

---

## A4. D4 Policy はジョブ、常駐は無脳

| 役割 | 頻度感（初期案） |
|------|------------------|
| Research | セッション前 1 + 必要なら中間 |
| Policy | セッション中 2–4 回（例: open 直後 / +60m / +180m / close 前） |
| Improve | 日次軽量 + 週次本格 |
| Runtime | 市場時間中 常駐 |

急変は Runtime が **alerts / flags を DB に書く**だけ。  
次の Policy がそれを読んで Intent 化。命に関わる損は Safety が即 forced。

---

## A5. D5 複数仮説は1ジョブ

```
PolicyJob:
  load active policies (≤3)
  load positions, cash, pending intents
  for policy in active (stable order):
      evaluate → draft intents
  global_cap_filter (max positions 3, capital shares)
  insert intents + hold records (transaction)
```

並列ジョブにしない理由: 枠競合・二重 BUY。

---

## A6. D6 注文タイプ

| side | 通常 | forced |
|------|------|--------|
| BUY | LIMIT（意図価格 or 直近±tolerance） | n/a |
| SELL | LIMIT 可。ただし **確実性優先なら MARKET 相当** | **MARKET / 最速** 必須 |

SIMULATE で MARKET 非対応なら「最新 last に喰わせる攻击的 LIMIT」をアダプタで実装。  
Policy は ideal price を書いてよい。Executor が forced を最速経路へ写像。

---

## A7. D7 SQLite

- 1 ファイル、WAL
- Runtime 1 writer を基本。AI ジョブは短トランザクション
- バックアップは日次コピー（詳細後）

Postgres はフェーズ1不要。

---

## A8. D8 別リポジトリ

**推奨パス案（後で変更可）**

```
~/src/hermes-trade-core/   or  ~/.hermes/scripts/trade-core/
```

現行 `~/.hermes/scripts/trading/` は:
- 並行稼働を慎重に（二重発注防止）
- 部品の参照元
- 段階的に cron を旧→新へ切替

---

## A9. 決定に内在する制約（意識すること）

1. Policy 間隔中は AI 新規 BUY しない → **その間の防衛は Safety のみ**
2. 1 Policy ジョブが全仮説 → ジョブ失敗は全仮説の判断が遅れる → リトライとアラート必須
3. DB 単一窓口 → スキーマと CLI が **製品の API**
4. 別リポジトリ → 移植漏れと二重運用期間のリスク

---

# Part B — 現行システム流用整理

凡例:
- **P**: ほぼそのまま移植（薄いラップ）
- **A**: 思想・コード断片を参考に改変移植
- **R**: 再設計（流用しない / アンチパターン教材）
- **X**: 新システムに不要

## B1. コンポーネント対応

| 新コンポーネント | 現行候補 | 判定 | メモ |
|------------------|----------|------|------|
| Broker/OpenD I/O | `opend-skills/`, `agents/executor.py`, `gateway/opend_gateway.py` | **P/A** | CLI ラッパと health を移植。API は新 Executor に合わせる |
| OpenD lifecycle | `opend-start.sh`, `opend-stop.sh`, `startup.sh` 断片 | **P** | no_agent 起動停止パターンは確立済み |
| Quotes / indices | `market_watcher.py` の取得部, `fetch_market_indices.py`, `tech_analysis.py` | **A** | ヒステリシス通知周期衝突などは入れない。取得ロジックのみ |
| Session/holiday | `us_market_holidays.json`, `daily_setup.py` 祝日, `market_status.py`, `session_window` under `state_io.py` | **P/A** | `session_window` / trade_date 概念は必須移植。カレンダー日バグを再発させない |
| Risk checks | `agents/risk_guardian.py` | **A** | max positions / 禁止 side 等。SELL を size で落とす穴は再導入禁止 |
| Notifications | `utils/slack_notifier.py`, `daily_setup` の thread 作法 | **P/A** | 日次サマリ＋異常のみにポリシー変更 |
| Config schema | `models/config.py`, `config.json` の一部キー | **A** | キー設計は新要件に合わせて再定義 |
| Logging | `utils/log_config.py` | **P** | |
| Feedback / improve 枠 | `utils/feedback_integrator.py`, `weekly_review.py` | **A** | ガードレール＋rollback の骨格は有用。Ledger 前提に作り直し |
| Health | `trading_health_check.py` | **A** | heartbeat ファイル or DB に |
| Watchlist 操作 | `watchlist_manager.py` | **A** | API は残し、**正規は universe テーブル**。JSON 単体真理にしない |
| Journal DB 基板 | `journal/db.py`, migrations の流儀 | **A** | SQLite+migration 手法は踏襲。**スキーマは新規定義** |
| Journal models | `journal/models.py` | **R/A** | Intent 中心の新モデルへ。旧 Decision を主にしない |
| ContextBuilder / Desk | `desk/*`, `opportunity_engine` | **R** | 常駐が LLM を呼ばない方針と衝突。Policy ジョブ用に **薄い context export** を新規 |
| TradingManager 本体 | `trading_manager.py` | **R** | 一体型モデルは捨てる。段階ループを新規実装 |
| OpportunityEngine spawn | `desk/llm_client.py` の spawn 部分 | **A** | ジョブ側が Hermes をどう呼ぶかの参考。パース耐性は別途 |
| update_strategy_state | 同上系統 | **R** | Intent/Observation 書き込み CLI に置換 |
| re-evaluator / realtime prompts | prompts 多数 | **R** | 新 Policy プロンプトを要件ベースで新調 |
| PositionManager STOP | `position_manager.py`, SIM で STOP 不可 | **X/A** | SIM の STOP 注文依存はやめる。-10% はアプリ層 forced |
| Legacy state JSON | `.state/YYYY-MM-DD.json` | **X** | |
| unlock real | `unlock_real_trading.py` | **P** | フェーズ1は常時閉じ、将来用に隔離移植 |

## B2. 移植優先度

**Wave 1（垂直スライスに必要）**
1. OpenD start/stop + quote/order CLI ラッパ  
2. session / holiday / trade_date  
3. slack 最小通知  
4. log + config 骨格  

**Wave 2**
5. risk 規則の確定的セット  
6. health  
7. improve の apply ガード改造  

**Wave 3（任意）**
8. tech_analysis / sector_scan を Research のツールとして  

## B3. 明示的に持ち込むバグを拒否するリスト

移植時これに触れたら再設計:

1. LLM 決定と validation を同一パスでグチャっとする  
2. trigger enum 未登録で Journal が握りつぶす  
3. price=0 market を invalid と同一視  
4. sell_candidates を書いても評価焦点に入らない  
5. calendar day で session を切る  
6. watchlist 更新を「LLM が気が向けば」  
7. `force=True` 通知洪水  

## B4. 並行稼働ルール（切替時）

- 旧 TM と新 Runtime の **同時発注禁止**
- 切替手順（後日 runbook）: 旧 pause → 新 paper → ループ3回 → 旧 archive  
- moomoo SIM 口座は共有されうるため、**ポジション所有権**を Ledger で宣言

---

# Part C — 新規詳細設計

## C1. リポジトリ構成（提案）

```
trade-core/
  README.md
  pyproject.toml / requirements.txt
  config/
    default.yaml
    symbols_blocklist.yaml      # broad ETFs etc.
  src/trade_core/
    __init__.py
    domain/                     # pure models, state machines
      intent.py
      policy.py
      observation.py
      trade.py
      rules.py
    ledger/                     # SQLite
      db.py
      migrations/
      repository.py
    runtime/                    # daemon
      loop.py
      safety.py
      queue_drain.py
      heartbeat.py
    broker/                     # OpenD adapter
      port.py                   # interface
      opend.py
    research/                   # CLI entry used by Hermes jobs
      write_observation.py
    policy/
      write_intents.py          # space for structured output helpers
      run_policy_job.md         # job prompt contract (docs)
    improve/
      apply.py
      rollback.py
    human/
      cli.py                    # stop, force-close, approve, diagnostics
    notify/
      slack.py
    schedule/                   # optional helpers
  jobs/                         # hermes-facing scripts (no_agent where possible)
    runtime_start.sh
    runtime_stop.sh
    research_prompt.md
    policy_prompt.md
    improve_prompt.md
    daily_measure.py
  tests/
  docs/
    ADR.md                      # copy of Part A
    DATA_CONTRACT.md
    RUNBOOK.md
```

現行 monorepo の「agents/ が LLM も執行も持つ」配置は取らない。

---

## C2. ドメイン: Intent 状態機械

```
                 ┌──────────┐
                 │ pending  │◀── Policy/Safety/Human insert
                 └────┬─────┘
                      │ drain picks
                      ▼
                 ┌──────────┐
         ┌───────│submitted │───────┐
         │       └────┬─────┘       │
         │ reject     │ fill/partial│ expire/cancel
         ▼            ▼             ▼
   ┌──────────┐ ┌──────────┐ ┌──────────┐
   │ rejected │ │ filled   │ │ cancelled│
   └──────────┘ │ /partial │ └──────────┘
                └──────────┘
```

**不変条件**
- 終端: filled | rejected | cancelled | expired  
- pending が `stale_after_sec` 超: anomaly  
- forced SELL は cancel しても **同内容を再 pending**（ポジが残る限り）  
- BUY pending は cron 停止・SIGTERM 時に cancel 可

**優先度**
```
P0 forced SELL
P1 manual force-close
P2 normal SELL
P3 BUY
```

**重複抑制キー（例）**
```
(symbol, side, reason_code, policy_id, trade_date)
```
forced は window 短めでも毎回再投入可。

---

## C3. Schema（初期 migration 01）

テーブル名は実装で微修正可。必須概念:

### policies
```
policy_id TEXT PK
version INT
status TEXT  -- proposed|active|paused|rejected
hypothesis TEXT
params_json TEXT
capital_share REAL
parent_version INT NULL
created_at TEXT
updated_at TEXT
```

### universe
```
symbol TEXT PK
kind TEXT        -- stock|sector_etf
status TEXT      -- active|blocked
reason TEXT
added_by TEXT
protected INT
updated_at TEXT
```

### observations
```
id INTEGER PK
ts TEXT
trade_date TEXT
payload_json TEXT   -- market + per-symbol structured
source_run_id TEXT
```

### market_flags
```
id INTEGER PK
ts TEXT
kind TEXT           -- price_spike, session_closed, gateway_down...
symbol TEXT NULL
severity TEXT
payload_json TEXT
```

### intents
```
intent_id TEXT PK
ts TEXT
trade_date TEXT
policy_id TEXT NULL
policy_version INT NULL
symbol TEXT
side TEXT           -- BUY|SELL
qty REAL
limit_price REAL NULL
order_style TEXT    -- LIMIT|MARKET|MARKETISH
reason_code TEXT
reason_text TEXT
priority INT
status TEXT
broker_order_id TEXT NULL
result_note TEXT NULL
updated_at TEXT
```

### hold_decisions
```
id INTEGER PK
ts TEXT
trade_date TEXT
policy_id TEXT NULL
reason_code TEXT
context_json TEXT
```

### orders / fills
```
orders: id, intent_id, broker_order_id, symbol, side, qty, px, status, ts
fills: id, order_id, qty, px, ts
```

### positions（Ledger view or table）
```
symbol PK
qty, avg_cost, opened_at, policy_id NULL, policy_version INT NULL, status open|closed
```
ブローカーとズレたら reconcile anomaly。
Position は建玉を作った Policy/version に帰属させ、別 Policy による同一銘柄への
買い増しを禁止する。

### market_snapshots（WP5）
```
id INTEGER PK
ts TEXT
trade_date TEXT
symbol TEXT
last REAL
payload_json TEXT   -- その他 quote 情報
```
Runtime が記録する価格スナップショット。Research observation と分離。

### trades（WP7）
```
id INTEGER PK
intent_id_open TEXT, intent_id_close TEXT NULL
symbol TEXT, qty INT
entry_px REAL, exit_px REAL
pnl_abs REAL, pnl_pct REAL
holding_seconds INT
exit_reason TEXT        -- ai|forced_dd|manual|target|other
policy_id TEXT NULL, policy_version INT NULL
ts TEXT
```
SELL ごとの実現損益・保有時間・exit reason・Policy/version。

### job_runs（WP6）
```
id INTEGER PK
job_name TEXT           -- research|policy|measure|improve
run_id TEXT
started_at TEXT
finished_at TEXT NULL
status TEXT             -- running|success|failed
error_json TEXT NULL
```
Hermes job の開始・成功・失敗・構造化エラー記録。

### performance_snapshots（WP7）
```
id INTEGER PK
trade_date TEXT
policy_id TEXT NULL
policy_version INT NULL
realized_pnl REAL
trade_count INT
win_rate REAL
```
Policy/version ごとの日次成績集計。

### improvements
```
id, ts, analysis, changes_json, class safe|dangerous,
apply_status, rollback_ref, no_change INT
```

### loop_runs（フェーズ1計測）
```
id, trade_date, research_ok, decide_ok, act_ok, measure_ok, improve_ok,
completed INT, notes
```

### runtime_state
```
key PK, value_json   -- consecutive_no_change, last_heartbeat, reconcile_drift_symbols...
```

Indexes: intents(status, priority, ts), intents(symbol, status), observations(trade_date)

---

## C4. trade_date 規則（バグ再発防止・必須）

```
if 21:00 <= now_jst < 24:00: trade_date = calendar_today
if 00:00 <= now_jst < 06:00: trade_date = calendar_yesterday
else: outside core; research/improve only or idle
```

すべての日次クエリはこの `trade_date` と `session_window(trade_date)` のみ。

---

## C5. Runtime 詳細

### C5.1 プロセス
- 単一 daemon: `trade-runtime`
- cron が開始・停止し、SIGTERM 受信時に実行中 cycle を終えて終了（graceful shutdown）
- lockfile で二重起動禁止
- interval: config `runtime.cycle_sec` デフォルト 120
- `pause` / `resume` は提供しない

### C5.2 Safety.scan アルゴリズム
```
positions = ledger.open_positions()
quotes = broker.quotes(symbols)
for p in positions:
    px = quotes[p.symbol].last
    if px <= 0: flag snapshot_bad; continue
    pnl_pct = (px - p.avg_cost) / p.avg_cost * 100
    if pnl_pct <= -10.0:
        enqueue Intent(
          side=SELL, qty=p.qty, order_style=MARKETISH,
          priority=P0, reason_code="forced_drawdown",
          policy_id=None)
notify once per symbol per breach episode (dedup)
```

### C5.3 drain アルゴリズム
```
intents = repo.list_pending order by priority, ts
for intent in intents:
    # BUY clamp: 発注直前に max_qty_for_buy へ再クランプ
    if intent.side == BUY:
        intent.qty = min(intent.qty, max_qty_for_buy(...))
        if intent.qty <= 0: intent → rejected; continue
    # reconcile gate: 未解決銘柄の新規 BUY を禁止
    if intent.side == BUY and symbol_has_reconcile_drift(intent.symbol):
        intent → rejected; note=reconcile_drift; continue
    decision = safety.precheck(intent, portfolio_snapshot)
    if deny:
        intent → rejected; note=reason; continue
    try:
        order = broker.place(intent)
        intent → submitted
        poll/register for fill
    except Transient:
        leave pending (retry bound)
    except Fatal:
        rejected
```

### C5.4 BUY sizing（stop 非必須時）
参照損失距離を hard floor 10% とみなす:
```
risk_cap_frac = min(policy_param, global_cap_5%)
max_loss_cash = portfolio_value * risk_cap_frac
# 最悪 -10% でその損失に収まる qty
qty <= max_loss_cash / (entry * 0.10)
also clamp by capital_share and cash
```

### C5.5 休場
```
if holiday or market closed:
  write market_flags session_closed
  skip place new BUY
  still allow forced close if broker accepts; else record blocked
```

---

## C6. Hermes ジョブ契約

### C6.1 Research Job
**入力（CLI が DB から吐く context）**
```
trade-core context research --trade-date AUTO
```
**出力（必須）**
```
trade-core observation write --file obs.json
# or stdin JSON with schema version
```
obs.json schema_version=1 必須キー: market, symbols[], source_run_id  
成功判定: observations に 1 行以上。

### C6.2 Policy Job
**入力**
```
trade-core context policy --trade-date AUTO
# includes active policies, positions, recent obs, flags, room for slots
```
**出力**
```
trade-core intents write --file intents.json
# intents: [] and/or holds: []
```
検証器:
- symbol in universe/active or open position  
- side rules  
- qty > 0 for buy/sell  
- 1 ジョブ内で global max3 を満たすようサーバ側でも再フィルタ  

**Hermes は直接 OpenD を叩かない。**

### C6.3 Improve Job
**入力:** ledger stats  
**出力:**
```
trade-core improve propose --file chg.json
trade-core improve apply --id ...   # safe only
# dangerous → status awaiting_human
```
no_change 明示で consecutive カウンタ処理。

### C6.4 ジョブは可能なら「薄い CLI + プロンプト」

確定的検証は Python CLI。  
Hermes は JSON を生成して CLI に渡す。  
（現行 strategy が「書いたつもり」になる問題の再発防止）

---

## C7. Human / WP9 Operations CLI

`pause` / `resume` は廃止。通常停止は cron 停止と graceful SIGTERM。

```
trade-core stop                        # graceful SIGTERM
trade-core force-close --all | --symbol US.NVDA
trade-core policy set-status --id ... --status paused
trade-core param set --key risk.one_trade_cap --value 0.05
trade-core improve approve --id ...
trade-core improve rollback --id ...
trade-core backup / restore
trade-core diagnostics [job|runtime|loop|intent|position|performance]
trade-core status   # loops 0/3, pending, positions
```

全更新操作に idempotency key、JSON output、exit code、audit row を定義する。
詳細は WP9。

---

## C8. 通知マトリクス

| イベント | チャネル |
|----------|----------|
| 日次サマリ | スケジュール 1 通 |
| 週次サマリ | 1 通 |
| forced_drawdown 発火 | 即時 |
| intent stale | 即時 |
| broker/gateway down | 即時 |
| loop step missing end-of-day | 日次で赤字 |
| consecutive_no_change=5 | 即時 |
| dangerous awaiting | 即時 |
| 通常 Intent 受理 | 日次に集約（毎件は送らない） |

---

## C9. 設定（default.yaml 概念）

```yaml
env: SIMULATE
runtime:
  cycle_sec: 120
  stale_intent_sec: 900
risk:
  max_positions: 3
  one_trade_cap: 0.05      # 仮
  forced_dd_pct: -10.0
  allow_short: false
  allow_leverage: false
policy:
  max_active: 3
  capital_split: equal
universe:
  block_broad_etfs: [VTI, VT, SPY, QQQ, ...]
jobs:
  research: ...
  policy_times_jst: ["22:35", "23:30", "01:30", "03:30"]  # example
notify:
  daily_summary: true
```

危険変更 = これらの上限緩和 / 禁止解除 / REAL / 資金拡大。

---

## C10. フェーズ1 垂直スライス（実装順・詳細）

詳細は `03-implementation-playbook.md` の WP5〜WP9 を参照。

### Slice 0 — 箱（WP0-WP4 完了済み）
- repo, package, config, logging, sqlite migration 01
- `trade-core status`

### Slice 1 — Runtime 実行基盤（WP5）
- 常駐 Runtime cycle、graceful SIGTERM、market_snapshots
- reconcile 検出、Safety scan、priority drain、order poll、heartbeat
- BUY clamp（保存時 + 発注直前）、Policy 帰属、SIM only
**完了条件:** synthetic Intent が `Intent → Order → Fill → Position` を完走

### Slice 2 — Hermes Research/Policy 契約（WP6）
- versioned JSON schema、context/write CLI、job_runs
- Policy output 検証・BUY clamp・Policy 帰属・dedup
**完了条件:** synthetic Research/Policy payload が契約経由で Ledger へ到達

### Slice 3 — Measure/Improve/戦略更新（WP7）
- trades、performance_snapshots、loop_runs.completed 自動再計算
- safe improvement 新 version 自動適用 / dangerous は awaiting_human
**完了条件:** Fake 上で 1 feedback loop が完了

### Slice 4 — OpenD SIM 3-loop 実証（WP8）
- OpenD SIM mapping、cron schedule 接続、3 loop 完了
**完了条件:** `loop_runs.completed >= 3`、監査可能

### Slice 5 — 運用・保守 API（WP9）
- force-close、approve、rollback、backup/restore、diagnostics
**完了条件:** Hermes が診断・承認済み操作を実行できる

各 Slice は **テスト（単体+契約）がゲート**。文書完了はカウントしない。

---

## C11. テスト戦略

| 層 | 内容 |
|----|------|
| domain | Intent 状態遷移、sizing、trade_date |
| ledger | migration, concurrent short tx |
| safety | -10% enqueue, reconcile gate, BUY clamp |
| drain | priority, reject reasons |
| broker | fake adapter + optional live mark |
| contract | JSON schema for obs/intents |
| e2e dry | file-backed fake broker で loop 1 回転 |

現行 900 テスト資産そのものは持ち込まない。**هار必要な回帰ケース**（SELL size, forced, session_window）を新テストとして再掲。

---

## C12. セキュリティ / コンプラ

- デフォルト SIMULATE。REAL は compile-time or double-lock
- 認証情報は env。repo に入れない
- dangerous apply は audit row 必須
- Human force-close も intent 経由で追跡

---

## C13. まだ設計で開けている（実装直前でよい）

1. リポジトリの物理パスと Git remote  
2. Policy ジョブの exact cron 時刻  
3. MARKETISH の OpenD 実装ディテール（属する adapter 層）  
4. 旧ポジション NVDA 等の **初期 reconcile / クリーン**  
5. Research が使う具体データ源のセット  

方式は閉じている。上記は工程パラメータ。

---

## C14. 成果物チェックリスト（この文書の完了定義）

- [x] 方式決定 D1–D10  
- [x] 現行流用 P/A/R/X  
- [x] 新 repo 骨格  
- [x] Intent SM + schema  
- [x] Runtime / Safety / drain  
- [x] Job 契約  
- [x] Human / notify / config  
- [x] Slice 実装順  

次の承認待ちアクション案:
1. 方式＋流用＋詳細のレビューコメント反映  
2. リポジトリ名/パス決定  
3. Slice 0–1 実装開始  

---

## Appendix — 決定ログ（対話）

1. ハイブリッド常駐＋ジョブ  
2. 単一プロセス段階ループ  
3. DB のみ窓口  
4. Policy 定時、常駐は LLM なし  
5. 1 ジョブで全仮説  
6. BUY limit / SELL market 優先  
7. SQLite  
8. 別リポジトリ新規  
