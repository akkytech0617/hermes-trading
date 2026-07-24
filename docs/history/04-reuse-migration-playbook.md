> **凍結文書（2026-07-24 凍結）**
> この流用・移植プレイブック（RM-01–RM-15 全文）は凍結された設計履歴です。実行済みレシピの全文は本書を参照。未実行レシピ（RM-05, RM-10, RM-13, RM-14）は `docs/04-reuse-migration-playbook.md`（スリム版）を参照。以後更新しない。

# trade-core 既存流用・移植プレイブック

作成: 2026-07-09  
読者: 実装担当 AI / 人間  
親手順: [`03-implementation-playbook.md`](03-implementation-playbook.md)  
流用方針の要約元: [`02-architecture-decisions-and-detailed-design.md`](02-architecture-decisions-and-detailed-design.md) Part B  

**目的:** 「どのファイルの何を、どこへ、どう変えて持ってくるか」を迷わず実行できる粒度にする。

---

## 0. 使い方・共通ルール

### 0.1 パス略記

| 略記 | 実パス |
|------|--------|
| **LEGACY** | `~/.hermes/scripts/trading` |
| **NEW** | `~/.hermes/scripts/trade-core` |
| **OPEN D_SCRIPTS** | `LEGACY/opend-skills/skills/futuapi/scripts` |

### 0.2 移植の型

| 型 | 意味 | 作業スタイル |
|----|------|----------------|
| **COPY_EDIT** | ファイルを NEW にコピーし、依存を付け替えて残す | `cp` → 機械置換 → 不要関数削除 |
| **EXTRACT** | 一部関数/定数だけ抜き出し、新規モジュールに再配置 | 手動移植 + 新IF |
| **REWRITE_REF** | ロジックを読み、仕様だけ取り込み新規実装 | コピー禁止に近い |
| **SHELL_P** | シェルほぼそのまま | コピー + パス確認 |
| **SKIP** | 移植しない | 読むだけ / アンチパターン教材 |

### 0.3 絶対禁止（移植時にこれが出たら削除）

```
1. from trading_manager import ...
2. OpportunityEngine / desk.llm_client の常駐呼び出し
3. load_state / save_state_atomic への依存（legacy .state/YYYY-MM-DD.json）
4. calendar date only の日次集計（session_window / trade_date を使え）
5. Risk: SELL を max_order_amount で落とす再発
6. REAL をデフォルトにする分岐
7. hermes chat / subprocess hermes を Runtime から呼ぶ
```

### 0.4 Python / スクリプトパスの既定値（NEW 側）

移植後は次を `trade_core` 設定または定数に寄せる:

```python
# NEW 推奨
PYTHON = os.environ.get(
    "TRADE_CORE_PYTHON",
    str(Path.home() / ".hermes/hermes-agent/venv/bin/python3"),
)
# OpenD scripts: 方針 A = path 参照（コピーしない）— 本プレイブックの既定
OPEND_SCRIPTS_DIR = Path(os.environ.get(
    "OPEND_SCRIPTS_DIR",
    str(Path.home() / ".hermes/scripts/trading/opend-skills/skills/futuapi/scripts"),
))
```

**OpenD scripts 配置（WP0 で確定させる既定回答）:**

- **既定: コピーしない。LEGACY の `opend-skills` を絶対パス参照。**
- 理由: Futu 公式更新を単一箇所に保つ / 新 repo が巨大になるのを避ける。
- 代替: 将来 monorepo 分離時に subtree 化。今は環境変数で上書き可能にする。

### 0.5 移植 PR の DoD（部品ごと）

各 RM（Reuse Module）完了時:

```bash
cd NEW
pytest -q tests/test_<module>.py
# Runtime が LLM を import していないこと（該当する場合）
rg -n "hermes|llm_client|OpportunityEngine" src/trade_core/runtime || true
```

---

## 1. 全体マップ（一気見）

