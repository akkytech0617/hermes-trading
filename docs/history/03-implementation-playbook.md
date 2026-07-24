> **凍結文書（2026-07-24 凍結）**
> この実装手順書（WP0–WP9 全文）は凍結された設計履歴です。WP0–WP8 は完了済み、実行済み手順の全文は本書を参照。現行の進行中 WP は `docs/03-implementation-playbook.md`（スリム版）を参照。以後更新しない。

# trade-core 実装手順書（他AIコーディングツール向け）

作成: 2026-07-09  
対象読者: 実装を担当する AI / 人間エンジニア  
前提ドキュメント（必読、矛盾時はこの3つが優先順位高→低）:

1. `~/.hermes/plans/2026-07-09-autonomous-trading-requirements-draft.md` (v0.3)
2. `~/.hermes/plans/2026-07-09-autonomous-trading-minimal-design.md` (v0.1)
3. `~/.hermes/plans/2026-07-09-architecture-decisions-and-detailed-design.md` (v0.1)

現行コード（部品カタログ・参照専用）:
- `~/.hermes/scripts/trading/` （hermes-moomoo-trading）

---

## 0. この手順書の使い方

### 0.1 原則

1. **WP（Work Package）を順番に完了**する。後ろの WP に飛ばない。
2. 各 WP は **完了条件（DoD）をすべて満たしてから** 次へ進む。
3. 成果物は **実行可能なコード + 自動テスト + 手動検証ログ**。説明文章だけでは未完了。
4. **旧 TradingManager と同時に実発注しない**（二重発注禁止）。
5. フェーズ1は **SIMULATE のみ**。REAL 経路をデフォルト有効にしない。
6. Runtime から **LLM/Hermes を呼ばない**。
7. Hermes ジョブは **OpenD を直接叩かない**（CLI → DB のみ）。
8. 不確実なら実装を広げず、本手順の「未決」を Issue/NOTES に残して WP 内の最小解釈で進む。

### 0.2 推奨リポジトリ配置（未指定ならこれで確定）

```
~/.hermes/scripts/trade-core/
```

- Git 新規リポジトリ
- Python 3.11+
- 仮想環境: 新規 venv または `~/.hermes/hermes-agent/venv` 共有可。**pytest が通る解釈で固定し README に明記**

### 0.3 参照してよい現行パス（移植用）

読み取り可。**無断で現行リポジトリを大規模改変しない**（新 repo に移植する）。

| 用途 | 現行パス |
|------|----------|
| 注文CLI参考 | `.../trading/agents/executor.py` |
| OpenD gateway参考 | `.../trading/gateway/opend_gateway.py` |
| 祝日 | `.../trading/us_market_holidays.json` |
| session概念 | `.../trading/state_io.py` の `session_window` |
| 市場status | `.../trading/market_status.py` |
| Slack | `.../trading/utils/slack_notifier.py` |
| リスク思想 | `.../trading/agents/risk_guardian.py`（SELL size バグは持ち込まない） |
| OpenD scripts | `.../trading/opend-skills/` （サブモジュール/コピー方針は WP0 で決定） |
| start/stop | `.../trading/opend-start.sh`, `opend-stop.sh` |

### 0.4 絶対に持ち込まないもの

- `trading_manager.py` の「常駐が LLM spawn」構造
- calendar day だけで session を切るクエリ
- `price<=0` を原因に **強制SELLまで** 無効化する設計（invalid quote は skip + flag）
- watchlist 更新を LLM の任意ツール任せ
- デフォルト REAL
- 毎判断 Slack

### 0.5 既存流用

流用・移植のファイル単位レシピは別紙:

- [`04-reuse-migration-playbook.md`](04-reuse-migration-playbook.md)

P/A 部品は **必ず 04 の RM-xx を読んでから** 対応する。概要だけの 02 Part B だけで実装しない。

OpenD scripts は既定で LEGACY を path 参照（コピーしない）。詳細は 04 §0.4。

### 0.6 完了のグローバル定義（プロジェクト）

全 WP0–9 完了 かつ:

```text
cd ~/.hermes/scripts/trade-core
pytest -q                 # すべて green
trade-core status         # クラッシュせず loops/positions/pending 表示
# 手動で intent → filled が SQLite で追跡可能（Fake broker で可）
# forced_drawdown が LLM なしで SELL intent を生成するテスト green
# OpenD SIM で 3 loop が完了し監査可能（WP8）
# Hermes が診断・強制決済・承認・復旧を実行できる（WP9）
```

---

## 1. 受入可能な「解釈の自由」と「固定」

