import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_unlock_schedule_v2",
    ROOT / "scripts" / "spot_radar_unlock_schedule_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def record(**overrides):
    value = {
        "asset_identity": "chain:1:contract:0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "chain_id": 1,
        "contract_address": "0x" + "a" * 40,
        "event_id": "unlock-1",
        "effective_at_ms": 500,
        "published_at_ms": 100,
        "observed_at_ms": 110,
        "amount_raw": 25,
        "recipient_type": "team",
        "source_url": "https://project.example/tokenomics",
        "source_domain": "project.example",
        "schedule_version": "v1",
    }
    value.update(overrides)
    return value


def float_snapshot(**overrides):
    value = {
        "asset_identity": "chain:1:contract:0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "snapshot_at_ms": 90,
        "observed_at_ms": 95,
        "circulating_supply_raw": 1000,
        "source_url": "https://project.example/supply",
        "methodology": "official tokenomics snapshot",
    }
    value.update(overrides)
    return value


def test_unlock_pct_float_uses_only_same_asset_prior_observed_float():
    event = MODULE.validate_unlock_record(record())
    snapshot = MODULE.validate_float_snapshot(float_snapshot())
    result = MODULE.assess_unlock_asof(event, [snapshot], 200)
    assert result["unlock_pct_float"] == pytest.approx(2.5)
    assert result["source_verified"] is False


def test_future_announcement_is_not_visible_at_decision_time():
    event = MODULE.validate_unlock_record(record(published_at_ms=300, observed_at_ms=310))
    snapshot = MODULE.validate_float_snapshot(float_snapshot())
    result = MODULE.assess_unlock_asof(event, [snapshot], 200)
    assert result["status"] == "not_available_at_decision"
    assert result["unlock_pct_float"] is None


def test_future_float_snapshot_is_not_used():
    event = MODULE.validate_unlock_record(record())
    snapshot = MODULE.validate_float_snapshot(float_snapshot(snapshot_at_ms=150, observed_at_ms=250))
    result = MODULE.assess_unlock_asof(event, [snapshot], 200)
    assert result["status"] == "unknown_missing_point_in_time_float"


def test_ticker_only_identity_and_non_https_sources_rejected():
    with pytest.raises(ValueError):
        MODULE.validate_unlock_record(record(asset_identity="ABC"))
    with pytest.raises(ValueError):
        MODULE.validate_unlock_record(record(source_url="http://project.example/a"))


def test_schedule_revisions_choose_latest_published_version():
    older = MODULE.validate_unlock_record(record(schedule_version="v1", published_at_ms=100, observed_at_ms=110, amount_raw=25))
    newer = MODULE.validate_unlock_record(record(schedule_version="v2", published_at_ms=200, observed_at_ms=210, amount_raw=30))
    result = MODULE.merge_schedule_revisions([older, newer])
    assert len(result) == 1
    assert result[0]["schedule_version"] == "v2"


def test_unlock_already_effective_is_not_counted_as_upcoming():
    event = MODULE.validate_unlock_record(record(effective_at_ms=150))
    snapshot = MODULE.validate_float_snapshot(float_snapshot())
    result = MODULE.assess_unlock_asof(event, [snapshot], 200)
    assert result["status"] == "event_already_effective"
    assert result["unlock_pct_float"] is None