| RM | コンポーネント | 型 | 主ソース（LEGACY） | 行き先（NEW） | 載せる WP |
|----|----------------|----|-------------------|---------------|-----------|
| RM-01 | time / session | EXTRACT | `state_io.py` `session_window`,`JST`,`now_jst` / `trading_utils.py` MarketStatus | `src/trade_core/util/timebase.py` | WP1 |
| RM-02 | holidays | COPY_EDIT | `us_market_holidays.json` | `config/us_market_holidays.json` | WP1 |
| RM-03 | logging | COPY_EDIT | `utils/log_config.py` | `src/trade_core/util/log_config.py` | WP0/1 |
| RM-04 | SQLite migrate 流儀 | EXTRACT | `journal/db.py` | `src/trade_core/ledger/db.py` | WP2 |
| RM-05 | Slack notify | COPY_EDIT | `utils/slack_notifier.py` | `src/trade_core/notify/slack.py` | WP7 |
| RM-06 | OpenD start/stop | SHELL_P | `opend-start.sh`,`opend-stop.sh` | `jobs/opend-start.sh`,`opend-stop.sh` | WP8 (or WP0) |
| RM-07 | CLI runner + portfolio/orders | EXTRACT | `trading_utils.py` `run_cli`,`fetch_portfolio`,`fetch_orders`,`PYTHON`,`SCRIPTS_DIR` | `src/trade_core/broker/cli_support.py` | WP4 |
| RM-08 | Snapshot quotes | EXTRACT | `market_watcher.py` (fetch only) / quote `get_snapshot.py` | `src/trade_core/broker/quotes.py` | WP4 |
| RM-09 | Order place/poll | EXTRACT+REWRITE | `agents/executor.py` + gateway poll | `src/trade_core/broker/opend.py` | WP4–5 |
| RM-10 | Gateway health/retry | EXTRACT | `gateway/opend_gateway.py` | `src/trade_core/broker/gateway.py`（任意） | WP4/8 |
| RM-11 | Risk checks | REWRITE_REF | `agents/risk_guardian.py` + `models/risk_context.py` | `src/trade_core/domain/safety_rules.py` + runtime precheck | WP3 |
| RM-12 | Health/heartbeat | EXTRACT | `trading_health_check.py` | `src/trade_core/runtime/heartbeat.py` | WP5 |
| RM-13 | Universe list ops | REWRITE_REF | `watchlist_manager.py` | Ledger `universe` + CLI | WP2/6 |
| RM-14 | Unlock REAL | COPY_EDIT | `unlock_real_trading.py` | `tools/unlock_real_trading.py`（隔離・未配線） | 後回し |
| RM-15 | Improve guardrails | EXTRACT | `utils/feedback_integrator.py` | `src/trade_core/improve/` | WP7 |
| RM-X | TM / Desk / OE / state JSON | SKIP | 多数 | 移植禁止 | — |

**Wave 順序（実装AIはこの順で RM を消化）:**

```
WP0–1: RM-03, RM-01, RM-02
WP2:   RM-04, RM-13(概念)
WP3:   RM-11
WP4:   RM-07, RM-08, RM-09, (RM-10)
WP5:   RM-12 + 新規 Runtime（移植ではない）
WP7:   RM-05, RM-15
WP8:   RM-06, live opend wiring
```

---

## 2. 部品別レシピ

---

### RM-01 — time / session_window / market status

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/state_io.py` L20–79 付近: `JST`, `now_jst`, `session_window`, `SESSION_*` |
| 追加ソース | `LEGACY/trading_utils.py`: `MarketStatus`, `_is_us_dst`, `get_market_status` |
| 行き先 | `NEW/src/trade_core/util/timebase.py` |
| WP | WP1 |

#### 持っていくもの

```python
JST = timezone(timedelta(hours=9))
SESSION_START_HOUR = 21
SESSION_END_HOUR = 6