### 固定（変えない）

- ハイブリッド / Runtime 無脳 / Ledger=SQLite 唯一窓口
- BUY limit / SELL（forced）marketish
- max positions 3 / short禁止 / lev禁止 / SIM only
- forced_dd = ポジション **-10%**
- one_trade_cap 仮 **5%**
- 複数仮説は1ポリシージョブで順評価

### 自由（WP内で決めて README/ADR に1行残す）

- パッケージマネージャ（pip / uv）
- CLI エントリ名（`trade-core` 推奨、`python -m trade_core` 可）
- UUID の生成方法
- MARKETISH の具体的な limit オフセット（例: last * 0.995 for SELL）
- OpenD scripts を vendor するか path 参照するか

---

## WP0 — リポジトリ骨格と規約

### 目的

実装可能な空リポジトリと品質ゲートを作る。

### 作業内容

1. ディレクトリ作成、git init
2. パッケージレイアウト（詳細設計 C1 に準拠）:

```text
trade-core/
  README.md
  pyproject.toml  (または requirements.txt + setup)
  config/default.yaml
  config/symbols_blocklist.yaml
  src/trade_core/
    __init__.py
    domain/
    ledger/
    runtime/
    broker/
    research/
    policy/
    improve/
    human/
    notify/
    util/
  jobs/
  tests/
  docs/
    ADR.md
    DATA_CONTRACT.md
    RUNBOOK.md
    IMPLEMENTATION_STATUS.md
```

3. `docs/ADR.md` に方式決定 D1–D10 を要約コピー
4. `IMPLEMENTATION_STATUS.md` に WP チェックリストをコピーして進捗管理
5. `trade_date` / logging の util スタブ（実装は WP1）
6. pytest が1本通る `tests/test_smoke.py`

### 実装バインディング

- デフォルト env は YAML で `env: SIMULATE`
- コード中に REAL を選ぶ場合は **明示フラグ2つ**（設定 + CLI）が揃わないと raise

### テスト

```bash
pytest -q
```

最低:

- `test_smoke` passes
- import `trade_core` succeeds

### DoD（すべて必須）

- [ ] リポジトリパスが README に記載
- [ ] `pytest -q` green
- [ ] ADR / DATA_CONTRACT ひな型 / IMPLEMENTATION_STATUS がある
- [ ] 現行 `trading/` を git submodule 化していないなら、参照パスを README に記載
- [ ] 「旧TMと同時発注しない」注意が README にある

### 成果物パス例

- `README.md`
- `docs/ADR.md`
- `tests/test_smoke.py`

---

## WP1 — trade_date / session / 設定ロード

### 目的

時刻と設定の単一の真実を作る（現行の最大クラスのバグ再発防止）。

### 作業内容

1. `src/trade_core/util/timebase.py`（名は任意）

```python
# 必須API（名前は同等で可）
def now_jst() -> datetime: ...
def current_trade_date(now: datetime | None = None) -> str | None:
    """
    21:00<=t<24:00 -> YYYY-MM-DD (calendar today)
    00:00<=t<06:00 -> YYYY-MM-DD (calendar yesterday)
    else -> None  # outside core session; callers must handle
    """
def session_window(trade_date: str) -> tuple[str, str]:
    """trade_date T21:00:00+09:00 .. trade_date+1 T06:00:00+09:00"""
```

2. 祝日ロード: 現行 `us_market_holidays.json` をコピー or 参照
3. `is_us_equity_session_open(now)` / `is_holiday(date)`
4. config ロード: `config/default.yaml` + env override（最小）

### テスト（必須ケース）

| ケース | 入力 | 期待 |
|--------|------|------|
| T1 | 2026-07-08 22:00 JST | trade_date=2026-07-08 |
| T2 | 2026-07-09 01:30 JST | trade_date=2026-07-08 |
| T3 | 2026-07-09 12:00 JST | trade_date=None または outside |
| T4 | session_window(2026-07-08) | start .. 07-09T06:00 |
| T5 | holiday date | is_holiday True |

ファイル: `tests/test_timebase.py`, `tests/test_config.py`

### DoD

- [ ] 全必須ケース green
- [ ] `docs/DATA_CONTRACT.md` に trade_date 規則を原文で記載
- [ ] 他モジュールが `datetime.now().date()` を直接 trade_date に使っていないこと（grep で確認し NOTES に結果）

### 検証コマンド例

```bash
pytest -q tests/test_timebase.py tests/test_config.py
rg -n "trade_date.*=.*strftime|date\.today\(\)" src/ || true
```

