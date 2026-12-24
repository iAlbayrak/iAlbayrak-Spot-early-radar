import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SCAN_SPEC = importlib.util.spec_from_file_location(
    "early_radar_scan", ROOT / "scripts" / "early_radar_scan.py"
)
SCAN = importlib.util.module_from_spec(SCAN_SPEC)
SCAN_SPEC.loader.exec_module(SCAN)

REPLAY_SPEC = importlib.util.spec_from_file_location(
    "discovery_replay", ROOT / "scripts" / "discovery_replay.py"
)
REPLAY = importlib.util.module_from_spec(REPLAY_SPEC)
REPLAY_SPEC.loader.exec_module(REPLAY)


def test_percentage_scenarios_are_explicit_and_not_probabilities():
    result = SCAN.build_spot_target_scenarios(
        100.0, 2.0, [{"price": 125.0, "target_price": 124.5, "source": "RESISTANCE_4H"}]
    )
    fixed = {row["upside_pct"]: row for row in result
             if row["source"] == "FIXED_PERCENTAGE_RESEARCH_REFERENCE"}
    assert set(fixed) == {18.0, 45.0, 100.0}
    assert fixed[18.0]["target_price"] == 118.0
    assert fixed[45.0]["target_price"] == 145.0
    assert fixed[100.0]["target_price"] == 200.0
    assert all(row["probability"] is None for row in fixed.values())
    assert all(row["probability_status"] == "NOT_CALIBRATED" for row in fixed.values())


def test_forward_replay_measures_18_45_and_100_targets_and_mae():
    decision = 1_700_000_000_000
    rows = []
    for i in range(168):
        high = 100.0
        if i == 5:
            high = 119.0
        if i == 30:
            high = 146.0
        rows.append({
            "ts": decision + i * 3_600_000,
            "open": 100.0,
            "high": high,
            "low": 96.0 if i < 5 else 98.0,
            "close": 100.0,
            "volume": 1000.0,
        })
    result = REPLAY.forward_outcome(
        pd.DataFrame(rows), decision, 100.0, 168
    )
    assert result["horizon_complete"] is True
    assert result["target_18_hit"] is True
    assert result["target_18_first_hit_hours"] == 6
    assert result["target_18_mae_before_hit_pct"] == -4.0
    assert result["target_45_hit"] is True
    assert result["target_45_first_hit_hours"] == 31
    assert result["target_100_hit"] is False


def test_replay_does_not_call_incomplete_week_a_completed_horizon():
    decision = 1_700_000_000_000
    rows = [{
        "ts": decision + i * 3_600_000,
        "open": 100.0, "high": 101.0, "low": 99.0,
        "close": 100.0, "volume": 1000.0,
    } for i in range(48)]
    result = REPLAY.forward_outcome(pd.DataFrame(rows), decision, 100.0, 168)
    assert result["horizon_complete"] is False


def test_scan_and_replay_preserve_structural_tp1_evidence_fields():
    scan_source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    replay_source = (ROOT / "scripts" / "discovery_replay.py").read_text(encoding="utf-8")
    assert '"tp1_upside_pct":tp_plan.get("tp1_upside_pct")' in scan_source
    assert '"tp1_status": result.get("tp1_status")' in replay_source
    assert '"tp1_source": result.get("tp1_source")' in replay_source