def now_jst() -> datetime: ...
def session_window(date_str: str) -> tuple[str, str]: ...  # ほぼそのまま
```

**新規で必ず足す（現行に無い / バグ再発防止の要）:**

```python
def current_trade_date(now: datetime | None = None) -> str | None:
    """21:00-24:00 -> calendar today; 00:00-06:00 -> yesterday; else None."""
```

`get_market_status` は zoneinfo 版を EXTRACT。PRE/RTH/POST 境界ロジックをコピー可。

#### 捨てるもの

- `load_state`, `save_state_atomic`, decisions JSONL API 全部
- `get_jst_date` を trade_date の代替に使うこと（名字が紛らわしいので NEW では **使わない**か `calendar_date_jst` に改名）

#### 依存の付け替え

| 旧 | 新 |
|----|-----|
| `from state_io import JST` | `from trade_core.util.timebase import JST` |

#### 受け入れテスト（WP1 と同一）

- 01:30 JST → trade_date = 前日
- session_window knowledge strings

#### 完了条件

- [ ] `current_trade_date` の必須ケース green
- [ ] legacy `state_io.load_state` を import していない

---

### RM-02 — US holidays JSON

| 項目 | 内容 |
|------|------|
| 型 | COPY_EDIT |
| ソース | `LEGACY/us_market_holidays.json` |
| 行き先 | `NEW/config/us_market_holidays.json` |
| WP | WP1 |

#### 作業コマンド例

```bash
cp LEGACY/us_market_holidays.json NEW/config/us_market_holidays.json
```

#### 読み込みAPI（新規）

```python
def load_holidays(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text())
    return data["holidays"]  # 現行キー名を維持。違えばアダプタ
```

現行 JSON のトップキーが `holidays` であることを **コピー後に assert するテスト** を1本置く。

#### 捨てるもの

- `daily_setup.py` の Slack/cron 編集ロジック（NEW では後で別実装）

---

### RM-03 — logging

| 項目 | 内容 |
|------|------|
| 型 | COPY_EDIT |
| ソース | `LEGACY/utils/log_config.py` |
| 行き先 | `NEW/src/trade_core/util/log_config.py` |
| WP | WP0/1 |

#### 機械置換

| 旧 | 新 |
|----|-----|
| `trading_manager.log` | `trade_core.log` |
| logger name 依存なし | そのまま |

```python
LOG_FILE = Path.home() / ".hermes" / "logs" / "trade_core.log"
```

#### 持っていくもの

- `setup_logging(level=...)` 丸ごと

#### 捨てるもの

- なし（単機能で安全）

#### 完了条件

- [ ] `setup_logging()` 二重呼び出しでハンドラが増えない（現行同様）
- [ ] デフォルトで `~/.hermes/logs/trade_core.log` を触る

---

### RM-04 — SQLite connection + migration runner

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/journal/db.py` 全体の **接続慣習とマイグレランナー** |
| 行き先 | `NEW/src/trade_core/ledger/db.py` |
| WP | WP2 |

#### 持っていくもの（ほぼそのまま）

```text
get_connection(db_path)
PRAGMA journal_mode=WAL
PRAGMA busy_timeout=5000
PRAGMA foreign_keys=ON
PRAGMA synchronous=NORMAL
_apply_migrations / _migration_files / _split_statements / schema_version
```

#### 必ず変えるもの

| 旧 | 新 |
|----|-----|
| `DB_PATH = .../journal.sqlite3` | `.../trade-core/.state/ledger.sqlite3`（config 可） |
| `MIGRATIONS_DIR = journal/migrations` | `trade_core/ledger/migrations` |
| 現行 `001_initial.sql` の中身 | **持込禁止**。NEW は Intent 中心の `001_initial.sql` を新規作成（02 ドキュメント C3） |

#### 捨てるもの

