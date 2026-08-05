# 稼働切替 (Cutover) プロンプト

本プロンプトは Hermes Agent が **対話セッション** で実行する。
cron セッションからは `hermes cron create` がブロックされるため、必ず対話セッションで行うこと。

## 目的と前提チェック

目的: 旧 trading_manager 系の Hermes cron job (trd:*) を停止し、trade-core の
4 ジョブ (tc:research / tc:policy / tc:measure / tc:improve) とシステム crontab
(OpenD + Runtime lifecycle) へ切替える。

前提:
1. **対話セッションであること** (cron セッションでは job 作成不可)。
2. Hermes gateway が稼働中:
   ```bash
   hermes cron status
   ```
   期待出力: scheduler 実行中 (running)。
3. 旧 `trading_manager` プロセスが停止済み:
   ```bash
   pgrep -af trading_manager || echo "OK: legacy TM not running"
   ```
   起動中の場合はユーザーに停止を依頼してから再開すること。
4. テスト green は任意 (推奨):
   ```bash
   ~/.hermes/hermes-agent/venv/bin/python -m pytest -q -m "not live"
   ```
5. **取引環境は SIMULATE のみ**。本手順のどこでも REAL 判定・注文を出さない。

**重要**: 本手順は SIMULATE 環境への切替である。各ステップの実行後、結果を
ユーザーに報告し、承認を得てから次のステップへ進むこと。勝手に全ステップを
連続実行しないこと。

---

## Step 1: 旧 trd:* cron job の pause

対象 7 件 (ops:droid-update は trade 無関係のため **pause しない**):
`trd:strategy`, `trd:strategy-senjo`, `trd:wrapup`, `trd:startup`, `trd:shutdown`,
`trd:journal-maint-weekly`, `trd:weekly-review`。

まず現状を確認:
```bash
hermes cron list
```
上記 7 件がすべて `[active]` であることを確認し、名前と ID を控える。

1 件ずつ pause (名前で指定可能、大文字小文字は区別しない):
```bash
hermes cron pause trd:strategy
hermes cron pause trd:strategy-senjo
hermes cron pause trd:wrapup
hermes cron pause trd:startup
hermes cron pause trd:shutdown
hermes cron pause trd:journal-maint-weekly
hermes cron pause trd:weekly-review
```

検証:
```bash
hermes cron list
```
期待: 上記 7 件が `[paused]` になり、`ops:droid-update` は `[active]` のまま。
ops:droid-update を pause してしまった場合はただちに `hermes cron resume ops:droid-update` で戻すこと。

結果をユーザーに報告してから Step 2 へ。

---

## Step 2: tc:* cron job の作成

6 ジョブを作成する。workdir は trade-core リポジトリ、deliver は trading Slack チャンネル。

検証済みの `hermes cron create` フラグ (本環境で `--help` 確認済み):
`<schedule> <prompt> --name NAME --deliver TARGET --workdir DIR`
(`--skill / --script / --no-agent / --repeat` も存在するが本ジョブでは未使用)。

**注意 (model pinning)**: `hermes cron create / edit` には model/provider 指定
フラグが存在しない (legacy trd:* は jobs.json の `model=grok-4.3 / provider=xai-oauth`
で pin されているが CLI 経由では設定できない)。tc:* は既定の Hermes model で動作する。
grok-4.3 / xai-oauth への pin が必要な場合は作成後に `~/.hermes/cron/jobs.json` の
該当 job 行の `model` / `provider` を手動編集し gateway 再起動で反映する (任意・Phase 1 では既定 model で十分)。

### tc:research (月-金 21:45 JST)
```bash
hermes cron create "45 21 * * 1-5" \
  "jobs/research_prompt.md と jobs/slack_report_format.md を読み、その手順に厳密に従って実行せよ。出力は日本語。最終応答は Slack にそのまま投稿されるため、slack_report_format.md の契約 (結論ファーストの自然な文章で事実・判断・根拠を因果でつなぐ、内部用語は日本語に翻訳、ラベル・章立て禁止) を厳守し、出力直前にセルフチェックを実施せよ。" \
  --name tc:research \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```

