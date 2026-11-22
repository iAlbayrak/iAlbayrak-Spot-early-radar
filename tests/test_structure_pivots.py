import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import early_radar_scan as RADAR


def test_higher_lows_uses_confirmed_pivots_instead_of_block_minima():
    lows = [10, 11, 12, 9.0, 11, 12, 13, 9.5, 12, 13, 14, 10.0, 13, 14, 15, 10.5]
    result = RADAR.rising_lows_assessment(lows)
    assert result["rising_lows"] is True
    assert result["rising_lows_count"] >= 2
    assert result["low_pivot_count"] >= 3


def test_falling_lows_do_not_get_labelled_as_higher_lows():
    lows = [10, 11, 12, 9.5, 11, 12, 13, 9.0, 12, 13, 14, 8.5, 13, 14, 15, 8.0]
    result = RADAR.rising_lows_assessment(lows)
    assert result["rising_lows"] is False


def test_higher_highs_uses_confirmed_pivots():
    highs = [10, 9, 8, 11, 9, 8, 7, 12, 9, 8, 7, 13, 9, 8, 7, 12]
    result = RADAR.rising_highs_assessment(highs)
    assert result["rising_highs"] is True
    assert result["rising_highs_count"] >= 2
    assert result["high_pivot_count"] >= 3


def test_equal_and_flat_levels_do_not_create_fake_swing_sequence():
    flat = [10.0] * 40
    assert RADAR.rising_lows_assessment(flat)["rising_lows"] is False
    assert RADAR.rising_highs_assessment(flat)["rising_highs"] is False


def test_latest_lower_low_breaks_an_otherwise_rising_pivot_sequence():
    lows = [10, 11, 12, 9.0, 11, 12, 13, 9.5, 12, 13, 14, 10.0, 13, 14, 15, 9.8, 11, 12]
    result = RADAR.rising_lows_assessment(lows)
    assert result["low_pivot_count"] >= 4
    assert result["rising_lows"] is False


def test_latest_lower_high_breaks_an_otherwise_rising_pivot_sequence():
    highs = [11, 10, 9, 12, 10, 9, 8, 13, 10, 9, 8, 14, 10, 9, 8, 13.8, 12, 11]
    result = RADAR.rising_highs_assessment(highs)
    assert result["high_pivot_count"] >= 4
    assert result["rising_highs"] is False


def _recent_breakout_frame(current_close):
    import pandas as pd

    rows = []
    for i in range(60):
        close = 10.0
        high = 10.0
        low = 9.5
        volume_ratio = 1.0
        if i == 58:
            close = 10.1
            high = 10.2
            volume_ratio = 2.0
        elif i == 59:
            close = current_close
            high = max(10.0, current_close)
        rows.append({
            "close": close, "high": high, "low": low,
            "vr": volume_ratio, "atr": 0.1, "upperwick": 0.0,
        })
    return pd.DataFrame(rows)


def test_recent_breakout_that_has_run_more_than_three_percent_is_extended():
    result = RADAR.assess_recent_breakout_window(_recent_breakout_frame(10.5), lookback=4)
    assert result["state"] == "confirmed_extended"


def test_recent_breakout_still_near_resistance_remains_confirmed():
    result = RADAR.assess_recent_breakout_window(_recent_breakout_frame(10.1), lookback=4)
    assert result["state"] == "confirmed"


def test_recent_breakout_that_retraces_to_level_becomes_retest_watch():
    result = RADAR.assess_recent_breakout_window(_recent_breakout_frame(9.95), lookback=4)
    assert result["state"] == "retest_watch"



def test_structure_health_marks_confirmed_lower_4h_swing_low_as_broken():
    import pandas as pd

    lows = [12, 11, 10, 11, 12, 11, 9.8, 11, 12, 11, 9.5, 11, 12, 10]
    frame = pd.DataFrame({
        "low": lows,
        "high": [v + 1.0 for v in lows],
        "close": [v + 0.5 for v in lows],
        "vr": [1.0] * len(lows),
        "upperwick": [0.2] * len(lows),
    })
    result = RADAR.assess_structure_health(frame, 1.0, 1.0)
    assert result["state"] == "broken"
    assert result["hard_break"] is True
    assert "4h_confirmed_lower_swing_low" in result["warnings"]


def test_structure_health_needs_multiple_independent_warnings_to_degrade():
    import pandas as pd

    lows = [9.5] * 16
    frame = pd.DataFrame({
        "low": lows,
        "high": [10.5] * 16,
        "close": [10.0] * 16,
        "vr": [1.0] * 12 + [2.0] * 4,
        "upperwick": [0.2] * 16,
    })
    single = RADAR.assess_structure_health(frame, 0.5, 0.2)
    assert single["state"] == "caution"
    assert single["degrading"] is False
    multiple = RADAR.assess_structure_health(frame, -2.0, -1.5)
    assert multiple["state"] == "degrading"
    assert multiple["degrading"] is True