- `journal/models.py` の Decision/旧スキーマ
- `journal/api.py` の現行メソッド一式（インターフェースは NEW Repository）
- `JournalWriter.map_decision_entry`（旧 decision_entry dict 前提）

#### 移植してはいけない誤解

「journal のテーブル定義をコピーすれば早い」→ **否**。ランナーと PRAGMA だけ流用。

#### 完了条件

- [ ] 空 DB に NEW `001_*.sql` が当たる
- [ ] 現行 journal.sqlite3 を NEW が自動で開かない

---

### RM-05 — SlackNotifier

| 項目 | 内容 |
|------|------|
| 型 | COPY_EDIT |
| ソース | `LEGACY/utils/slack_notifier.py` |
| 行き先 | `NEW/src/trade_core/notify/slack.py` |
| WP | WP7 |

#### 持っていくもの

- `NotifyLevel`
- `_dedup_key` / dedup window 思想
- `SlackNotifier.send`
- chat.postMessage 呼び出し

#### 必ず変えるもの

| 旧 | 新 |
|----|-----|
| `_STATE_DIR / daily-thread.json` | config の path、または NEW `.state/daily-thread.json` |
| config.json の slack 節 | `config/default.yaml` の notify 節 |
| デフォルト「送る」 | **`dry_run: true` がデフォルト**。token 無しで例外にしない → log only |

#### 推奨 API 追加

```python
class SlackNotifier:
    def __init__(self, *, dry_run: bool = True, ...): ...
    def send(self, message: str, level: NotifyLevel) -> bool:
        if self.dry_run or not token:
            log.info("notify[%s]: %s", level, message)
            return False
        ...
```

#### 捨てるもの

- TradingManager 専用の文脈（order id 埋め込み前提の一部分は残してよい）

#### ポリシー整合

要件: 日次/週次 + 異常のみ。`ORDER` レベルで毎 intent を送る呼び出しを Runtime に書かない。

#### 完了条件

- [ ] token 無し pytest green（dry_run）
- [ ] 同一メッセージ 30 分 dedup が単体テストできる

---

### RM-06 — OpenD Docker start/stop

| 項目 | 内容 |
|------|------|
| 型 | SHELL_P |
| ソース | `LEGACY/opend-start.sh`, `opend-stop.sh` |
| 行き先 | `NEW/jobs/opend-start.sh`, `jobs/opend-stop.sh` |
| WP | WP0 配置 / WP8 使用 |

#### 作業

```bash
cp LEGACY/opend-start.sh NEW/jobs/
cp LEGACY/opend-stop.sh NEW/jobs/
chmod +x NEW/jobs/opend-*.sh
```

中身は現状:

```bash
sudo docker start opend
sudo docker stop opend
```

#### 追加推奨（任意・短く）

```bash
# start 後
ss -tlnp | grep 11111 || echo "WARN: port 11111 not listening yet"
```

`curl` ヘルスチェックは **禁止**（OpenD は HTTP ではない）。

#### 完了条件

- [ ] スクリプトが repo にある
- [ ] RUNBOOK に「listen 確認は ss、curl しない」と明記

---

### RM-07 — run_cli / PYTHON / SCRIPTS_DIR / portfolio / orders

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/trading_utils.py` |
| 行き先 | `NEW/src/trade_core/broker/cli_support.py` |
| WP | WP4 |

#### 持っていくもの

| シンボル | 用途 |
|----------|------|
| `PYTHON` | 上記 0.4 の既定 |
| `SCRIPTS_DIR` → rename `OPEND_SCRIPTS_DIR` | quote/trade 以下 |
| `run_cli(...)` | subprocess 共通 |
| `fetch_portfolio(trd_env)` | ポジション・現金 |
| `fetch_orders(trd_env)` | 注文一覧 |
| `fetch_portfolio_and_orders` | 省略可（呼び出し側で合成でも） |
| `calc_change_pct` | 汎用 |

#### 必ず変えるもの

```python
# 旧
TRADING_DIR = Path(__file__).parent
SCRIPTS_DIR = TRADING_DIR / "opend-skills/..."

