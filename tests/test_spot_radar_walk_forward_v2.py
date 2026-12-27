import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_walk_forward_v2",
    ROOT / "scripts" / "spot_radar_walk_forward_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_boundary_crossing_outcome_windows_are_purged():
    train_end = 1000
    validation_end = 2000
    test_end = 3000
    assert MODULE.assign_segment(500, 900, train_end, validation_end, test_end) == "train"
    assert MODULE.assign_segment(500, 1100, train_end, validation_end, test_end) is None
    assert MODULE.assign_segment(1200, 1900, train_end, validation_end, test_end) == "validation"
    assert MODULE.assign_segment(1200, 2100, train_end, validation_end, test_end) is None
    assert MODULE.assign_segment(2200, 2900, train_end, validation_end, test_end) == "test"
    assert MODULE.assign_segment(2200, 3100, train_end, validation_end, test_end) is None


def test_summary_uses_target_hit_only_and_no_probability_claim():
    baseline = [
        {"outcome": {"status": "measured", "targets": {"20": {"state": "target_hit"}}}},
        {"outcome": {"status": "measured", "targets": {"20": {"state": "stop_first_same_bar_ambiguous"}}}},
    ]
    candidates = [baseline[0]]
    result = MODULE.summarize_segment(baseline, candidates)
    assert result["targets"]["20"]["baseline"]["hit_rate"] == 0.5
    assert result["targets"]["20"]["candidate"]["hit_rate"] == 1.0


def test_timeframe_ms_is_explicit_and_supported():
    assert MODULE.TIMEFRAME_MS["4h"] == 14_400_000
    assert "1w" not in MODULE.TIMEFRAME_MS


def test_candle_spacing_audit_detects_missing_and_irregular_bars():
    audit = MODULE.audit_candle_spacing([0, 60, 180, 250], 60)
    assert audit["gap_count"] == 1
    assert audit["missing_candle_count"] == 1
    assert audit["irregular_interval_count"] == 1
