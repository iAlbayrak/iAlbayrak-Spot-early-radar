"""Point-in-time provenance and availability contracts for deferred Spot Radar data.

This module validates externally collected observations. It does not fetch data,
infer identities, or turn missing fields into zero/false values.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


VALID_STATUSES = {"available", "partial", "unknown", "unavailable", "stale"}
REQUIRED = {"feature", "asset_id", "source", "observed_at", "as_of", "status"}


def _parse_utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO-8601 timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include timezone")
    return parsed.astimezone(timezone.utc)


def validate_observation(record: dict, decision_time: str, max_age_seconds: int | None = None) -> dict:
    missing = REQUIRED - set(record)
    if missing:
        raise ValueError(f"missing provenance fields: {sorted(missing)}")
    if record["status"] not in VALID_STATUSES:
        raise ValueError(f"invalid status: {record['status']}")
    if not str(record["asset_id"]).strip() or not str(record["source"]).strip():
        raise ValueError("asset_id and source must be non-empty")
    decision = _parse_utc(decision_time, "decision_time")
    observed = _parse_utc(record["observed_at"], "observed_at")
    as_of = _parse_utc(record["as_of"], "as_of")
    if observed > decision or as_of > decision:
        raise ValueError("future observation rejected: point-in-time leakage")
    status = record["status"]
    age_seconds = (decision - as_of).total_seconds()
    if max_age_seconds is not None and age_seconds > max_age_seconds and status in {"available", "partial"}:
        status = "stale"
    value = record.get("value") if status in {"available", "partial"} else None
    return {
        "feature": str(record["feature"]),
        "asset_id": str(record["asset_id"]),
        "source": str(record["source"]),
        "observed_at": observed.isoformat(),
        "as_of": as_of.isoformat(),
        "status": status,
        "value": value,
        "unit": record.get("unit"),
        "raw_reference": record.get("raw_reference"),
        "methodology_version": record.get("methodology_version"),
        "age_seconds": max(0.0, age_seconds),
        "reason": record.get("reason"),
    }


def validate_observation_batch(records: list[dict], decision_time: str,
                               max_age_by_feature: dict[str, int] | None = None) -> list[dict]:
    max_age_by_feature = max_age_by_feature or {}
    validated = []
    for record in records:
        validated.append(validate_observation(
            record, decision_time, max_age_by_feature.get(str(record.get("feature")))
        ))
    return validated