# 新
OPEND_SCRIPTS_DIR = Path(os.environ.get("OPEND_SCRIPTS_DIR", DEFAULT_LEGACY_SCRIPTS))
```

`trd_env` デフォルト **必ず SIMULATE**。引数無しで REAL にしない。

#### 捨てるもの

- `MonitorConfig` の llm_* フィールド参照
- state 書き込み
- monitoring_log への append

#### 完了条件

- [ ] Fake 無しでも関数が import できる
- [ ] live 無し単体では script path の存在チェックを skip 可能

---

### RM-08 — 価格スナップショット

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/agents/market_watcher.py` の **取得系** + `OPEN D_SCRIPTS/quote/get_snapshot.py` |
| 行き先 | `NEW/src/trade_core/broker/quotes.py` |
| WP | WP4 |

#### 持っていくもの

- OpenD `get_snapshot.py --codes ... --json` の呼び方
- レスポンスから `code`, `last`, `prev_close` / `change_pct` を取るパース
- `PriceSnapshot` 相当の dataclass（名前は `Quote`）

#### 捨てるもの（重要）

- ヒステリシス状態機械一式（UP_ALERTED / re-alert / cooldown 周期衝突バグの温床）
- Yahoo VIX を Runtime 必須経路にすること（WP4 では任意/Research 側）

Runtime が必要なのは **last 価格**。アラート高度化は後回し。

#### 受け入れテスト

- FakeBroker で quote マップを返す（本番 OpenD なし）
- パース関数に **fixture JSON**（LEGACY 実行ログから1件正規化）を食わせる

#### `last<=0` ポリシー（NEW 固定）

```text
last <= 0 → Quote.invalid=True
Safety.force 判定は skip
market_flags に snapshot_bad を書く（Runtime）
crash / SystemExit しない
```

---

### RM-09 — 注文発注・結果（Executor → OpenDBroker）

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT + REWRITE toward Port |
| ソース | `LEGACY/agents/executor.py` (`OrderRequest`, `OrderResult`, `Executor.place_order`) |
| 追加 | `OPEN D_SCRIPTS/trade/place_order.py`, `get_orders.py`, `cancel_order.py` |
| 行き先 | `NEW/src/trade_core/broker/opend.py` が `BrokerPort` を実装 |
| WP | WP4–5 |

#### place_order.py の引数（現行 Executor が既に使用）

```text
--code US.XXX
--side BUY|SELL
--quantity N
--price P
--trd-env SIMULATE
--json
```

これを **維持**。NEW の `OpenDBroker.place` が同じ argv を組む。

#### MARKETISH の写像（NEW 仕様・現行に無い重要差分）

| order_style | 実装 |
|-------------|------|
| LIMIT | そのまま limit_price を `--price` に |
| MARKETISH SELL | `price = last * (1 - slip)` 例: slip=0.005。コメントで「SIMの成行代替」 |
| MARKETISH BUY | 原則使わない。使うなら `last * (1+slip)` |

`OrderRequest.price=0` を「market」の意味で送って validation に落とす **現行バグを再現しない**。常に正の price を載せる。

#### 持っていくもの

- subprocess タイムアウト 30s 前後
- returncode != 0 → 失敗結果に stderr 要約
- JSON stdout から order id を抜く部分（現行のパースを読み、テスト用サンプルを固定）

#### 捨てるもの

- state ファイルへの order 記録（Ledger がやる）
- STOP / STOP_LIMIT 経路の Runtime 必須化（SIM 非対応。RM では place できなくてよい）

#### poll

`OpenDGateway` の order status 取得、または `get_orders.py` 経由。  
`BrokerPort.poll_order(broker_order_id)` に集約。

#### エラー型