---

## WP2 — Ledger（SQLite）+ リポジトリ API

### 目的

全コンポーネントの唯一窓口 DB を作る。

### 作業内容

1. `ledger/db.py`: 接続、WAL、`schema_version` 管理
2. `ledger/migrations/001_initial.sql` — 詳細設計 C3 のテーブル一式
3. `ledger/repository.py` に最低限のメソッド:

```text
upsert_policy / list_active_policies
upsert_universe_symbol / list_active_universe
insert_observation
insert_market_flag
insert_intent / list_pending_intents(priority ordered) / update_intent_status
insert_hold_decision
insert_order / insert_fill
get_open_positions / apply_fill_to_position
insert_improvement / set_runtime_state / get_runtime_state
start_loop_run / complete_loop_step
```

4. Intent status 遷移の server-side ガード（不正遷移は ValueError）

### スキーマ必須テーブル

policies, universe, observations, market_flags, intents, hold_decisions,
orders, fills, positions, improvements, loop_runs, runtime_state, schema_version

### テスト

| ID | 内容 |
|----|------|
| L1 | migrate on empty db |
| L2 | insert pending intent → list_pending order by priority |
| L3 | forced P0 が normal BUY より先 |
| L4 | filled へ遷移で position が建つ |
| L5 | SELL fill で position 減少/close |
| L6 | 不正 status 遷移が失敗 |
| L7 | runtime_state paused roundtrip |

ファイル: `tests/test_ledger.py`

### DoD

- [ ] 上記テスト green
- [ ] DB デフォルトパスが config で変わる
- [ ] DATA_CONTRACT に各テーブルの主キーと intent status 一覧

### 手動確認

```bash
python -m trade_core.ledger.db --init
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 ".tables"
```

---

## WP3 — Domain: Intent 優先度・サイズ・Safety ルール（純関数）

### 目的

I/O なしで検証可能な判断ロジックを固める。

### 作業内容

1. `domain/intent.py` — dataclass / enum: side, status, order_style, priority constants
2. `domain/sizing.py`

```text
max_qty_for_buy(portfolio_value, cash, entry_price,
                one_trade_cap=0.05, hard_dd=0.10, capital_share=...) -> int
```

規則（固定）:

- 想定最悪下落 = hard_dd 10%
- `max_loss_cash = portfolio_value * min(one_trade_cap, ...)`
- `qty <= floor(max_loss_cash / (entry_price * hard_dd))`
- cash / capital_share でも cap

3. `domain/safety_rules.py`

```text
should_force_close(avg_cost, last_price, threshold=-0.10) -> bool
precheck_intent(intent, portfolio) -> Allow|Deny(reason)
```

Deny 例: short, lev symbol, max positions, env!=SIMULATE, qty<=0, unknown symbol（正 open pos の SELL は可）

4. blocklist: `symbols_blocklist.yaml`（VTI, VT, SPY, QQQ, ...）— 売買禁止。参照用途は別 API

### テスト

| ID | 内容 |
|----|------|
| S1 | entry=100 last=90 → force True（-10%） |
| S2 | entry=100 last=90.01 → force False |
| S3 | BUY when positions==3 → Deny |
| S4 | SELL not held → Deny |
| S5 | BUY qty が 5% cap と 10% hard で制限される具体数値 |
| S6 | blocklist symbol BUY Deny |
| S7 | SELL は notional 大きくても order_size で落とさない |

### DoD

- [ ] 純関数テストのみで green（broker/network 不要）
- [ ] 数値例がテストにハードコードされ、仕様と一致

---

## WP4 — Broker Port + FakeBroker + OpenD アダプタ骨格

### 目的

執行を差し替え可能にし、**テストは Fake で完結**させる。

### 作業内容

1. `broker/port.py`

```python
class BrokerPort(Protocol):
    def quotes(self, symbols: list[str]) -> dict[str, Quote]: ...
    def place(self, req: PlaceOrderRequest) -> PlaceOrderResult: ...
    def cancel(self, broker_order_id: str) -> None: ...
    def poll_order(self, broker_order_id: str) -> OrderStatus: ...
    def positions(self) -> list[BrokerPosition]: ...
    def cash(self) -> float: ...
```

2. `broker/fake.py`

- 設定した last 価格を返す
- LIMIT BUY: limit>=last なら即 fill / SELL limit<=last なら即 fill
- MARKETISH: 常に last で即 fill
- 拒否シナリオをフラグで再現

3. `broker/opend.py`

