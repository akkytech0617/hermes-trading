# trade-core 既存流用・移植プレイブック（スリム版）

最終更新: 2026-07-24

## 概要

RM-01–RM-04, RM-06–RM-09, RM-11–RM-12, RM-15 は実行済みです。実行済みレシピの全文は凍結履歴 [`history/04-reuse-migration-playbook.md`](history/04-reuse-migration-playbook.md) を参照。

本書は未実行レシピのみを記載します:

- **RM-05** — SlackNotifier（Slack通知実装時）
- **RM-10** — OpenDGateway（ブローカー堅牢化時）
- **RM-13** — Watchlist → Universe（旧watchlist一括取込が必要な場合のみ）
- **RM-14** — unlock_real_trading（Phase 3 REAL着手時, OQ-5）

共通ルール・パス略記・移植の型・禁止事項は [`history/04-reuse-migration-playbook.md`](history/04-reuse-migration-playbook.md) §0 を参照。

---

## 部品別レシピ（未実行）

---

### RM-05 — SlackNotifier

> **いつ必要になるか:** Slack通知実装時（WP8.5 で Slack 配信を相乗りする際に参照）。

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

### RM-10 — OpenDGateway（retry / health）【任意だが推奨】

> **いつ必要になるか:** ブローカー堅牢化時（gateway health 連動で新規 BUY 中止などを本格運用する場合）。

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

### RM-13 — Watchlist → Universe

> **いつ必要になるか:** 旧watchlist一括取込が必要な場合のみ（通常は `trade-core universe add` で個別登録）。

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

> **いつ必要になるか:** Phase 3 REAL着手時（OQ-5 解決後。フェーズ1では配線しない）。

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