```python
class TransientBrokerError(Exception): ...  # タイムアウト、接続
class FatalBrokerError(Exception): ...      # 拒否、パラメータ不正
```

drain は Transient → pending 維持、Fatal → rejected。

#### 完了条件

- [ ] FakeBroker で fill E2E（WP5）
- [ ] OpenDBroker が Port を満たす
- [ ] 単体で `price>0` しか place に渡さない assert

---

### RM-10 — OpenDGateway（retry / health）【任意だが推奨】

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/gateway/opend_gateway.py` |
| 行き先 | `NEW/src/trade_core/broker/gateway.py` |
| WP | WP4/8 |

#### 持っていくもの

- `HealthStatus = healthy|degraded|down`
- 連続失敗カウントと閾値（現行: degraded=2, down=5）
- stale cache 思想（portfolio）
- retry backoff（1s/3s 系）

#### 変えるもの

- キャッシュキー・型は NEW の Quote/Position に
- `trading_utils` 直依存 → `cli_support` 経由

#### Runtime との関係

```text
gateway.health == down → 新規 BUY 中止
forced SELL は最良努力で試行し、失敗は anomaly
```

#### 捨てるもの

- TM の NotifyHub 連動の行方不明ステート

---

### RM-11 — RiskGuardian → domain precheck

| 項目 | 内容 |
|------|------|
| 型 | **REWRITE_REF**（ファイル丸コピー非推奨） |
| ソース | `LEGACY/agents/risk_guardian.py`, `LEGACY/models/risk_context.py` |
| 行き先 | `NEW/src/trade_core/domain/safety_rules.py` (+ 必要なら `precheck.py`) |
| WP | WP3 |

#### 仕様として採用する現行チェック（Concept）

| チェック | 現行メソッド | NEW |
|----------|--------------|-----|
| max positions | `_check_max_positions` | BUY のみ、上限 **3**（要件） |
| order size | `_check_order_size` | **BUY のみ** cap。**SELL は常に pass** |
| cash | `_check_cash_available` | BUY のみ |
| concentration | `_check_concentration` | 初期は optional（params） |
| VIX block | `_check_vix` | 初期 optional |
| duplicate pending | `_check_duplicate_pending` | Intent Queue の重複抑制と連携 |
| stop_set | `_check_stop_set` | **SIM では無効化 or 常に pass**（stop注文非対応） |

#### 必ず新規に入れる（現行に無い / 弱い）

```text
- no short (side SELL without position → Deny already kept; BUY short 禁止)
- no leverage / blocklist symbols
- env must be SIMULATE
- forced_drawdown path does not go through LLM
- sizing: one_trade_cap 5% with hard_dd 10% (playbook WP3)
```

#### コピーしてはいけないピットフォール

2026-07-09 修正済みでも、移植者が旧版を取ると再発する:

```python
# BAD: SELL にも max_order_amount
def _check_order_size(self, order_amount):
    if order_amount > max: deny

# GOOD
def _check_order_size(self, order_amount, side):
    if side.upper() == "SELL":
        return pass
    ...
```

#### RiskContext

現行 dataclass フィールドを参考に NEW の precheck 入力を定義。  
**`models.risk_context` をパッケージ依存で import しない**（LEGACY パス依存になる）。

#### 完了条件

- [ ] WP3 テスト表 S1–S7 green
- [ ] SELL notional 巨大でも order_size で落ちない

---

### RM-12 — heartbeat / health

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/trading_health_check.py`: `write_heartbeat`, `check_health`, lockfile |
| 行き先 | `NEW/src/trade_core/runtime/heartbeat.py` + optional `jobs/health_check.py` |
| WP | WP5 |

#### 持っていくもの

- heartbeat JSON: `timestamp`, `cycle`, `pid`
- stale 判定（閾値は config、例: 2 * cycle_sec）
- lockfile で二重起動防止

#### 変えるもの