- 現行 executor/opend-skills を参考に **薄いラッパ**
- 失敗時は例外型 `TransientBrokerError` / `FatalBrokerError` を区別
- この WP では **live テストは optional marker**
- SIMULATE 固定

### テスト

| ID | 内容 |
|----|------|
| B1 | Fake quotes |
| B2 | Fake MARKETISH SELL fills at last |
| B3 | Fake LIMIT BUY 非到達は unfilled/submitted の規定どおり（仕様をテストに明記） |
| B4 | Port を使うコードが opend に直接依存しない（import グラフ or 型） |

### DoD

- [ ] Fake だけで fill が可能
- [ ] OpenD 実装が Port を満たす（メソッド存在）
- [ ] live テストは `@pytest.mark.live` で default 収集から外す

### WP3レビューからの申し送り（設計確定済み・WP3.5で実装完了）

- 部分約定は `partial` status を作らず、`submitted` のまま累積 fill 数量で
  進捗を導出する。`record_fill()` が完全約定を自動判定して `filled` に遷移する。
- `update_order_status(order_id, new_status, broker_order_id)` で Order status を
  更新する。Order は監査情報として扱い、独立した状態機械は設けない。
- 約定数量は整数株のみ。`_validate_qty()` が Python 境界で bool/float/0以下を拒否し、
  DB CHECK 制約が `typeof(qty)='integer' AND qty > 0` で担保する。
- `record_fill(order_id, fill_qty, fill_px)` が約定反映の標準 API。
  単一トランザクションで fill/position/order/intent を原子的に更新する。
- `insert_intent()` から status 引数を削除し、常に `pending` で作成する。
- `normalize_symbol()` が全入力境界で `US.<TICKER>` へ正規化する。
- `idx_intents_dedup_active` が active intent の重複を DB 制約で保証する。

---

## WP5 — Runtime 実行基盤（AIなし常駐）

### 目的

Fake 上で Intent から約定・Position 更新まで常駐 Runtime が完走する。

### 作業内容

1. Runtime cycle、常駐 loop、graceful SIGTERM を実装する。cron が Runtime を
   開始・停止し、Runtime は SIGTERM 受信時に実行中 cycle を終えて終了する。
2. `market_snapshots` を追加し、quote と Research data を分離する。
3. reconcile 検出、Safety scan、priority drain、submitted order の継続 poll、
   heartbeat を実装する。cycle 順序は
   `quote → reconcile → Safety → intent drain → order poll → heartbeat`。
4. 最大 3 Position、no short、no leverage、SIM only、stale、dedup、Policy 帰属、
   BUY clamp を発注直前に再検証する。
5. Safety が作る強制 SELL Intent を処理する。人間向け force-close CLI は追加しない
   （WP9 で提供）。

### 重要仕様（固定）

- Runtime は LLM を呼ばず、Ledger 更新は Repository API のみに限定する。
- `pause` / `resume` は廃止。通常停止は cron 停止と graceful SIGTERM。
- invalid quote (last<=0): force 判定 skip + market_flag。**crash しない**
- forced intent: `reason_code="forced_drawdown"`, priority=0, order_style=MARKETISH
- 同一 symbol の open forced が既に pending/submitted なら重複抑制（ただし rejected 後は再投入）
  → `idx_intents_dedup_active` がDB制約で保証。`IntegrityError` を catch して skip する。
- 新規 Intent は必ず `pending` から開始 → `insert_intent()` で status 引数削除済み（WP3.5）
- fill記録・position反映・order/intent状態更新は同一トランザクション → `record_fill()` で実装済み（WP3.5）
- symbol は入力境界で正規化 → `normalize_symbol()` で実装済み（WP3.5）
- 約定反映は `record_fill(order_id, fill_qty, fill_px)` を標準APIとして使用する
- BUY 数量は Intent 保存時と発注直前の両方で `max_qty_for_buy` へクランプする。
- Runtime の価格記録は専用 `market_snapshots` に保存し、Research observation と分離する。
- reconcile 差異は記録し、未解決銘柄の新規 BUY を禁止する。差異を推測で自動補完しない。
- Position は建玉を作った Policy/version に帰属させ、別 Policy による同一銘柄への
  買い増しを禁止する。
- drain は **LLM を import しない**（tests で禁止リスト）

### CLI（最小・実証用）

```bash
trade-core runtime run           # 常駐 loop（cron が開始・停止）
trade-core status
```

`runtime once`、`pause`、`resume`、`intent add` は製品 CLI として提供しない。
テストは `TradingRuntime.run_cycle()` API を直接呼び、Intent は
`LedgerRepository.insert_intent()` で投入する。

