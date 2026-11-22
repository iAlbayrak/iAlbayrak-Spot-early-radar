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
