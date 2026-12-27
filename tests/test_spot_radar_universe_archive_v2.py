import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_universe_archive_v2",
    ROOT / "scripts" / "spot_radar_universe_archive_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_normalize_exchange_info_preserves_identity_and_spot_permission():
    snapshot = MODULE.normalize_exchange_info({
        "symbols": [
            {"symbol": "AAAUSDT", "baseAsset": "AAA", "quoteAsset": "USDT", "status": "TRADING", "isSpotTradingAllowed": True},
            {"symbol": "BBBUSD", "baseAsset": "BBB", "quoteAsset": "USD", "status": "BREAK", "isSpotTradingAllowed": False},
            {"symbol": "CCCUSDT", "baseAsset": "CCC", "quoteAsset": "USDT", "status": "TRADING"},
        ]
    }, "BINANCE", 123)
    assert snapshot["symbols"][0]["identity"] == "binance:AAAUSDT"
    assert snapshot["spot_eligible_count"] == 1
    assert snapshot["unknown_spot_permission_count"] == 1


def test_snapshot_diff_does_not_claim_delisting_from_absence():
    old = {"observed_at_ms": 100, "symbols": [{"identity": "binance:AAAUSDT", "venue": "binance", "market_id": "AAAUSDT", "status": "TRADING"}]}
    new = {"observed_at_ms": 200, "source": "exchangeInfo", "symbols": []}
    changes = MODULE.compare_snapshots(old, new)
    assert len(changes) == 1
    assert changes[0]["event_type"] == "absent_from_latest_exchangeinfo"
    assert changes[0]["delisting_confirmed"] is False


def test_membership_is_unknown_without_asof_snapshot_or_when_missing():
    assert MODULE.resolve_membership([], "binance:AAAUSDT", 200)["status"] == "unknown"
    snapshot = {"observed_at_ms": 100, "symbols": []}
    result = MODULE.resolve_membership([snapshot], "binance:AAAUSDT", 200)
    assert result["status"] == "unknown"
    assert "not_confirmed_delisted" in result["reason"]


def test_membership_uses_latest_snapshot_at_or_before_asof():
    snapshots = [
        {"observed_at_ms": 100, "symbols": [{"identity": "binance:AAAUSDT", "spot_eligible": True, "status": "TRADING"}]},
        {"observed_at_ms": 300, "symbols": [{"identity": "binance:AAAUSDT", "spot_eligible": True, "status": "BREAK"}]},
    ]
    assert MODULE.resolve_membership(snapshots, "binance:AAAUSDT", 200)["status"] == "member"
    assert MODULE.resolve_membership(snapshots, "binance:AAAUSDT", 400)["status"] == "not_trading"


def test_official_announcement_event_requires_source_and_timestamps():
    event = MODULE.validate_official_lifecycle_event({
        "venue": "BINANCE",
        "market_id": "AAAUSDT",
        "event_type": "official_delisting_announcement",
        "published_at_ms": 100,
        "effective_at_ms": 200,
        "observed_at_ms": 150,
        "source_url": "https://www.binance.com/en/support/announcement/example",
        "evidence": "AAA/USDT delisting notice",
    })
    assert event["identity"] == "binance:AAAUSDT"
    assert event["verified"] is False
    with pytest.raises(ValueError):
        MODULE.validate_official_lifecycle_event({"event_type": "rumor"})


def test_official_announcement_rejects_observation_before_publication():
    event = {
        "venue": "binance", "market_id": "AAAUSDT",
        "event_type": "official_listing_announcement",
        "published_at_ms": 200, "effective_at_ms": 300,
        "observed_at_ms": 100, "source_url": "https://example.com/a",
        "evidence": "listing",
    }
    with pytest.raises(ValueError):
        MODULE.validate_official_lifecycle_event(event)