### テスト（必須・FakeBroker）

| ID | 手順/期待 |
|----|-----------|
| R1 | BUY/SELL Intent が Order、Fill、Position へ正しく反映される |
| R2 | drawdown 超過時に強制 SELL が最優先で実行される |
| R3 | 最大 Position 数、short、leverage、SIM only、stale、重複、Policy 帰属違反を拒否する |
| R4 | 過大 BUY を発注直前にクランプする |
| R5 | cycle をまたいだ submitted → filled を処理する |
| R6 | Fill 保存失敗時に関連更新を全 rollback する |
| R7 | reconcile 差異を記録し、該当銘柄の BUY を止める |
| R8 | heartbeat と graceful SIGTERM が正しく動く |
| R9 | Runtime に LLM、pause、resume の依存がない |
| R10 | execution snapshot だけでは `research_ok` にならない |

### DoD

- [ ] R1〜R10 が FakeBroker で成功する
- [ ] synthetic Intent が `Intent → Order → Fill → Position` を完走する
- [ ] 強制 SELL、reconcile gate、複数 cycle poll、graceful shutdown を再現できる
- [ ] README に「垂直スライス実証コマンド」をコピペ可能で記載
- [ ] 実行ログ or sqlite ダンプ例を `docs/RUNBOOK.md` に記載（実コマンド結果）

### 完了後の状態

AI を使わない常駐 Runtime が安全に注文を実行できる。Research/Policy と Feedback loop
はまだ接続されていない。

### 検証手順（担当AIが実行しログを残す）

```bash
# テストで検証（tests/test_runtime.py）
pytest -q tests/test_runtime.py
# 全 R1〜R10 が FakeBroker で成功すること
# RUNBOOK に sqlite ダンプ例を記載する
```

**完了条件:** R1〜R10 が全て成功し、RUNBOOK に実行結果例が記載されている。

---

## WP6 — Hermes Research/Policy 契約 (DONE)

### 目的

Research/Policy の成果物を検証・監査して Ledger へ渡せる。

### 作業内容

1. Research/Policy の versioned JSON schema と context/write CLI を追加する。
2. Policy context に cash、portfolio value、capital share、Position、market state を含める。
3. Policy output を検証し、最大 Position 数、Policy 帰属、dedup、BUY clamp を適用して
   Intent を保存する。BUY clamp は保存時に `max_qty_for_buy` で強制する。
4. `job_runs` を追加し、Hermes job の開始、成功、失敗、構造化エラーを記録する。
5. Broker を直接呼ばない Research/Policy job script を追加する。

### observation.schema.json（必須キー）

```json
{
  "schema_version": 1,
  "source_run_id": "string",
  "market": {},
  "symbols": [{"symbol": "US.XXX"}]
}
```

### intents.schema.json

```json
{
  "schema_version": 1,
  "source_run_id": "string",
  "intents": [
    {
      "symbol": "US.XXX",
      "side": "BUY|SELL",
      "qty": 1,
      "limit_price": 0,
      "order_style": "LIMIT|MARKETISH",
      "reason_code": "string",
      "policy_id": "string|null"
    }
  ],
  "holds": [
    {"policy_id": "string|null", "reason_code": "string", "note": "string"}
  ]
}
```

サーバ側で trade_date / priority / intent_id を補完してよい。
`intents write` は validation + global max3 re-filter + dedup +
symbol正規化 + BUY clamp + INSERT intents/holds を行う。

### テスト（結果: C1〜C6 全て green）

| ID | 内容 | 結果 |
|----|------|------|
| C1 | valid な Research/Policy output を保存できる | green |
| C2 | invalid schema は nonzero exit となり、部分保存しない | green |
| C3 | HOLD は Order を作らず `decide_ok` を満たす | green |
| C4 | 過大 BUY、最大 Position 数、Policy 帰属違反を保存前に補正または拒否する | green |
| C5 | job 成功・失敗を `job_runs` と JSON error から追跡できる | green |
| C6 | execution snapshot は Research freshness に影響しない | green |

### DoD

- [x] C1〜C6 が成功する
- [x] synthetic Research/Policy payload が契約経由で Ledger へ到達する
- [x] OQ-1 の BUY 上限が保存時と実行時の両方で強制される
- [x] DATA_CONTRACT に例 JSON が載っている

### 完了後の状態

Hermes が監査可能な Research/Policy artifact を供給し、Runtime がその Intent を実行できる。

### ジョブ用プロンプト雛形（実装）

`jobs/research_prompt.md`, `jobs/policy_prompt.md` に:

