from datetime import datetime, timezone, timedelta

from scripts.early_discovery_outcome_tracker import summarize, update_state


def test_forward_tracker_separates_ema_supported_and_baseline_cohorts():
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    rows = [
        {"exchange_source": "okx", "symbol": "AAA/USDT", "price_last_closed_1h": "100",
         "early_discovery_watch": "True", "ema_alignment_score": "5"},
        {"exchange_source": "okx", "symbol": "BBB/USDT", "price_last_closed_1h": "100",
         "early_discovery_watch": "True", "ema_alignment_score": "0"},
    ]
    state = update_state({"episodes": []}, rows, start)
    assert len(state["episodes"]) == 2

    later = [
        {"exchange_source": "okx", "symbol": "AAA/USDT", "price_last_closed_1h": "110",
         "early_discovery_watch": "False", "ema_alignment_score": "5"},
        {"exchange_source": "okx", "symbol": "BBB/USDT", "price_last_closed_1h": "95",
         "early_discovery_watch": "False", "ema_alignment_score": "0"},
    ]
    state = update_state(state, later, start + timedelta(hours=25))
    report = summarize(state["episodes"])

    assert report["ema_supported"]["horizons"]["24h"]["n"] == 1
    assert report["ema_supported"]["horizons"]["24h"]["mean_return_pct"] == 10.0
    assert report["no_ema_support"]["horizons"]["24h"]["mean_return_pct"] == -5.0


def test_same_symbol_cohort_is_not_duplicated_within_seven_days():
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    row = {"exchange_source": "okx", "symbol": "AAA/USDT", "price_last_closed_1h": "100",
           "early_discovery_watch": "true", "ema_alignment_score": "2"}
    state = update_state({"episodes": []}, [row], start)
    state = update_state(state, [row], start + timedelta(hours=3))
    assert len(state["episodes"]) == 1
