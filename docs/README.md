# trade-core documentation

実装・設計の正本はこのディレクトリです。現行仕様（living docs）と凍結履歴（history）に分離されています。

## 必読順（現行仕様・実装AI向け）

| Order | File | Content |
|------:|------|---------|
| 0 | [DATA_CONTRACT.md](DATA_CONTRACT.md) | データ契約・スキーマ・JSON 仕様（正本） |
| 1 | [RUNBOOK.md](RUNBOOK.md) | 運用手順・CLI リファレンス・障害対応 |
| 2 | [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) | WP 進捗 |
| 3 | [03-implementation-playbook.md](03-implementation-playbook.md) | 実装手順書（スリム版: WP8.5 進行中 + WP9 未実行） |
| 4 | [04-reuse-migration-playbook.md](04-reuse-migration-playbook.md) | 移植レシピ（スリム版: 未実行 RM-05/10/13/14 のみ） |
| 5 | [ADR.md](ADR.md) | 方式決定記録 |
| 6 | [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md) | 実装中の未決・解決履歴 |

## History（凍結された設計履歴）

以下の文書は `history/` に凍結済みです。設計経緯の参照用にのみ使用し、現行仕様の判断基準にはしないでください。

| File | Content |
|------|---------|
| [history/00-requirements.md](history/00-requirements.md) | 要件定義 v0.3（凍結） |
| [history/01-minimal-design.md](history/01-minimal-design.md) | 最小設計図 v0.1（凍結） |
| [history/02-architecture-decisions-and-detailed-design.md](history/02-architecture-decisions-and-detailed-design.md) | 方式決定・流用整理・詳細設計 v0.1（凍結） |
| [history/03-implementation-playbook.md](history/03-implementation-playbook.md) | 実装手順書全文 WP0–WP9（凍結、実行済み手順の全文はここを参照） |
| [history/04-reuse-migration-playbook.md](history/04-reuse-migration-playbook.md) | 流用・移植プレイブック全文 RM-01–RM-15（凍結、実行済みレシピの全文はここを参照） |
| [history/background-feedback-loop-review-legacy-system.md](history/background-feedback-loop-review-legacy-system.md) | 旧システムフィードバックループ断絶レビュー（凍結） |
| [history/review_comment/](history/review_comment/) | 7/10 ユーザーレビュー・リポジトリレビュー（凍結） |

## 旧システム

部品カタログ（改変しないのが原則）:
`~/.hermes/scripts/trading/`
