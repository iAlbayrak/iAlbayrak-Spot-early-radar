import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from early_radar_performance import summarize_alerts

def test_performance_summary_tracks_meaningful_moves_and_tp_hits():
    alerts = [
        {"alert_phase": "CONFIRMED_BREAKOUT", "exchange_source": "gateio", "outcome_source_status": "measured_on:gateio", "outcomes": {"1d": {
            "end_close_return_pct": 12.0, "mfe_pct": 15.0, "mae_pct": -2.0,
            "structural_tp_hits": {"tp1": {"hit_by_high_within_horizon": True}}
        }}},
        {"alert_phase": "CONFIRMED_BREAKOUT", "exchange_source": "okx", "outcome_source_status": "measured_on:okx", "outcomes": {"1d": {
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
        "exchange_source": "okx", "outcome_source_status": "measured_on:okx",
        "outcomes": {"1d": {"end_close_return_pct": 3.0}}
    }])
    assert "ACCUMULATION_COMPRESSION_WATCH" in result["by_alert_phase"]
    assert result["by_alert_phase"]["ACCUMULATION_COMPRESSION_WATCH"]["1d"]["n"] == 1


def test_performance_summary_excludes_legacy_and_exchange_mismatched_alerts():
    alerts = [
        {"phase": "CONFIRMED_BREAKOUT", "outcomes": {"1d": {"end_close_return_pct": 99.0}}},
        {"phase": "CONFIRMED_BREAKOUT", "exchange_source": "okx",
         "outcome_source_status": "unknown_legacy_source_not_measured",
         "outcomes": {"1d": {"end_close_return_pct": 50.0}}},
        {"phase": "CONFIRMED_BREAKOUT", "exchange_source": "gateio",
         "outcome_source_status": "measured_on:okx",
         "outcomes": {"1d": {"end_close_return_pct": 40.0}}},
        {"phase": "CONFIRMED_BREAKOUT", "exchange_source": "okx",
         "outcome_source_status": "measured_on:okx",
         "outcomes": {"1d": {"end_close_return_pct": -2.0}}},
    ]
    result = summarize_alerts(alerts)
    assert result["source_matched_alert_count"] == 1
    assert result["excluded_unmatched_source_alert_count"] == 3
    assert result["all_alerts"]["1d"]["n"] == 1
    assert result["all_alerts"]["1d"]["avg_close_return_pct"] == -2.0

def test_performance_summary_reports_event_order_separately_from_close_returns():
    alerts = [
        {"phase": "CONFIRMED_BREAKOUT", "exchange_source": "okx", "outcome_source_status": "measured_on:okx",
         "outcomes": {"1d": {"end_close_return_pct": -4.0, "first_level_event": "tp1_first",
                             "first_level_net_return_pct": 7.6}}},
        {"phase": "CONFIRMED_BREAKOUT", "exchange_source": "okx", "outcome_source_status": "measured_on:okx",
         "outcomes": {"1d": {"end_close_return_pct": 2.0, "first_level_event": "stop_first",
                             "first_level_net_return_pct": -8.4}}},
        {"phase": "CONFIRMED_BREAKOUT", "exchange_source": "okx", "outcome_source_status": "measured_on:okx",
         "outcomes": {"1d": {"end_close_return_pct": 1.0, "first_level_event": "ambiguous_same_candle",
                             "first_level_net_return_pct": None}}},
    ]
    metrics = summarize_alerts(alerts)["all_alerts"]["1d"]
    assert metrics["positive_close_rate_pct"] == 66.67
    assert metrics["first_level_resolved_n"] == 2
    assert metrics["tp1_first_rate_pct_of_resolved"] == 50.0
    assert metrics["stop_first_rate_pct_of_resolved"] == 50.0
    assert metrics["ambiguous_same_candle_n"] == 1
    assert metrics["mean_first_level_net_return_pct"] == -0.4