| 旧 | 新 |
|----|-----|
| `.state/trading_manager_heartbeat.json` | `.state/runtime_heartbeat.json` or `runtime_state` テーブル |
| trading_manager プロセス名 | `trade-runtime` / 設定 |

#### 完了条件

- [ ] `runtime once` 後に heartbeat が更新される
- [ ] 二重起動が拒否または検出される

---

### RM-13 — Watchlist → Universe

| 項目 | 内容 |
|------|------|
| 型 | REWRITE_REF |
| ソース | `LEGACY/watchlist_manager.py` API 思想 |
| 行き先 | Ledger `universe` テーブル + `trade-core universe ...` CLI |
| WP | WP2 スキーマ / WP6 操作 |

#### 持っていく概念のみ

```text
add / remove / list
protected フラグ
max_symbols
code 形式 US.XXX
```

#### 捨てるもの

- **JSON ファイルを正本にすること**（`watchlist.json` は移行期の import 元にのみ）
- LLM が Python ワンライナーで直接ファイルを書く運用

#### 初期データ移行（手動1回用レシピ）

```bash
# LEGACY watchlist.json を読み、NEW に投入するワンショットを WP2 で用意してよい
python -m trade_core.tools.import_legacy_watchlist \
  --from LEGACY/.state/watchlist.json
```

CABRS/GTLB/FIG/NVDA は protected=true のまま寄せてよい。

#### 完了条件

- [ ] DB に universe 行がある
- [ ] Runtime の quote 対象が universe ∪ open_positions

---

### RM-14 — unlock_real_trading（隔離）

| 項目 | 内容 |
|------|------|
| 型 | COPY_EDIT |
| ソース | `LEGACY/unlock_real_trading.py` |
| 行き先 | `NEW/tools/unlock_real_trading.py`（パッケージの default path に載せない） |
| WP | フェーズ1では **配線しない** |

#### ルール

- Runtime / CLI の通常パスから **呼ばない**
- README に「フェーズ1禁止」
- パスワードを repo に書かない（現行同様空文字）

---

### RM-15 — feedback_integrator のガード

| 項目 | 内容 |
|------|------|
| 型 | EXTRACT |
| ソース | `LEGACY/utils/feedback_integrator.py` |
| 行き先 | `NEW/src/trade_core/improve/apply.py` など |
| WP | WP7 |

#### 持っていくもの

- `CONFIG_GUARDRAILS` 思想（キーごとの min/max）
- prompt diff 上限の発想（`PROMPT_DIFF_LIMIT`）
- backup `.bak` + rollback
- parse 失敗で raise

#### 必ず変えるもの

| 旧 keys | NEW |
|---------|-----|
| risk.max_positions 1–5 | **固定上限3を dangerous 緩和扱い**にもできる |
| risk.max_daily_loss... | 要件で日次上限なし → guard キーを NEW config に合わせて削減 |
| 適用先 config.json | default.yaml + DB params |

#### dangerous 自動禁止（要件）

```text
リスク上限緩和 / short / lev / REAL / 資金規模拡大
→ apply_status=awaiting_human のみ。auto apply 禁止
```

#### 捨てるもの

- 現行 prompts パス直書き換えの全面自動（必要なら差分制限付きで再導入）

---

## 3. SKIP リスト（誤移植防止）

| パス | 理由 |
|------|------|
| `trading_manager.py` | 一体型・LLM常駐・断絶の本体 |
| `agents/opportunity_engine.py` | 常駐 LLM spawn |
| `desk/llm_client.py` / `context_builder.py` | Runtime 契約と不一致。context は NEW CLI で再定義 |
| `update_strategy_state.py` / `update_intention.py` | Intent Queue で置換 |
| `.state/YYYY-MM-DD.json` 読み書き | 廃止 |
| `prompts/realtime-opportunity.md` 等の現行文面 | 契約が intents JSON に変わる |
| `place_stop_order.py` を Runtime 必須化 | SIM 非対応 |
| 現行 `journal` スキーマ丸ごと | Intent モデルと不一致 |

