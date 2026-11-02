import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from early_radar_performance import summarize_alerts

def test_performance_summary_tracks_meaningful_moves_and_tp_hits():
    alerts = [
        {"alert_phase": "CONFIRMED_BREAKOUT", "outcomes": {"1d": {
            "end_close_return_pct": 12.0, "mfe_pct": 15.0, "mae_pct": -2.0,
            "structural_tp_hits": {"tp1": {"hit_by_high_within_horizon": True}}
        }}},
        {"alert_phase": "CONFIRMED_BREAKOUT", "outcomes": {"1d": {
            "end_close_return_pct": -3.0, "mfe_pct": 1.0, "mae_pct": -5.0,
            "structural_tp_hits": {"tp1": {"hit_by_high_within_horizon": False}}
        }}},
    ]
    m = summarize_alerts(alerts)["all_alerts"]["1d"]
    assert m["n"] == 2
    assert m["positive_close_rate_pct"] == 50.0
    assert m["meaningful_10pct_close_rate_pct"] == 50.0
    assert m["tp1_hit_rate_pct"] == 50.0

def test_performance_summary_ignores_unmeasured_horizons():
    m = summarize_alerts([{"alert_phase": "MONITOR", "outcomes": {}}])["all_alerts"]["7d"]
    assert m == {"n": 0}


def test_performance_summary_reads_stored_phase_field():
    result = summarize_alerts([{
        "phase": "ACCUMULATION_COMPRESSION_WATCH",
        "outcomes": {"1d": {"end_close_return_pct": 3.0}}
    }])
    assert "ACCUMULATION_COMPRESSION_WATCH" in result["by_alert_phase"]
    assert result["by_alert_phase"]["ACCUMULATION_COMPRESSION_WATCH"]["1d"]["n"] == 1