1. まず `trade-core context ...` を実行
2. 解析
3. **最後に必ず** write CLI を実行
4. write の exit code と sqlite 確認コマンドを自己検証
5. 失敗したら成功と書かない

（Hermes 実ジョブ登録は WP8 でも可。雛形自体はこの WP）

### 実装メモ（WP6 完了・2026-07-21）

**状態: DONE**（348 tests green, 5 deselected）

実装したもの:

- `ledger/migrations/003_jobs.sql`: `job_runs` テーブル（job_name CHECK
  research|policy|measure|improve、status CHECK running|success|failed、
  error_json）。schema_version 3。indexes: `idx_job_runs_run_id`、
  `idx_job_runs_job_name_status`。
- `ledger/repository.py` 追加メソッド: `start_job_run`、`finish_job_run`、
  `get_job_runs`、`has_observations`、`has_decisions`、`list_observations`、
  `list_recent_market_flags`、`get_active_policy_version`。
- `runtime/loop.py`: 各 cycle で `{cash, portfolio_value, ts, cycle_id}` を
  `runtime_state["account_snapshot"]` へ書き込む。
- `research/contract.py`: `validate_observation(data)`、
  `save_observation(repo, trade_date, data) -> int`。
- `policy/contract.py`: `WriteResult` dataclass、
  `validate_intents_payload(data)`、
  `write_intents(repo, trade_date, data, settings, account_snapshot, run_id) -> WriteResult`
  （semantic checks、BUY clamp fail-open、dedup、job_run tracking、単一トランザクション）。
- `research/schemas/observation.v1.json`、`policy/schemas/intents.v1.json`
  （draft-07、schema_version=1、package-data でバンドル）。
- `cli.py`: `context research|policy --trade-date <D|AUTO>`、
  `observation write --file F`、`intents write --file F`。TRADE_CORE_DB_PATH 環境変数で
  DB パス上書き（config.load_config で解決）。
- `jobs/research_prompt.md`、`jobs/policy_prompt.md`: ジョブ用プロンプト雛形。
- `pyproject.toml`: `jsonschema>=4,<5` 依存追加、schema ファイルの package-data 指定。

設計決定（承認済み）:

1. **jsonschema ライブラリ** で構造検証。スキーマファイルを package-data としてバンドル。
2. **fail-open** for BUY clamp: `account_snapshot` が無い場合はクランプを skip し note に
   記録。最終防御は WP5 drain-time クランプ。
3. **AUTO trade_date 厳格**: `current_trade_date(now_jst())` が core session 外で None を
   返した場合はエラーで exit 1。
4. **BUY は必ず LIMIT** で limit_price > 0。SELL は LIMIT or MARKETISH。

---

## WP7 — Measure、Improve、戦略更新

### 目的

Fake 上で成績集計と安全な戦略更新を含む 1 loop が完了する。

### 作業内容

1. `trades` を追加し、SELL ごとの実現損益、保有時間、exit reason、Policy/version を保存する。
2. `performance_snapshots` を追加し、Policy/version ごとの日次成績を集計する。
3. Research、Decide、Act、Measure、Improve が揃った場合だけ
   `loop_runs.completed` を更新する。

```text
research_ok: observations for trade_date >=1
decide_ok: intents or hold_decisions for trade_date >=1
act_ok: no non-terminal intents older than stale OR all intents terminal for that date
measure_ok: measure job wrote summary row / note
improve_ok: improvements row for that date (including no_change=1)
completed = all five true
```

`completed` は5項目の更新後に自動再計算し、呼び出し側の任意操作にしない。

4. safe improvement を新しい Policy version として原子的に適用し、旧 version を
   `superseded` にする。
5. rollback 用の before/after data を保存する。dangerous improvement は
   `awaiting_human` に留める。
6. `no_change` 5 回連続、broker/reconcile 異常、stale Intent などを通知する。
7. Fake 上の end-to-end feedback loop を追加する。

### テスト

| ID | 内容 |
|----|------|
| M1 | SELL から正しい Policy 帰属と実現損益の Trade が作られる |
| M2 | Policy/version ごとの日次成績が正しく集計される |
| M3 | 5 step が揃った場合だけ completed loop が増える |
| M4 | safe change が新 version を作り、失敗時は全変更を rollback する |
| M5 | dangerous change は自動適用されない |
| M6 | `no_change` 5 回で anomaly と通知が発生する |
| M7 | 通知障害が routine を止めない |
| M8 | Fake 上で 1 feedback loop が完了する |

### DoD