読んでよいが、import してはいけない。

---

## 4. WP との结び方（実装AIの作業順）

### WP0

- [ ] RM-03 logging 配置
- [ ] OpenD scripts を **path 参照** と README に断言（本ドキュメント 0.4）
- [ ] RM-06 スクリプトを `jobs/` に置く（実行は後で可）

### WP1

- [ ] RM-01 EXTRACT + `current_trade_date`
- [ ] RM-02 holidays copy
- [ ] テスト green

### WP2

- [ ] RM-04 migration runner
- [ ] **新規** schema `001`（現行 journal SQL はコピーしない）
- [ ] RM-13 tables + optional import tool

### WP3

- [ ] RM-11 を **リライト実装**（ファイルコピーしないことを推奨）
- [ ] テスト S1–S7

### WP4

- [ ] RM-07 cli_support
- [ ] RM-08 quotes
- [ ] Port + Fake + RM-09 OpenDBroker 骨格
- [ ] (optional) RM-10 gateway

### WP5

- [ ] Runtime 新規（移植ではない）が RM-09/07/08 を呼ぶ
- [ ] RM-12 heartbeat
- [ ] R1–R9 green

### WP7

- [ ] RM-05 slack dry_run default
- [ ] RM-15 improve guards
- [ ] dangerous 自動適用禁止テスト

### WP8

- [ ] RM-06 実起動
- [ ] OPEND_SCRIPTS_DIR 可視
- [ ] 旧 TM 停止確認

---

## 5. 具体的な「最初の30分」手كول

実装AIが迷ったら、まずこれだけ:

```bash
export LEGACY=~/.hermes/scripts/trading
export NEW=~/.hermes/scripts/trade-core
export OPEND_SCRIPTS_DIR=$LEGACY/opend-skills/skills/futuapi/scripts

# 1) holidays + scripts
cp $LEGACY/us_market_holidays.json $NEW/config/
cp $LEGACY/opend-start.sh $LEGACY/opend-stop.sh $NEW/jobs/
chmod +x $NEW/jobs/opend-*.sh

# 2) logging
mkdir -p $NEW/src/trade_core/util
cp $LEGACY/utils/log_config.py $NEW/src/trade_core/util/log_config.py
# 手動: LOG_FILE を trade_core.log に置換

# 3) 以降は CP せず EXTRACT — timebase を新規作成し
#    session_window を state_io.py から転記 + current_trade_date を追加
```

---

## 6. 検証用チートシート

| 確認 | コマンド |
|------|----------|
| OpenD scripts 可視 | `ls $OPEND_SCRIPTS_DIR/trade/place_order.py` |
| 禁忌 import | `rg -n "trading_manager|opportunity_engine|load_state" src/trade_core` → 0 hits 目標 |
| SELL size | `pytest -q -k order_size` |
| trade_date | `pytest -q tests/test_timebase.py` |
| Fake fill | `pytest -q -k runtime` |

---

## 7. ドキュメント間リンク

| ドキュメント | 役割 |
|--------------|------|
| 00 requirements | 何が合格か |
| 01 minimal design | なぜ Intent Queue か |
| 02 architecture | P/A/R/X 概観・方式 |
| 03 implementation | WP 作業と DoD |
| **04 本ファイル** | **既存ファイル単位の移植レシピ** |

矛盾時: 00 > 01 > 02方式D* > 03 DoD > 04 のソースパス詳細。  
04 のソース行が古くなっても、**禁止事項と型（COPY_EDIT等）は有効**。行番号は目安。

---

## 8. 変更履歴

| ver | date | note |
|-----|------|------|
| 0.1 | 2026-07-09 | 初版。LEGACY 関数一覧に基づく RM-01–15 + SKIP |
