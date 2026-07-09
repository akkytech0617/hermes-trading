# trade-core documentation

実装・設計の正本はこのディレクトリです（設計議論の写しを含む）。

## 必読順（実装AI向け）

| Order | File | Content |
|------:|------|---------|
| 0 | [00-requirements.md](00-requirements.md) | 要件定義 v0.3 |
| 1 | [01-minimal-design.md](01-minimal-design.md) | 最小設計図 |
| 2 | [02-architecture-decisions-and-detailed-design.md](02-architecture-decisions-and-detailed-design.md) | 方式決定・流用・詳細設計 |
| 3 | [03-implementation-playbook.md](03-implementation-playbook.md) | **実装手順書（WP0–8）** ← 実装はこれに従う |
| 4 | [04-reuse-migration-playbook.md](04-reuse-migration-playbook.md) | **既存部品の移植レシピ（RM-01–15）** ← 流用時は必読 |

## 参考

| File | Content |
|------|---------|
| [background-feedback-loop-review-legacy-system.md](background-feedback-loop-review-legacy-system.md) | 旧システムのフィードバックループ断絶レビュー（背景） |
| [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) | WP進捗 |
| [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md) | 実装中の未決 |

## 原本との関係

初回コピー元: `~/.hermes/plans/2026-07-09-*.md`  
以降はこのリポジトリの `docs/` を編集してよい。plans 側は履歴用に残っている場合がある。

## 旧システム

部品カタログ（改変しないのが原則）:
`~/.hermes/scripts/trading/`