- [ ] M1〜M8 が成功する
- [ ] Policy 別成績を照会できる
- [ ] safe strategy update が version 管理され、原子的かつ rollback 可能である
- [ ] Fake 上で 1 loop 以上が完了する

### 完了後の状態

成績集計と安全な戦略更新を含む通常ルーチン全体が Fake 上で動作する。

---

## WP8 — OpenD SIM 統合と合格判定

### 目的

実スケジュールで 3 loop を完了し、通常運用が成立する。**旧 TM を stop してから**。

### 前提チェック（手順に含める）

```bash
# 旧TMが動いていないこと
pgrep -af trading_manager || true
# 必要なら旧ジョブ停止（現行手順に従う、推測でREALを触らない）
```

### WP3レビューからの申し送り

- Runtime接続時のmigration自動適用と、初期化・保守操作の責務を分離するかを
  `OPEN_QUESTIONS.md` の決定後に反映する（OQ-7 で解決済み）。
- REAL運用は本WPの対象外。将来着手時は安全な明示アンロックを維持しつつ、
  常駐運用で毎回手作業を要求しない運用契約を先に決定する（OQ-5 参照、Phase 3 へ延期）。

### 作業内容

1. OpenD SIM の quote、order、fill、reconcile mapping を検証・補強する。
2. 既存の Broker/Ledger 差異を review 済み手順で解消する。
3. Runtime と Hermes 各 job を cron schedule へ接続する。
4. 旧 Trade Manager が停止済みであることを確認する。
5. 実通知先を接続し、OpenD SIM で 3 loop を実行する。

### テスト・合格条件

| ID | 内容 |
|----|------|
| A1 | Runtime が schedule どおり開始・終了する |
| A2 | Broker/Ledger が reconcile 後に一致する |
| A3 | SIM Intent が Broker の terminal state と Ledger に到達する |
| A4 | `loop_runs.completed >= 3` となり、全 step を監査できる |
| A5 | fatal anomaly、二重実行、short、leverage、REAL order がない |
| A6 | Policy 別成績と strategy update 履歴を確認できる |

### DoD

- [ ] A1〜A6 を満たす
- [ ] OQ-2 を reconcile 手順、OQ-6 を cron と config の責務分離で解決する

### 完了後の状態

通常ルーチンが OpenD SIM 上で無人運転し、監査可能な 3 loop を完了している。

---

## WP9 — 運用・保守 API

### 目的

Hermes が診断、停止、強制決済、承認、復旧を実行できる。

### 作業内容

1. service/schedule の状態確認、graceful start/stop、dead heartbeat recovery を追加する。
2. `force-close --all|--symbol` を追加し、P1 SELL Intent を enqueue する。
3. parameter、Policy status、dangerous improvement の監査付き変更・承認を追加する。
4. strategy rollback、backup、integrity check、guard 付き restore を追加する。
5. job failure、Runtime anomaly、loop、Intent、Order、Position、performance の
   diagnostics を追加する。
6. 全更新操作に idempotency key、JSON output、exit code、audit row を定義する。

### テスト

| ID | 内容 |
|----|------|
| O1 | force-close と更新操作を再実行しても重複しない |
| O2 | service stop が実行中 cycle を中断しない |
| O3 | override、approval、rollback、restore が原子的かつ監査可能である |
| O4 | operations command が Safety と Runtime を迂回できない |
| O5 | corrupt/incompatible backup の restore を拒否する |
| O6 | diagnostics が正常時・異常時とも安定した JSON を返す |

### DoD

- [ ] O1〜O6 が成功する
- [ ] ユーザーが SSH を直接操作せず、Hermes が診断と承認済み操作を実行できる
- [ ] REAL trading lock は維持し、OQ-5 は Phase 3 へ延期する

### 完了後の状態

通常ルーチンを変更せず、Hermes が診断、停止、強制決済、変更承認、rollback、
backup/restore を実行できる。

---

## 2. 横断ルール（全WP）

### 2.1 テスト実行の既定

```bash
cd ~/.hermes/scripts/trade-core
# venv を有効化（README の通り）
pytest -q
pytest -q -m "not live"
```

### 2.2 コミット粒度（提案）

- 1 WP = 1 論理コミット以上
- メッセージ: `wpN: ...`
- 秘密情報をコミットしない

### 2.3 実装中に設計矛盾を見つけた場合

1. 勝手に方式 D1–D10 を覆さない  
2. `docs/OPEN_QUESTIONS.md` に追記  
3. その WP の最小推理で継続可能な時だけ継続  
4. 不可能なら WP を **BLOCKED** にして再現手順を書く

