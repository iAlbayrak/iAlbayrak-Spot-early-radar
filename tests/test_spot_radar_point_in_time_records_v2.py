import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_point_in_time_records_v2",
    ROOT / "scripts" / "spot_radar_point_in_time_records_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

DECISION = "2026-12-27T12:00:00Z"


def base_record(**updates):
    record = {
        "feature": "exchange_netflow",
        "asset_id": "eip155:1/erc20:0x0000000000000000000000000000000000000001",
        "source": "test-indexer",
        "observed_at": "2026-12-27T11:55:00Z",
        "as_of": "2026-12-27T11:50:00Z",
        "status": "available",
        "value": 1250.0,
        "unit": "token",
        "methodology_version": "v1",
    }
    record.update(updates)
    return record


def test_available_record_preserves_provenance_and_value():
    result = MODULE.validate_observation(base_record(), DECISION)
    assert result["status"] == "available"
    assert result["value"] == 1250.0
    assert result["source"] == "test-indexer"
    assert result["methodology_version"] == "v1"


def test_future_observation_is_rejected():
    with pytest.raises(ValueError, match="future observation"):
        MODULE.validate_observation(
            base_record(observed_at="2026-12-27T12:01:00Z"), DECISION
        )


def test_stale_value_is_not_passed_to_feature_consumer():
    result = MODULE.validate_observation(
        base_record(), DECISION, max_age_seconds=60
    )
    assert result["status"] == "stale"
    assert result["value"] is None


def test_unknown_value_is_never_coerced_to_zero_or_false():
    result = MODULE.validate_observation(
        base_record(status="unknown", value=0), DECISION
    )
    assert result["status"] == "unknown"
    assert result["value"] is None


def test_timezone_is_required():
    with pytest.raises(ValueError, match="include timezone"):
        MODULE.validate_observation(
            base_record(as_of="2026-12-27T11:50:00"), DECISION
        )
