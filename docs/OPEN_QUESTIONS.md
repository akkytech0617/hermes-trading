# Open questions

Record design conflicts discovered during implementation without silently overriding D1–D10.

## OQ-1: 5% リスクキャップ（one_trade_cap）の執行箇所が未配線

- 発見: 2026-07-10 ドキュメント/実装レビュー
- 設計 C4 / D10 は「1トレードリスク 5% は Safety が常時 enforce（LLM 外）」と規定。
- 現状（WP3 時点）: `domain/sizing.py::max_qty_for_buy` は純関数として存在するのみで
  **呼び出し元がない**。`precheck_intent` にサイズチェックはなく、
  WP6 の intents write 検証仕様（03 §WP6）にも size cap の再フィルタは規定されていない。
- リスク: 配線を忘れると「キャップは LLM の自制任せ」となり、旧システムと同型の穴になる。
- 対応方針（要決定）: WP5 の drain precheck または WP6 の intents write 検証で
  BUY qty を `max_qty_for_buy` により clamp/deny する。実装した WP の DoD に含めること。
- ステータス: **CLOSED**（WP5 drain-time clamp + WP6 write-time clamp 両方実装済み）
  BUY 数量は Intent 保存時（WP6 `intents write`）と発注直前（WP5 drain）の
  両方で `max_qty_for_buy` へクランプする。WP6 write-time clamp は
  `account_snapshot` が無い場合 fail-open（クランプを skip、最終防御は WP5 drain-time）。
  DATA_CONTRACT の BUY Clamp Contract 参照。

## OQ-2: ブローカーポジション ⇔ Ledger の初期 reconcile が未解決

- 発見: 2026-07-10 ドキュメント/実装レビュー
- 設計 02 C13-4 で「旧ポジション NVDA 等の初期 reconcile / クリーン」が
  未決のまま残置。WP5 の必須テスト R1–R9 にも reconcile は含まれない。
- リスク: moomoo SIM 口座は旧システム（trading_manager）と共有されるため、
  初期状態のズレを放置すると WP8（実SIM接続）初日に positions 突合と
  act_ok 判定が汚染される。
- 対応方針（要決定）: WP8 の前提チェックとして
  「起動時 reconcile（ブローカー positions → Ledger 取込 or 差分 anomaly）」と
  旧ポジションの手動クリーン手順を RUNBOOK に定義する。
- ステータス: **CLOSED**（WP8 で解決）
  WP8 で `trade-core reconcile check` CLI を追加。Runtime 起動前に
  broker positions と ledger positions を比較し、差異を drift として記録。
  drift がある銘柄の新規 BUY は reconcile gate でブロックされる。
  差異を推測で自動補完しない。初期クリーン手順は RUNBOOK に記載。
  DATA_CONTRACT の Reconcile Drift Contract 参照。

## OQ-3: 禁止銘柄の判定元と保守責任

- 発見: 2026-07-10 WP3ユーザーレビュー
- 現状: 広域ETF・レバレッジETFを手動のblocklistで管理している。
  `config/default.yaml` と `config/symbols_blocklist.yaml` に定義が重複し、
  内容にも差がある。
- リスク: 商品の追加・変更への追随が人手に依存し、禁止ルールが形骸化する。
- 対応方針（MINIMUM_INTERPRETATION: CLOSED at WP4）:
  - **正**は `config/symbols_blocklist.yaml`（広域ETF + レバレッジETF）。
    `trade_core.config.load_blocklist()` API を唯一の正とする。
  - `config/default.yaml` の `universe.block_broad_etfs` /
    `block_leverage_etfs` は本決定で informational とし、実体は
    `symbols_blocklist.yaml` に統一する（重複値の更新は yml を正として編集）。
  - Broker 層は blocklist を再判定しない（Safety precheck が WP5 の drain で
    先に拒否する、Defense-in-depth）。
  - 自動判定 / allowlist / 外部メタ依存は本プロジェクトの現行スコープ外。
  - 将来着手時は OPEN_QUESTIONS に再度起票する。
- ステータス: **CLOSED**（WP4 着手時に MINIMUM_INTERPRETATION としてクローズ）。
  yml 保守責任は引き続き人手運用（保守時は `symbols_blocklist.yaml` を更新）。

## OQ-4: universe.protected の意味と要否

- 発見: 2026-07-10 WP3ユーザーレビュー
- 現状: 旧watchlistの自動削除防止を想定した`protected`列があるが、
  新要件では市場環境調査と保有銘柄調査を分離する。
- リスク: 用途が曖昧なまま残すと、universeの更新や調査対象選定を不必要に複雑化する。
- 要決定: `protected`を廃止するか、保有状況とは独立した明確な保護要件を定義するか。
- ステータス: **OPEN**（universe更新処理の実装前に決定）

## OQ-5: REAL運用時のアンロック契約

- 発見: 2026-07-10 WP3ユーザーレビュー
- 現状: フェーズ1はSIMULATE専用で、REALは設定とCLIフラグの二重ロックを要求する。
  CLI側の`--unlock-real`はまだ未実装。
- リスク: 将来、常駐プロセスの再起動ごとに手動操作を要求すると運用負荷が高い。
  一方、恒久的なREAL既定化は誤発注リスクを高める。
- 要決定: REAL着手時に、明示的な承認の有効期間、再起動時の扱い、監査記録、
  自動失効条件を含む運用契約を定義する。
- ステータス: **OPEN（Phase 3 へ延期）** — 承認済み計画 WP9 で REAL trading lock を
  維持し、OQ-5 は Phase 3 の REAL 設計開始時に決定する。

## OQ-6: セッション時刻を設定値にするか

- 発見: 2026-07-10 WP3ユーザーレビュー
- 現状: コアセッションはJST 21:00〜翌06:00として`timebase.py`に固定されている。
- リスク: 運用都合で監視時間を変える場合、コード変更が必要になる。
  一方、trade_date契約まで任意設定にすると日次データの意味が変わる。
- 要決定: セッション時刻を運用設定にするか、データ契約として固定し、
  監視スケジュールだけを別設定にするか。
- ステータス: **CLOSED**（WP8 で解決）
  セッション時刻（trade_date 契約）は `timebase.py` のデータ契約として固定。
  監視スケジュールは `jobs/crontab.txt` に分離。
  `runtime-start.sh` / `runtime-stop.sh` が PID ファイルで Runtime の
  ライフサイクルを管理し、cron がスケジュール通りに起動・停止する。
  config には `broker.market: US` のみ追加し、スケジュール時刻は
  cron 側で管理する（trade_date 契約への影響なし）。

## OQ-7: DB接続と管理操作の責務境界

- 発見: 2026-07-10 WP3ユーザーレビュー
- 現状: `get_connection()`が通常接続とmigration適用を兼ね、
  `LedgerRepository.conn`からRepository APIを迂回したSQL実行も可能。
- リスク: Runtime処理と初期化・保守処理の境界、および
  「Ledger Repositoryが唯一の窓口」という契約が曖昧になる。
- 要決定: migrationを明示的な管理操作に限定するか、起動時自動適用を維持するか。
  raw connectionを公開APIとして残すか。
- ステータス: **CLOSED**（承認済み計画 WP5 で解決）
  cron が Runtime を開始・停止し、Runtime は SIGTERM 受信時に実行中 cycle を終えて
  終了する。`pause` / `resume` は廃止。Ledger 更新は Repository API のみに限定する。
  migration は明示的な管理操作とし、Runtime 接続時の自動適用と保守操作の責務を分離する。
