import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_features_v2", ROOT / "scripts" / "spot_radar_features_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def sample_candles(n=260):
    close = 100 + np.arange(n) * 0.08 + np.sin(np.arange(n) / 5) * 1.1
    return pd.DataFrame({
        "timestamp": np.arange(n, dtype=np.int64) * 3_600_000,
        "open": close - 0.2,
        "high": close + 0.8,
        "low": close - 0.9,
        "close": close,
        "volume": 1000 + (np.arange(n) % 7) * 30,
        "trade_count": 100 + (np.arange(n) % 9) * 3,
    })


def test_feature_builder_adds_volume_volatility_trend_and_breakout_features():
    result = MODULE.build_ohlcv_features(sample_candles())
    for column in ("rvol20", "quote_volume_z50", "trade_count_z50", "atr_pct",
                   "bbw20", "bbw_percentile100", "adx14", "plus_di14",
                   "minus_di14", "vwap24", "ema50", "ema200",
                   "prior_high_20", "prior_high_48", "prior_high_96",
                   "research_atr_trail_2_0"):
        assert column in result.columns
    assert result["ema50"].notna().any()
    assert result["ema200"].notna().any()


def test_volume_baseline_excludes_current_observation():
    data = sample_candles(30)
    result = MODULE.build_ohlcv_features(data)
    expected = data["close"].shift(1).mul(data["volume"].shift(1)).rolling(20, min_periods=10).mean().iloc[-1]
    assert result.loc[29, "quote_volume_mean20"] == pytest.approx(expected)


def test_breakout_reference_excludes_current_candle():
    data = sample_candles(110)
    data.loc[109, "high"] = 10000
    result = MODULE.build_ohlcv_features(data)
    assert result.loc[109, "prior_high_20"] < 10000


def test_trade_flow_is_signed_executed_notional_and_rejects_unverified_sides():
    trades = pd.DataFrame({
        "timestamp": [1, 2, 3],
        "price": [10.0, 10.0, 11.0],
        "amount": [2.0, 1.0, 1.0],
        "side": ["buy", "sell", "buy"],
    })
    result = MODULE.build_trade_flow_features(trades)
    assert result["signed_notional"].tolist() == [20.0, -10.0, 11.0]
    assert result["cvd"].tolist() == [20.0, 10.0, 21.0]
    bad = trades.copy()
    bad["side"] = ["unknown", "sell", "buy"]
    with pytest.raises(ValueError):
        MODULE.build_trade_flow_features(bad)


def test_missing_trade_data_is_unknown_not_obv_or_positive():
    features = MODULE.build_ohlcv_features(sample_candles())
    availability = MODULE.feature_availability(features)
    assert availability["spot_cvd"] == "unknown"
    assert availability["rvol20"] == "available"


def test_bad_ohlcv_schema_fails_closed():
    with pytest.raises(ValueError):
        MODULE.build_ohlcv_features(pd.DataFrame({"close": [1, 2]}))



def test_time_of_day_rvol_compares_same_utc_bucket_and_excludes_current_bar():
    rows = []
    for day in range(6):
        for hour in range(24):
            volume = 100.0
            if day == 5 and hour == 5:
                volume = 300.0
            rows.append({
                "timestamp": (day * 24 + hour) * 3_600_000,
                "open": 10.0, "high": 10.1, "low": 9.9,
                "close": 10.0, "volume": volume,
            })
    result = MODULE.build_ohlcv_features(pd.DataFrame(rows))
    last = result.iloc[-19]  # day 5, 05:00 UTC
    assert last["time_of_day_quote_volume_median"] == pytest.approx(1000.0)
    assert last["time_of_day_rvol"] == pytest.approx(3.0)


def test_support_spring_and_higher_low_features_use_confirmed_past_only():
    n = 280
    close = np.full(n, 100.0)
    low = np.full(n, 99.0)
    high = np.full(n, 101.0)
    volume = np.full(n, 1000.0)
    # Create two separated confirmed pivot lows, the latter higher.
    low[250] = 95.0
    low[251] = 98.0
    low[252] = 99.0
    low[260] = 97.0
    low[261] = 98.0
    low[262] = 99.0
    # Latest bar sweeps the previous 20-bar support and reclaims it.
    low[-1] = 96.0
    close[-1] = 100.0
    frame = pd.DataFrame({
        "timestamp": np.arange(n, dtype=np.int64) * 3_600_000,
        "open": close, "high": high, "low": low,
        "close": close, "volume": volume,
    })
    result = MODULE.build_ohlcv_features(frame)
    assert bool(result.iloc[-1]["spring_reclaim_20"]) is True
    assert bool(result.iloc[-1]["support_defended_20"]) is True
    # Pivot confirmation at row i can only depend on candles up to i.
    prefix = MODULE.build_ohlcv_features(frame.iloc[:270])
    assert bool(prefix.iloc[-1]["higher_lows_confirmed"]) is True
    altered = frame.copy()
    altered.loc[270:, ["open", "high", "low", "close", "volume"]] *= 2
    changed_prefix = MODULE.build_ohlcv_features(altered.iloc[:270])
    assert prefix.iloc[-1]["higher_lows_confirmed"] == changed_prefix.iloc[-1]["higher_lows_confirmed"]


def test_feature_builder_includes_rsi_macd_base_support_and_price_discovery_context():
    result = MODULE.build_ohlcv_features(sample_candles(300))
    for column in ("rsi14", "macd_line", "macd_signal", "macd_histogram",
                   "true_range_pct", "close_location_value", "upper_wick_pct",
                   "lower_wick_pct", "base_range_width_48_pct", "prior_base_range_width_48_pct",
                   "accumulated_quote_volume_48", "support_test_count_48",
                   "bbw_squeeze_duration_bars", "breakout_retest_20",
                   "prior_ath", "ath_price_discovery"):
        assert column in result.columns
    assert result["rsi14"].dropna().between(0, 100).all()


def test_base_duration_is_separate_from_bollinger_squeeze_duration():
    result = MODULE.build_ohlcv_features(sample_candles(320))
    assert "base_range_percentile100" in result.columns
    assert "base_duration_48_bars" in result.columns
    assert result["base_duration_48_bars"].ge(0).all()


def test_feature_availability_describes_latest_decision_row_not_any_historical_row():
    frame = MODULE.build_ohlcv_features(sample_candles(260))
    frame.loc[frame.index[-1], "rvol20"] = np.nan
    availability = MODULE.feature_availability(frame)
    assert availability["rvol20"] == "unknown"
    frame.loc[frame.index[-1], "rvol20"] = 2.0
    availability = MODULE.feature_availability(frame)
    assert availability["rvol20"] == "available"