### tc:policy (月-金 22:00 JST, PRE 暫定判断)
```bash
hermes cron create "0 22 * * 1-5" \
  "jobs/policy_prompt.md と jobs/slack_report_format.md を読み、その手順に厳密に従って実行せよ。出力は日本語。最終応答は Slack にそのまま投稿されるため、slack_report_format.md の契約 (結論ファーストの自然な文章で事実・判断・根拠を因果でつなぐ、内部用語は日本語に翻訳、ラベル・章立て禁止) を厳守し、出力直前にセルフチェックを実施せよ。" \
  --name tc:policy \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```

### tc:policy2 (月-金 23:30 JST, RTH 確定判断)
```bash
hermes cron create "30 23 * * 1-5" \
  "jobs/policy2_prompt.md と jobs/slack_report_format.md を読み、その手順に厳密に従って実行せよ。出力は日本語。最終応答は Slack にそのまま投稿されるため、slack_report_format.md の契約 (結論ファーストの自然な文章で事実・判断・根拠を因果でつなぐ、内部用語は日本語に翻訳、ラベル・章立て禁止) を厳守し、出力直前にセルフチェックを実施せよ。" \
  --name tc:policy2 \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```
※EDT (夏時間) 基準。RTH 開始 (22:30 JST) の 60 分後。
EST (冬時間) は RTH 開始が 23:30 JST なので 00:30 JST に調整すること。

### tc:intraday (火-土 00:00/01:00/02:00/03:00 JST, RTH 中モニタリング)
```bash
hermes cron create "0 0,1,2,3 * * 2-6" \
  "jobs/intraday_prompt.md と jobs/slack_report_format.md を読み、その手順に厳密に従って実行せよ。出力は日本語。最終応答は Slack にそのまま投稿されるため、slack_report_format.md の契約 (結論ファーストの自然な文章で事実・判断・根拠を因果でつなぐ、内部用語は日本語に翻訳、ラベル・章立て禁止) を厳守し、出力直前にセルフチェックを実施せよ。" \
  --name tc:intraday \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```
※異常時のみ Slack 投稿 (平時は空出力で無通知)。EST (冬時間) は時刻を +1h 調整。

### tc:measure (火-土 05:30 JST)
```bash
hermes cron create "30 5 * * 2-6" \
  "jobs/measure_prompt.md と jobs/slack_report_format.md を読み、その手順に厳密に従って実行せよ。出力は日本語。最終応答は Slack にそのまま投稿されるため、slack_report_format.md の契約 (結論ファーストの自然な文章で事実・判断・根拠を因果でつなぐ、内部用語は日本語に翻訳、ラベル・章立て禁止) を厳守し、出力直前にセルフチェックを実施せよ。" \
  --name tc:measure \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```
※朝ジョブは火-土 (セッションが日付をまたぐため、月曜夜→火曜朝、…金曜夜→土曜朝)。

### tc:improve (火-土 05:40 JST)
```bash
hermes cron create "40 5 * * 2-6" \
  "jobs/improve_prompt.md と jobs/slack_report_format.md を読み、その手順に厳密に従って実行せよ。出力は日本語。最終応答は Slack にそのまま投稿されるため、slack_report_format.md の契約 (結論ファーストの自然な文章で事実・判断・根拠を因果でつなぐ、内部用語は日本語に翻訳、ラベル・章立て禁止) を厳守し、出力直前にセルフチェックを実施せよ。" \
  --name tc:improve \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```

検証:
```bash
hermes cron list
```
期待: tc:research / tc:policy / tc:policy2 / tc:intraday / tc:measure / tc:improve が 6 件すべて `[active]` で、
schedule / deliver / workdir が上記どおり。Next run 時刻が妥当 (JST) であること。

結果をユーザーに報告してから Step 3 へ。

---

## Step 3: tc:startup / tc:shutdown no_agent script ジョブの作成

