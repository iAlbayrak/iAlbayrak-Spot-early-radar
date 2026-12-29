import importlib.util
from pathlib import Path

import json

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_shadow_compare_v2",
    ROOT / "scripts" / "spot_radar_shadow_compare_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def key(symbol, timeframe="1h", timestamp=100):
    return (symbol, timeframe, timestamp)


def test_exact_timestamp_join_and_candidate_comparison():
    legacy = {
        key("AAA/USDT"): {"legacy_candidate": True, "legacy_tier": "A", "legacy_score": 80},
        key("BBB/USDT"): {"legacy_candidate": False},
    }
    v2 = {
        key("AAA/USDT"): {"discovery": {"has_research_candidate": True, "candidate_engines": ["volume_anomaly"]}},
        key("BBB/USDT"): {"discovery": {"has_research_candidate": True, "candidate_engines": ["breakout_preparation"]}},
    }
    result = MODULE.compare_snapshots(legacy, v2)
    assert result["matched_decisions"] == 2
    assert result["decision_comparison_counts"]["both_candidate"] == 1
    assert result["decision_comparison_counts"]["v2_only_candidate"] == 1
    assert result["agreement_rate"] == 0.5
    assert result["comparisons"][0]["legacy_score_and_v2_score_comparable"] is False


def test_nearest_time_join_is_never_used():
    legacy = {key("AAA/USDT", timestamp=100): {"legacy_candidate": True}}
    v2 = {key("AAA/USDT", timestamp=101): {"v2_candidate": True}}
    result = MODULE.compare_snapshots(legacy, v2)
    assert result["matched_decisions"] == 0
    assert len(result["legacy_only_decisions"]) == 1
    assert len(result["v2_only_decisions"]) == 1


def test_jsonl_loader_reports_invalid_and_duplicate_rows(tmp_path):
    path = tmp_path / "legacy.jsonl"
    rows = [
        {"symbol": "AAA", "timeframe": "1h", "decision_time_ms": 1, "legacy_candidate": True},
        {"symbol": "AAA", "timeframe": "1h", "decision_time_ms": 1, "legacy_candidate": False},
        {"symbol": "BBB"},
    ]
    path.write_text("\n".join(json.dumps(x) for x in rows), encoding="utf-8")
    records, audit = MODULE._load_jsonl(path, "legacy")
    assert len(records) == 1
    assert len(audit["duplicate_keys"]) == 1
    assert len(audit["invalid_rows"]) == 1


def test_empty_match_set_has_unknown_agreement_not_zero():
    result = MODULE.compare_snapshots({}, {})
    assert result["agreement_rate"] is None
