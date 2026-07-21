"""Research observation の JSON Schema 検証と永続化。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema

from trade_core.ledger.repository import LedgerRepository

_SCHEMA_PATH = Path(__file__).parent / "schemas" / "observation.v1.json"


def _load_schema() -> dict[str, Any]:
    with open(_SCHEMA_PATH) as f:
        return json.load(f)


def validate_observation(data: dict[str, Any]) -> None:
    """jsonschema で observation 構造を検証する。不正な場合は ValidationError を送出する。"""
    jsonschema.validate(instance=data, schema=_load_schema())


def save_observation(
    repo: LedgerRepository,
    trade_date: str,
    data: dict[str, Any],
) -> int:
    """検証済み observation を Ledger へ保存し、observation id を返す。"""
    validate_observation(data)
    return repo.insert_observation(
        trade_date=trade_date,
        payload_json=json.dumps(data, sort_keys=True),
        source_run_id=data.get("source_run_id", ""),
    )


def write_observation(
    repo: LedgerRepository,
    payload: dict[str, Any],
    trade_date: str,
    run_id: str,
) -> dict[str, int]:
    """Validate and save a research observation.

    Returns
    -------
    dict[str, int]
        ``{"observation_id": id}`` on success.
    """
    validate_observation(payload)
    source_run_id = payload.get("source_run_id") or run_id
    observation_id = repo.insert_observation(
        trade_date=trade_date,
        payload_json=json.dumps(payload, sort_keys=True),
        source_run_id=source_run_id,
    )
    return {"observation_id": observation_id}