> **⚠️ 設計変更 (2026-07-29)**: trade-core の全ジョブは Hermes cron で一元管理する。
> **Linux crontab は使用しない。** 旧設計では startup.sh / runtime-stop.sh / opend-stop.sh を
> system crontab に登録していたが、以下の問題のため Hermes cron の `no_agent` script ジョブに移行した:
> 1. `startup.sh` 内の `daily_thread.py` が `hermes` CLI を呼ぶが、Linux cron の PATH に `hermes` がなく `FileNotFoundError` で失敗
> 2. Linux cron と Hermes cron の混用が運用上まぎらわしい
> 3. 旧 `trd:*` システムでも startup/shutdown は Hermes cron の `no_agent` script ジョブで運用していた

### tc:startup (月-金 21:30 JST)

```bash
hermes cron create "30 21 * * 1-5" \
  --name tc:startup \
  --script trade-core/jobs/startup.sh \
  --no-agent \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```

startup.sh は以下を順次実行する:
1. `daily_thread.py` — Slackスレッド作成・tc:*ジョブのdeliver更新・祝日判定（祝日の場合 exit 2 で停止）
2. `opend-start.sh` — OpenD Docker コンテナ起動
3. `sleep 60` — OpenD 初期化待ち
4. `runtime-start.sh` — trade-core Runtime 起動

### tc:shutdown (火-土 06:05 JST)

```bash
hermes cron create "5 6 * * 2-6" \
  --name tc:shutdown \
  --script trade-core/jobs/shutdown.sh \
  --no-agent \
  --workdir /home/opc/.hermes/scripts/trade-core \
  --deliver slack:C0B4R1V8ZSP
```

shutdown.sh は以下を順次実行する:
1. `runtime-stop.sh` — Runtime に graceful SIGTERM（30s timeout → SIGKILL）
2. `opend-stop.sh` — OpenD Docker コンテナ停止

### Linux crontab のクリア

> **⚠️ 重要**: Linux crontab に trade-core 関連エントリが残っている場合は削除する。
> crontab.txt は環境変数定義のみ保持し、cron 行を含まない。

現状確認:
```bash
crontab -l
```

もし startup.sh / runtime-stop.sh / opend-stop.sh / opend-start.sh / runtime-start.sh の
エントリが残っている場合、それらを削除して空にする:
```bash
crontab -l | grep -v -E 'startup\.sh|shutdown\.sh|opend-(start|stop)\.sh|runtime-(start|stop)\.sh' | crontab -
crontab -l   # 確認: trade-core 関連エントリが残っていないこと
```

検証:
```bash
hermes cron list
```
期待: `tc:startup` / `tc:shutdown` が `[active]`。

結果をユーザーに報告してから Step 4 へ。

---

## Step 4: OpenD 起動・reconcile・初期シード投入

### 4a. OpenD 起動
```bash
/home/opc/.hermes/scripts/trade-core/jobs/opend-start.sh
ss -tlnp | grep 11111
```
期待: port 11111 で listen (curl は禁止)。

### 4b. Ledger 初期化と reconcile check
```bash
trade-core ledger init
trade-core reconcile check
```
期待: drift_count 0 (drift がある場合は Runtime 起動後に BUY gate でブロックされる。
旧システムのポジションが残っている場合はユーザーに確認し手動クリーン)。

### 4c. 初期シード投入 (one-time)
```bash
# policy 初期シード
trade-core policy upsert --file config/seed/initial_policy.json
# universe 初期シード (セクター ETF + 大型株)
trade-core universe add --kind sector_etf XLK XLF XLE XLV XLI
trade-core universe add --kind stock AAPL MSFT NVDA AMZN GOOGL
```

### 4d. 投入確認
```bash
trade-core policy list
trade-core universe list
trade-core context policy --trade-date AUTO
```
期待:
- `policy list` で `p1` version `1` が `active`
- `universe list` で 10 銘柄が `active`
- `context policy` で `active_policies` / `open_slots` が表示される