### 2.4 現行コード移植チェックリスト

移植 PR/コミット毎:

- [ ] SELL を max_order_amount で阻害していない
- [ ] session に calendar day only を使っていない
- [ ] Runtime から hermes/LLM client を呼んでいない
- [ ] 通知がデフォルト洪水にならない

### 2.5 禁止される「完了報告」

- テスト未実行での完了
- 失敗テストを xfail で隠す（正当理由なし）
- 「後で直す」を DoD に含めたまま次 WP
- 偽のコマンド出力の捏造

---

## 3. 依存関係図

```text
WP0
 └─ WP1 time/config
     └─ WP2 ledger
         └─ WP3 domain rules
             └─ WP4 broker port + fake
                 └─ WP5 runtime 実行基盤         ←──── 最重要マイルストーン
                     └─ WP6 Hermes Research/Policy 契約
                         └─ WP7 Measure/Improve/戦略更新
                             └─ WP8 OpenD SIM 3-loop 実証
                                 └─ WP9 運用・保守 API
```

**外に出してよい最初のデモ:** WP5 DoD
**フェーズ1要件に直結する完了:** WP8 DoD（3 loop 完了）
**運用保守完了:** WP9 DoD

---

## 4. ファイル作成マップ（期待される主要ファイル）

| WP | 主要ファイル |
|----|----------------|
| 0 | repo skeleton, README, pytest |
| 1 | `util/timebase.py`, `util/config.py`, holidays copy |
| 2 | `ledger/db.py`, `migrations/001_*.sql`, `repository.py` |
| 3 | `domain/*.py`, blocklist yaml |
| 4 | `broker/port.py`, `fake.py`, `opend.py` |
| 5 | `runtime/*.py` (loop, safety, queue_drain, heartbeat), market_snapshots, human CLI intents/runtime |
| 6 | context + write CLIs, schemas, `job_runs`, job prompt md |
| 7 | `trades`, `performance_snapshots`, measure, improve, notify, status |
| 8 | OpenD SIM mapping, cron schedule wiring, 3-loop acceptance |
| 9 | ops CLI (force-close, approve, rollback, backup/restore, diagnostics) |

---

## 5. 受け入れシナリオ（E2E 脚本・WP5+）

担当AIは `tests/test_e2e_fake_session.py` として自動化推奨:

```text
Given empty ledger and FakeBroker
When observation written for trade_date D
And policy writes BUY intent for US.AAA
And runtime runs until intent terminal
Then position US.AAA open
When last price drops -10% from avg_cost
And runtime run_cycle executes
Then forced SELL filled and position flat
When measure+improve no_change runs
Then loop_runs row has completed flags consistent
```

---

## 6. ロードマップ要約（人向け一行）

1. 箱  
2. 時間  
3. DB  
4. ルール  
5. Fake執行  
6. **Runtimeが脳なしで約定**
7. AIはJSONをDBへ
8. ループ計測・戦略更新
9. OpenD SIM 3-loop 実証
10. 運用・保守 API

---

## 7. 着手コマンド（WP0 冒頭コピペ）

```bash
mkdir -p ~/.hermes/scripts/trade-core
cd ~/.hermes/scripts/trade-core
git init
# 以降 WP0 のディレクトリを作成
# Python venv / deps / pytest smoke
```

作業開始時に `docs/IMPLEMENTATION_STATUS.md` の WP0 を `IN_PROGRESS` に更新すること。

---

## 8. 完了後の引き継ぎ物

次の人間/AI が運用に入るために必須:

1. README（起動・停止・status・禁止事項）  
2. RUNBOOK（旧TM切替、障害時）  
3. DATA_CONTRACT（JSON/SQL）  
4. pytest green の記録（コミットハッシュ）  
5. `.state/ledger.sqlite3` のパス  
6. 本手順の IMPLEMENTATION_STATUS 全 WP チェック済み  

---

## 9. 変更履歴

| ver | date | note |
|-----|------|------|
| 0.1 | 2026-07-09 | 初版。方式決定ドキュメントに基づく実装分解 |
| 0.2 | 2026-07-21 | 承認済み計画へ同期。WP5-WP8 再定義、WP9 追加。pause/resume 廃止、常駐 Runtime lifecycle、market_snapshots、reconcile BUY gate、BUY clamp 二段階、Position 帰属、safe/dangerous improvement、WP8 3-loop SIM、WP9 保守 API |
| 0.3 | 2026-07-21 | WP6 完了。実装メモ追加（migration 003、contract modules、CLI、job prompts、jsonschema） |
