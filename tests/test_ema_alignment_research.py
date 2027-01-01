import pandas as pd

from scripts.early_radar_scan import ema_alignment_assessment


def frame(rows):
    return pd.DataFrame(rows)


def test_ema_alignment_reports_three_closed_timeframe_stacks():
    one_hour = frame([
        {"close": 10.0, "ema5": 9.8, "ema9": 9.6, "ema13": 9.4},
        {"close": 10.2, "ema5": 10.0, "ema9": 9.8, "ema13": 9.6},
    ])
    four_hour = frame([
        {"close": 10.0, "ema13": 9.7, "ema21": 9.5, "ema34": 9.3},
        {"close": 10.2, "ema13": 10.0, "ema21": 9.8, "ema34": 9.6},
    ])
    daily = frame([
        {"close": 10.0, "ema9": 9.7, "ema21": 9.5, "ema50": 9.3, "ema200": 9.0},
        {"close": 10.2, "ema9": 10.0, "ema21": 9.8, "ema50": 9.6, "ema200": 9.1},
    ])

    result = ema_alignment_assessment(one_hour, four_hour, daily)

    assert result["ema_1h_state"] == "bullish_stack"
    assert result["ema_4h_state"] == "bullish_stack"
    assert result["ema_1d_state"] == "bullish_stack"
    assert result["ema_alignment_score"] == 8
    assert result["ema_daily_50_200_cross_up"] is False


def test_daily_golden_cross_requires_actual_upward_cross():
    one_hour = frame([{"close": 10.0, "ema5": 9.0, "ema9": 8.9, "ema13": 8.8}] * 2)
    four_hour = frame([{"close": 10.0, "ema13": 9.0, "ema21": 8.9, "ema34": 8.8}] * 2)
    daily = frame([
        {"close": 10.0, "ema9": 9.0, "ema21": 8.9, "ema50": 8.0, "ema200": 8.1},
        {"close": 10.2, "ema9": 9.2, "ema21": 9.0, "ema50": 8.2, "ema200": 8.1},
    ])

    result = ema_alignment_assessment(one_hour, four_hour, daily)

    assert result["ema_daily_50_200_cross_up"] is True
    assert "ema_daily_50_200_golden_cross" in result["ema_alignment_reasons"]
