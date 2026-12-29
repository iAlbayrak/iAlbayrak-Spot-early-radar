import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_historical_universe_v2",
    ROOT / "scripts" / "spot_radar_historical_universe_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _event(**overrides):
    event = {
        "venue": "binance",
        "market_id": "AAAUSDT",
        "event_type": "official_delisting_announcement",
        "published_at_ms": 100,
        "effective_at_ms": 300,
        "observed_at_ms": 120,
        "reviewed_at_ms": 150,
        "reviewer": "human-review",
        "review_status": "verified",
        "source_url": "https://www.binance.com/en/support/announcement/example",
        "evidence": "Official delisting notice and effective date checked.",
    }
    event.update(overrides)
    return event


def test_lifecycle_requires_reviewed_official_binance_announcement():
    result = MODULE.validate_reviewed_lifecycle_event(_event())
    assert result["identity"] == "binance:AAAUSDT"
    assert result["evidence_class"] == "manually_reviewed_official_announcement"


@pytest.mark.parametrize("changes", [
    {"source_url": "https://example.com/fake"},
    {"review_status": "pending"},
    {"reviewed_at_ms": 110},
    {"observed_at_ms": 90},
    {"venue": "other"},
])
def test_lifecycle_rejects_unverified_or_invalid_evidence(changes):
    with pytest.raises(ValueError):
        MODULE.validate_reviewed_lifecycle_event(_event(**changes))


def test_membership_is_active_only_on_positive_candle_evidence():
    result = MODULE.resolve_archive_membership("AAAUSDT", 200, 3_600_000, {200}, [])
    assert result["status"] == "active_observed_candle"
    absent = MODULE.resolve_archive_membership("AAAUSDT", 201, 3_600_000, {200}, [])
    assert absent["status"] == "unknown"


def test_verified_delisting_only_applies_after_effective_time():
    event = MODULE.validate_reviewed_lifecycle_event(_event())
    before = MODULE.resolve_archive_membership("AAAUSDT", 250, 3_600_000, {250}, [event])
    after = MODULE.resolve_archive_membership("AAAUSDT", 350, 3_600_000, {350}, [event])
    assert before["status"] == "active_observed_candle"
    assert after["status"] == "not_member_after_verified_delisting"


def test_build_universe_evidence_reads_archived_csv_and_lifecycle(tmp_path):
    csv_path = tmp_path / "AAAUSDT_1h.csv"
    csv_path.write_text(
        "timestamp,open,high,low,close,volume\n"
        "1704067200000,1,2,0.5,1.5,100\n"
        "1704070800000,1.5,2,1,1.8,120\n",
        encoding="utf-8",
    )
    events = tmp_path / "events.jsonl"
    events.write_text(json.dumps(_event()) + "\n", encoding="utf-8")
    result = MODULE.build_universe_evidence(tmp_path, "1h", events)
    assert result["symbol_count_with_observed_candles"] == 1
    assert result["symbols"][0]["first_observed_candle_ms"] == 1704067200000
    assert len(result["lifecycle_events"]) == 1
