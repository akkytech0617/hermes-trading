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

全 WP0–7 完了 かつ:

```text
cd ~/.hermes/scripts/trade-core
pytest -q                 # すべて green
trade-core status         # クラッシュせず loops/positions/pending 表示
# 手動で intent → filled が SQLite で追跡可能（Fake broker で可）
# forced_drawdown が LLM なしで SELL intent を生成するテスト green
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

---

## WP5 — Runtime: Safety + Drain + Loop（AIなし垂直スライス）

### 目的

手動 Intent → 約定まで、および -10% 強制を常駐だけで実現する。

### 作業内容

1. `runtime/safety.py` — positions+quotes → forced SELL intents enqueue
2. `runtime/queue_drain.py` — pending を priority 消化、precheck、place、status 更新
3. `runtime/loop.py` — 段階ループ（詳細設計 A2）
4. `runtime/heartbeat.py` — ファイルまたは runtime_state に timestamp/cycle
5. pause 時: BUY pending は cancel 可、P0/P1 SELL のみ実行

### 重要仕様（固定）

- invalid quote (last<=0): force 判定 skip + market_flag。**crash しない**
- forced intent: `reason_code="forced_drawdown"`, priority=0, order_style=MARKETISH
- 同一 symbol の open forced が既に pending/submitted なら重複抑制（ただし rejected 後は再投入）
- drain は **LLM を import しない**（tests で禁止リスト）

### CLI（Human 最小）

```bash
trade-core intent add --symbol US.AAA --side BUY --qty 1 --limit 100 --reason manual_test
trade-core intent add --symbol US.AAA --side SELL --qty 1 --style MARKETISH --reason manual_test
trade-core runtime once          # 1 cycle
trade-core runtime run --cycles N
trade-core status
trade-core pause / resume
```

実装は `python -m trade_core.human.cli` でも可。README にエントリ統一。

### テスト（必須・FakeBroker）

| ID | 手順/期待 |
|----|-----------|
| R1 | pending BUY → once → filled + position |
| R2 | position あり pending SELL → flat |
| R3 | avg_cost=100, quote=90 → once → forced SELL intent → filled |
| R4 | priority: forced が先に処理される |
| R5 | max positions 中の BUY は rejected |
| R6 | pause 中 BUY は実行されない / forced は実行される |
| R7 | last=0 で force せず flag |
| R8 | stale pending 検知（clock freezegun 可） |
| R9 | loop が LLM モジュールを import しない |

### DoD

- [ ] R1–R9 green
- [ ] README に「垂直スライス実証コマンド」をコピペ可能で記載
- [ ] 実行ログ or sqlite ダンプ例を `docs/RUNBOOK.md` に記載（実コマンド結果）

### 手動デモ手順（担当AIが実行しログを残す）

```bash
# 新DBで
trade-core ledger init
trade-core intent add --symbol US.TEST --side BUY --qty 2 --limit 50 --reason demo
trade-core runtime once --broker fake --fake-last US.TEST=50
trade-core status
# positions に US.TEST があること
# 価格を落として force
trade-core runtime once --broker fake --fake-last US.TEST=45
# intents/orders に forced SELL の痕跡
```

**完了条件:** 上を無断変更なしで再現でき、status/DB が期待どおり。

---

## WP6 — Context Export + Observation/Intents Write 契約（Hermes接続面）

### 目的

AI が DB とだけ会話する CLI 契約を固定する。

### 作業内容

1. `trade-core context research` → JSON stdout（market flags + universe + positions + last obs summary）
2. `trade-core context policy` → active policies + positions + room(slots) + recent obs + flags
3. `trade-core observation write --file` — schema validation 後 INSERT
4. `trade-core intents write --file` — validation + global max3 re-filter + INSERT intents/holds
5. JSON Schema を `docs/` または `src/trade_core/contracts/` に置く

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

### テスト

| ID | 内容 |
|----|------|
| C1 | valid observation write → row exists |
| C2 | invalid schema → exit !=0, no row |
| C3 | intents write BUY over max positions → rejected or filtered with note |
| C4 | context policy が JSON としてパース可能 |
| C5 | hold only でも decide_ok に使える行が残る |

### DoD

- [ ] スキーマファイル + テスト green
- [ ] DATA_CONTRACT に例 JSON が載っている
- [ ] Hermes が OpenD を呼ばなくても Policy 成果を DB に残せる

### ジョブ用プロンプト雛形（実装）

`jobs/research_prompt.md`, `jobs/policy_prompt.md` に:

1. まず `trade-core context ...` を実行
2. 解析
3. **最後に必ず** write CLI を実行
4. write の exit code と sqlite 確認コマンドを自己検証
5. 失敗したら成功と書かない

（Hermes 実ジョブ登録は WP8 でも可。雛形自体はこの WP）

---

## WP7 — Improve / ループ計測 / 通知最小 / Human 完成

### 目的

フェーズ1合格（ループ3回）を **機械的に数えられる**ようにする。

### 作業内容

1. `daily_measure.py`（または `trade-core measure daily`）

ループ1回の判定（要件どおり）:

```text
research_ok: observations for trade_date >=1
decide_ok: intents or hold_decisions for trade_date >=1
act_ok: no non-terminal intents older than stale OR all intents terminal for that date
measure_ok: measure job wrote summary row / note
improve_ok: improvements row for that date (including no_change=1)
completed = all five true
```

2. improve propose/apply/rollback  
   - safe: params 微調整・universe 数件・prompt パス（パスがなければ stub）  
   - dangerous: risk緩和 / short / lev / REAL / 資金拡大 → `awaiting_human` only

3. consecutive_no_change を runtime_state で管理。**5で anomaly flag + notify**

4. notify: Slack は既存移植でよいが、**default は dry-run/log**。認証ない環境でテストが落ちないこと

5. `trade-core force-close --all` → 全 open に P1 SELL MARKETISH

6. `trade-core status` 表示:

```text
loops_completed: x
last_trade_date: ...
pending_intents: n
open_positions: ...
paused: bool
consecutive_no_change: n
```

### テスト

| ID | 内容 |
|----|------|
| M1 | 5ステップ全部揃うと loop completed +1 |
| M2 | research 欠落なら completed にならない |
| M3 | no_change 5回で flag |
| M4 | dangerous apply は自動で applied にならない |
| M5 | force-close-all が intents を積む |
| M6 | status JSON/text がパース可能なキーを含む |

### DoD

- [ ] M1–M6 green
- [ ] RUNBOOK にフェーズ1判定手順
- [ ] 通知欠損でもコアが動く

---

## WP8（任意だが推奨）— OpenD 実接続スモーク + ジョブ配線

### 目的

SIMULATE 実口座で垂直スライスを証明する。**旧 TM を stop してから**。

### 前提チェック（手順に含める）

```bash
# 旧TMが動いていないこと
pgrep -af trading_manager || true
# 必要なら旧ジョブ pause（現行手順に従う、推測でREALを触らない）
```

### 作業内容

1. opend-start、port listen 確認（curl ではなく listen）  
2. Fake ではなく OpenD broker で最小 BUY/SELL（**極小 qty**）  
3. Hermes cron へ research/policy を **登録する場合**は deliver 先とスケジュールを RUNBOOK に記録  
4. 失敗したら ISSUE に残し、WP5 Fake の DoD を回帰

### DoD

- [ ] 実SIMで intent→fill が1件以上 Ledger にある **または** ブロッカーが再現手順付きで文書化
- [ ] 旧TMとの二重稼働がない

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
                 └─ WP5 runtime vertical slice   ←──── 最重要マイルストーン
                     └─ WP6 AI contracts
                         └─ WP7 measure/improve/human
                             └─ WP8 live optional
```

**外に出してよい最初のデモ:** WP5 DoD  
**フェーズ1要件に直結する完了:** WP7 DoD  
**実運用候補:** WP8

---

## 4. ファイル作成マップ（期待される主要ファイル）

| WP | 主要ファイル |
|----|----------------|
| 0 | repo skeleton, README, pytest |
| 1 | `util/timebase.py`, `util/config.py`, holidays copy |
| 2 | `ledger/db.py`, `migrations/001_*.sql`, `repository.py` |
| 3 | `domain/*.py`, blocklist yaml |
| 4 | `broker/port.py`, `fake.py`, `opend.py` |
| 5 | `runtime/*.py`, human CLI intents/runtime |
| 6 | context + write CLIs, schemas, job prompt md |
| 7 | measure, improve, notify, status, force-close |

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
And runtime once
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
8. ループ計測  
9. （任意）実SIM  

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