※`context policy` がセッション外 (06:00-21:00 JST) で None になる場合は
`--trade-date YYYY-MM-DD` で明示指定すること。

結果をユーザーに報告してから Step 5 へ。

---

## Step 5: 初日検証

最初のセッション (月-金 21:00-06:00) 終了後に以下を確認する。

### 5a. システム状態
```bash
trade-core status
```
期待: open_positions / pending_intents / last_heartbeat が参照可能。

### 5b. loop_runs 確認
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT trade_date, research_ok, decide_ok, act_ok, measure_ok, improve_ok, completed
   FROM loop_runs ORDER BY trade_date DESC LIMIT 5;"
```
期待: 当日行の 5 step が順に 1 になり、`completed=1` になること。

### 5c. Slack 配信確認
tc:research / tc:policy / tc:policy2 / tc:intraday / tc:measure / tc:improve の最終応答が Slack
チャンネル C0B4R1V8ZSP に配信されていること。tc:intraday は異常時のみ投稿される
(平時は無通知)。measure/improve の応答には異常レポート (異常なしあり) が含まれること。

### 5d. policy2 / intraday 動作確認
- tc:policy2 が 23:30 に実行され、intents または hold_decisions が記録されていること。
  tc:policy (22:00) は HOLD のみ (intents 0)、tc:policy2 が実際の取引判断を行う。
- tc:intraday が 00:00-03:00 に実行され、異常なしの場合は Slack に投稿されないこと。
  異常があった場合は observation + intents が記録されること。

### 5e. フェーズ1合格判定
```bash
sqlite3 ~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  "SELECT COUNT(*) FROM loop_runs WHERE completed=1;"
```
期待: `>= 3` (3 営業日分の完了 loop が蓄積された時点で合格)。
初日の時点では 1 でも正常。3 営業日経過後に `>= 3` であることを確認する。

結果をユーザーに報告する。合格するまで日々 5a-5e を監視すること。

---

## Step 6: ロールバック手順

切替に重大な問題が発生した場合のみ実行する。ユーザーの明示的な指示によること。
### 6a. tc:* job の削除

```bash
hermes cron remove tc:research
hermes cron remove tc:policy
hermes cron remove tc:policy2
hermes cron remove tc:intraday
hermes cron remove tc:measure
hermes cron remove tc:improve
hermes cron remove tc:startup
hermes cron remove tc:shutdown
```

### 6b. 旧 trd:* job の resume
```bash
hermes cron resume trd:strategy
hermes cron resume trd:strategy-senjo
hermes cron resume trd:wrapup
hermes cron resume trd:startup
hermes cron resume trd:shutdown
hermes cron resume trd:journal-maint-weekly
hermes cron resume trd:weekly-review
```
検証: `hermes cron list` で 7 件が `[active]` に戻ること。
### 6c. Linux crontab 確認 (不要エントリがあれば除去)

> 2026-07-29 の設計変更で Linux crontab は使用しない。念のため確認のみ。

```bash
crontab -l | grep -E 'startup\.sh|shutdown\.sh|opend-(start|stop)\.sh|runtime-(start|stop)\.sh'
# 上記で何も出力されなければ OK。残っている場合は削除。
```

### 6d. Runtime / OpenD 停止
```bash
/home/opc/.hermes/scripts/trade-core/jobs/runtime-stop.sh
/home/opc/.hermes/scripts/trade-core/jobs/opend-stop.sh
```

ロールバック完了をユーザーに報告すること。

---

## 禁止事項
- cron セッションでの本手順実行 (`hermes cron create` がブロックされる)
- **Linux crontab への trade-core エントリ登録** (2026-07-29 設計変更により禁止。全ジョブは Hermes cron のみ)
- `crontab jobs/crontab.txt` による既存 crontab の上書き
- ops:droid-update の pause / remove
- REAL 環境への切替・REAL 注文 (Phase 1 では SIMULATE のみ)
- 各ステップの結果を報告せず次ステップへ進めること
