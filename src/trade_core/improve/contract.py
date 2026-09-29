"""Improve contract: safe strategy update apply/rollback + proposal analyzer。

WP7 で導入される Measure/Improve ループの核となる層。危険な改善 (dangerous)
は apply_safe_improvement で拒否し awaiting_human 状態のまま保持する。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from trade_core.domain.symbols import normalize_symbol
from trade_core.ledger.repository import (
    ApplyImproveStatus,
    LedgerRepository,
)


def classify_improvement_change(
    changes: dict[str, Any] | None,
) -> str:
    """LedgerRepository.classify_improvement_change への薄いラッパ。"""
    return LedgerRepository.classify_improvement_change(changes or {})


@dataclass
class ImprovementProposal:
    """propose_improvement() の戻り値。apply_id は improvements 行の id。"""

    improvement_id: int
    change_class: str
    trade_date: str
    summary: str
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)


@dataclass
class ApplyOutcome:
    improvement_id: int
    change_class: str
    status: ApplyImproveStatus
    notes: str = ""


def propose_improvement(
    repo: LedgerRepository,
    trade_date: str,
    *,
    changes: dict[str, Any] | None = None,
    analysis: str = "",
    rule_predicates: list[Any] | None = None,
) -> ImprovementProposal | None:
    """changes dict と active policy から提案を作る。

    1. ルール predicates が指定されていれば先頭から評価しマッチで decision。
    2. 指定なしなら ``classify_improvement_change`` で safe / dangerous を判定。
    3. dangerous は apply_status='awaiting_human' で improvements に保存、
       その id の ImprovementProposal を返す（自動適用はしない）。
    4. safe は apply_status='pending' で保存し、呼び出し側が apply_improvement を
       呼ぶ必要がある。

    戻り値: 必ず ImprovementProposal。changes が None または no-op の
    場合は no_change=1 で apply_status='applied' の行を作成し、None を返す
    代わりに Proposal を返す（呼び出し側で運用上の "no_change" 通知に使う）。

    Parameters
    ----------
    repo:
        LedgerRepository インスタンス。
    trade_date:
        提案対象日 (yyyy-mm-dd)。
    changes:
        提案本体。 action / capital_share_bump / retire_policy 等を
        含む dict。 None のときは no_change の提案を行う。
    analysis:
        自由記述の分析テキスト。
    rule_predicates:
        将来 ``config/improvement_rules.yaml`` から読む Rule オブジェクトの
        並び。第 1 引数 ``changes`` dict を受け取り ``True/False`` を返す。
        現状は placeholder で、将来の拡張に利用する。
    """
    if changes is None:
        # no_change の improvements 行を作成し、consecutive_no_change を bump する。
        improvement_id, count = repo.insert_no_change_improvement(
            analysis=analysis or "no_change", trade_date=trade_date
        )
        repo.update_loop_step(trade_date, "improve_ok", True)
        return ImprovementProposal(
            improvement_id=improvement_id,
            change_class="safe",
            trade_date=trade_date,
            summary=f"no_change (count={count})",
            before={},
            after={},
        )

    change_class = classify_improvement_change(changes)
    # universe_adjust の protected remove は dangerous へエスカレート
    # (classify は DB 非依存のため、DB を見られるここで判定する)。
    if changes.get("action") == "universe_adjust":
        for item in changes.get("remove") or []:
            sym_raw = item.get("symbol") if isinstance(item, dict) else item
            if not sym_raw:
                continue
            try:
                sym = normalize_symbol(str(sym_raw))
            except ValueError:
                change_class = "dangerous"
                break
            row = repo._conn.execute(  # type: ignore[attr-defined]
                "SELECT protected FROM universe WHERE symbol=?", (sym,)
            ).fetchone()
            if row is not None and int(row["protected"]) == 1:
                change_class = "dangerous"
                break
    before, after = _derive_before_after(repo, changes)
    # classify_improvement_change が delta を省略した場合に safe に誤判定
    # されるのを防ぐため、実際の capital_share 差分から delta を再計算して
    # 再判定する (delta bypass 修正)
    if (
        changes
        and changes.get("action") == "capital_share_bump"
        and before.get("capital_share") is not None
        and after.get("capital_share") is not None
    ):
        actual_delta = float(after["capital_share"]) - float(before["capital_share"])
        if "delta" not in changes or abs(float(changes.get("delta", 0.0))) != abs(
            actual_delta
        ):
            changes = {**changes, "delta": actual_delta}
            change_class = classify_improvement_change(changes)
    apply_status = "awaiting_human" if change_class == "dangerous" else "pending"
    improvement_id = repo.insert_safe_improvement_proposal(
        analysis=analysis,
        before_json=before,
        after_json=after,
        change_class=change_class,
        trade_date=trade_date,
    )
    # 提案作成後に apply_status を上書き（safe/dangerous で分岐）
    repo._conn.execute(  # type: ignore[attr-defined]
        "UPDATE improvements SET apply_status=? WHERE id=?",
        (apply_status, improvement_id),
    )
    repo.update_loop_step(trade_date, "improve_ok", True)
    return ImprovementProposal(
        improvement_id=improvement_id,
        change_class=change_class,
        trade_date=trade_date,
        summary=(
            f"dangerous: {changes.get('action', '?')}"
            if change_class == "dangerous"
            else f"safe: {changes.get('action', '?')}"
        ),
        before=before,
        after=after,
    )


def apply_improvement(repo: LedgerRepository, improvement_id: int) -> ApplyOutcome:
    """安全 (safe) な improvement 提案を原子的に適用する。

    dangerous / 非 pending の提案は適用せず、対応するステータス文字列を返す。
    """
    row = repo._conn.execute(  # type: ignore[attr-defined]
        "SELECT * FROM improvements WHERE id=?", (improvement_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"Improvement not found: {improvement_id}")
    status = repo.apply_safe_improvement(improvement_id)
    trade_date = str(row["trade_date"])
    repo.update_loop_step(trade_date, "improve_ok", True)
    return ApplyOutcome(
        improvement_id=improvement_id,
        change_class=str(row["change_class"]),
        status=status,
        notes=(
            "applied"
            if status == "applied"
            else (
                "dangerous; awaiting_human; WP9 operations CLI required"
                if status == "skipped_non_safe"
                else status
            )
        ),
    )


def rollback_improvement(
    repo: LedgerRepository,
    improvement_id: int,
) -> ApplyOutcome:
    """applied 状態の safe improvement を before_json の状態に戻す。

    dangerous は対象外。WP9 で個別対応予定。
    """
    row = repo._conn.execute(  # type: ignore[attr-defined]
        "SELECT * FROM improvements WHERE id=?", (improvement_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"Improvement not found: {improvement_id}")
    status = repo.rollback_improvement(improvement_id)
    return ApplyOutcome(
        improvement_id=improvement_id,
        change_class=str(row["change_class"]),
        status=status,
        notes=("rolled back to before_json" if status == "rolled_back" else status),
    )


def _derive_before_after(
    repo: LedgerRepository,
    changes: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """changes dict から before/after snapshot dict を作る。

    サポートされる changes shapes:
    - {"action": "capital_share_bump", "policy_id": "P1",
       "new_capital_share": float, "new_hypothesis": str}
       → after の version は既存 active の +1
    - {"action": "retire_policy", "policy_id": "P1"}
       → dangerous 用、before/after は変更せず mark のみ
    - {"action": "no_change"} 等 → before/after 共に {policy_id, version=current}
    """
    policy_id = changes.get("policy_id")
    if policy_id is None:
        return {}, {}
    info = repo.get_active_policy_version(policy_id)
    if info is None:
        return {"policy_id": policy_id}, {"policy_id": policy_id}
    cur_version, cur_capital_share = info
    # active policy 行から hypothesis と params_json を取得して
    # before snapshot に含める (rollback 時の復元用)
    policy_row = repo._conn.execute(  # type: ignore[attr-defined]
        "SELECT hypothesis, params_json FROM policies "
        "WHERE policy_id=? AND version=? AND status='active'",
        (policy_id, cur_version),
    ).fetchone()
    before = {
        "policy_id": policy_id,
        "version": cur_version,
        "capital_share": cur_capital_share,
        "hypothesis": str(policy_row["hypothesis"]) if policy_row else "",
        "params": (
            json.loads(policy_row["params_json"] or "{}")
            if policy_row and policy_row["params_json"]
            else {}
        ),
    }
    action = changes.get("action")
    if action == "capital_share_bump":
        new_cap = float(changes.get("new_capital_share", cur_capital_share))
        new_ver = cur_version + 1
        after = {
            "policy_id": policy_id,
            "version": new_ver,
            "capital_share": new_cap,
            "hypothesis": str(changes.get("new_hypothesis", "")),
            "params": changes.get("params", {}),
        }
        return before, after
    if action == "retire_policy":
        new_ver = cur_version + 1
        after = {
            "policy_id": policy_id,
            "version": new_ver,
            "status": "paused",
        }
        return before, after
    if action == "update_hypothesis":
        # 戦略仮説テキストの更新。capital_share / params は現行値を維持し、
        # version のみ +1 する (既存 policy versioning 機構で適用可能)。
        new_ver = cur_version + 1
        after = {
            "policy_id": policy_id,
            "version": new_ver,
            "capital_share": cur_capital_share,
            "hypothesis": str(changes.get("new_hypothesis", "")),
            "params": before["params"],
        }
        return before, after
    if action == "rule_param_update":
        # exit rule 等のパラメータ変更。dangerous 分類のため apply は
        # 人間承認 (WP9 operations CLI) 待ちになるが、承認後の適用は
        # 既存 policy versioning 機構で完結する形にしておく。
        new_ver = cur_version + 1
        merged_params = {**before["params"], **(changes.get("params") or {})}
        after = {
            "policy_id": policy_id,
            "version": new_ver,
            "capital_share": cur_capital_share,
            "hypothesis": str(
                changes.get("new_hypothesis") or before["hypothesis"]
            ),
            "params": merged_params,
        }
        return before, after
    if action == "universe_adjust":
        # 対象銘柄の追加 / 除外。policy version は据え置きで universe テーブル
        # のみ変更する (apply_safe_improvement の universe_ops 分岐で適用)。
        # rollback 復元用に、変更対象シンボルの適用前 full row を before に保存する。
        ops_add = changes.get("add") or []
        ops_remove = changes.get("remove") or []
        rows_before: list[dict[str, Any]] = []
        for item in list(ops_add) + list(ops_remove):
            # item は "US.XXX" 形式の str または {"symbol": ...} 形式の dict
            sym_raw = (
                item.get("symbol") if isinstance(item, dict) else item
            )
            if not sym_raw:
                continue
            try:
                sym = normalize_symbol(sym_raw)
            except ValueError:
                sym = str(sym_raw).upper()
            cur = repo._conn.execute(  # type: ignore[attr-defined]
                "SELECT symbol, kind, status, reason, added_by, protected "
                "FROM universe WHERE symbol=?",
                (sym,),
            ).fetchone()
            if cur is None:
                rows_before.append(
                    {
                        "symbol": sym,
                        "kind": "",
                        "status": "absent",
                        "reason": "",
                        "added_by": "",
                        "protected": 0,
                    }
                )
            else:
                rows_before.append(dict(cur))
        before_ops = {"add": ops_add, "remove": ops_remove, "rows": rows_before}
        before = {**before, "universe_ops": before_ops}
        after = {
            "policy_id": policy_id,
            "version": cur_version,
            "capital_share": cur_capital_share,
            "hypothesis": before["hypothesis"],
            "params": before["params"],
            "universe_ops": {"add": ops_add, "remove": ops_remove},
        }
        return before, after
    # 既定: no-op snapshot
    return before, dict(before)


__all__ = [
    "ImprovementProposal",
    "ApplyOutcome",
    "propose_improvement",
    "apply_improvement",
    "rollback_improvement",
]
