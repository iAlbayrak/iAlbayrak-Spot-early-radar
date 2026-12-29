import importlib.util
import pandas as pd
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


def test_summary_reports_missed_movers_and_candidate_non_hits():
    baseline = [
        {"symbol": "AAAUSDT", "decision_timestamp": 1,
         "outcome": {"status": "measured", "targets": {"20": {"state": "target_hit", "net_r_multiple": 2.0}}}},
        {"symbol": "BBBUSDT", "decision_timestamp": 2,
         "outcome": {"status": "measured", "targets": {"20": {"state": "target_hit", "net_r_multiple": 2.0}}}},
        {"symbol": "CCCUSDT", "decision_timestamp": 3,
         "outcome": {"status": "measured", "targets": {"20": {"state": "stop_hit_first", "net_r_multiple": -1.0}}}},
    ]
    candidates = [baseline[1], baseline[2]]
    result = MODULE.summarize_segment(baseline, candidates)
    assert result["missed_opportunities"]["baseline_20pct_target_hits"] == 2
    assert result["missed_opportunities"]["missed_20pct_movers"] == 1
    assert result["missed_opportunities"]["candidate_capture_of_20pct_movers"] == 0.5
    assert result["candidate_false_alarm_diagnostics"]["20pct_objective_not_hit"] == 1
    assert result["candidate_false_alarm_diagnostics"]["20pct_objective_not_hit_rate"] == 0.5


def test_btc_market_regime_is_causal_and_classifies_bull():
    count = 700
    close = [100.0 + i * 0.2 for i in range(count)]
    frame = pd.DataFrame({
        "timestamp": [i * 3_600_000 for i in range(count)],
        "open": close, "high": [x * 1.01 for x in close],
        "low": [x * 0.99 for x in close], "close": close,
        "volume": [1000.0] * count,
    })
    regimes = MODULE.build_market_regime_map(frame, 3_600_000)
    assert regimes[frame.iloc[-1]["timestamp"]] == "bull"
    assert regimes[frame.iloc[100]["timestamp"]] == "unknown"


def test_engine_episode_counts_use_per_symbol_cooldown_and_sample_gate():
    def event(symbol, ts):
        return {
            "symbol": symbol, "decision_timestamp": ts,
            "candidate_engines": ["volume_anomaly"],
            "outcome": {"status": "measured", "targets": {"20": {
                "state": "target_hit", "net_r_multiple": 1.5
            }}},
        }
    result = MODULE.summarize_engine_episodes(
        [event("AAAUSDT", 0), event("AAAUSDT", 23 * 60),
         event("AAAUSDT", 24 * 60), event("BBBUSDT", 0)],
        interval_ms=60, cooldown_bars=24, minimum_episodes=3,
    )
    row = result["volume_anomaly"]
    assert row["measured"] == 3
    assert row["minimum_sample_gate_met"] is True
    assert row["episode_cooldown_bars"] == 24
    assert "not guaranteed statistically independent" in row["warning"]
