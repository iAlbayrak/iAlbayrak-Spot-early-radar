"""Point-in-time OHLCV and executed-trade feature primitives for Spot Radar v2.

This module is research-only. It does not score candidates, send alerts, or place orders.
Callers must pass CLOSED candles only and preserve exchange/source timestamps.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
import pandas as pd


REQUIRED_OHLCV = {"timestamp", "open", "high", "low", "close", "volume"}


def _safe_div(numerator, denominator):
    denominator = denominator.replace(0, np.nan) if hasattr(denominator, "replace") else denominator
    return numerator / denominator


def build_ohlcv_features(candles: pd.DataFrame) -> pd.DataFrame:
    """Build deterministic features using only the supplied candle and its past.

    Input columns: timestamp, open, high, low, close, volume. Optional:
    quote_volume, trade_count. Timestamp must be UTC epoch milliseconds or a
    pandas datetime-like value. Input must already exclude the still-open bar.
    """
    missing = REQUIRED_OHLCV - set(candles.columns)
    if missing:
        raise ValueError(f"missing required OHLCV columns: {sorted(missing)}")
    d = candles.copy().sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume"):
        d[col] = pd.to_numeric(d[col], errors="coerce")
    d = d.dropna(subset=["open", "high", "low", "close", "volume"]).reset_index(drop=True)
    if (d[["open", "high", "low", "close", "volume"]] < 0).any().any():
        raise ValueError("OHLCV values cannot be negative")
    if (d["close"] <= 0).any():
        raise ValueError("close must be positive")

    d["quote_volume"] = (
        pd.to_numeric(d["quote_volume"], errors="coerce")
        if "quote_volume" in d else d["close"] * d["volume"]
    )
    d["quote_volume"] = d["quote_volume"].fillna(d["close"] * d["volume"])
    # Compare each UTC intraday bucket only with earlier observations from the
    # same bucket. This prevents a high-volume Asian-session bar being judged
    # against unrelated US-session hours.
    if pd.api.types.is_numeric_dtype(d["timestamp"]):
        utc_ts = pd.to_datetime(d["timestamp"], unit="ms", utc=True, errors="coerce")
    else:
        utc_ts = pd.to_datetime(d["timestamp"], utc=True, errors="coerce")
    utc_bucket = utc_ts.dt.hour * 60 + utc_ts.dt.minute
    d["time_of_day_quote_volume_median"] = d.groupby(utc_bucket, sort=False)["quote_volume"].transform(
        lambda series: series.shift(1).rolling(20, min_periods=5).median()
    )
    d["time_of_day_rvol"] = _safe_div(
        d["quote_volume"], d["time_of_day_quote_volume_median"]
    )
    d["return_1bar_pct"] = d["close"].pct_change() * 100.0
    d["return_4bar_pct"] = d["close"].pct_change(4) * 100.0

    previous_close = d["close"].shift(1)
    true_range = pd.concat(
        [d["high"] - d["low"], (d["high"] - previous_close).abs(),
         (d["low"] - previous_close).abs()], axis=1
    ).max(axis=1)
    d["atr14"] = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    d["atr_pct"] = d["atr14"] / d["close"] * 100.0
    d["true_range_pct"] = true_range / d["close"] * 100.0
    candle_range = (d["high"] - d["low"]).replace(0, np.nan)
    d["close_location_value"] = ((d["close"] - d["low"]) - (d["high"] - d["close"])) / candle_range
    d["upper_wick_pct"] = (d["high"] - d[["open", "close"]].max(axis=1)) / d["close"] * 100.0
    d["lower_wick_pct"] = (d[["open", "close"]].min(axis=1) - d["low"]) / d["close"] * 100.0

    # Wilder RSI and standard MACD are supporting momentum context, not standalone entries.
    delta = d["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = _safe_div(gain, loss)
    d["rsi14"] = 100.0 - (100.0 / (1.0 + rs))
    d.loc[(loss == 0) & (gain > 0), "rsi14"] = 100.0
    d.loc[(loss == 0) & (gain == 0), "rsi14"] = 50.0
    ema12 = d["close"].ewm(span=12, adjust=False, min_periods=12).mean()
    ema26 = d["close"].ewm(span=26, adjust=False, min_periods=26).mean()
    d["macd_line"] = ema12 - ema26
    d["macd_signal"] = d["macd_line"].ewm(span=9, adjust=False, min_periods=9).mean()
    d["macd_histogram"] = d["macd_line"] - d["macd_signal"]

    # Volume baselines are shifted: the current observation never enters its own baseline.
    d["quote_volume_mean20"] = d["quote_volume"].shift(1).rolling(20, min_periods=10).mean()
    d["rvol20"] = _safe_div(d["quote_volume"], d["quote_volume_mean20"])
    qv_mean = d["quote_volume"].shift(1).rolling(50, min_periods=20).mean()
    qv_std = d["quote_volume"].shift(1).rolling(50, min_periods=20).std(ddof=0)
    d["quote_volume_z50"] = _safe_div(d["quote_volume"] - qv_mean, qv_std)
    if "trade_count" in d:
        tc = pd.to_numeric(d["trade_count"], errors="coerce")
        tc_mean = tc.shift(1).rolling(50, min_periods=20).mean()
        tc_std = tc.shift(1).rolling(50, min_periods=20).std(ddof=0)
        d["trade_count_z50"] = _safe_div(tc - tc_mean, tc_std)
    else:
        d["trade_count_z50"] = np.nan

    # Bollinger bandwidth and its rolling percentile.
    middle = d["close"].rolling(20, min_periods=20).mean()
    deviation = d["close"].rolling(20, min_periods=20).std(ddof=0)
    upper, lower = middle + 2 * deviation, middle - 2 * deviation
    d["bbw20"] = _safe_div(upper - lower, middle)
    d["bbw_percentile100"] = d["bbw20"].rolling(100, min_periods=40).rank(pct=True)
    squeeze = d["bbw_percentile100"] <= 0.20
    squeeze_groups = (~squeeze.fillna(False)).cumsum()
    d["bbw_squeeze_duration_bars"] = squeeze.fillna(False).groupby(squeeze_groups).cumsum()

    # Base/range and repeated support interaction are descriptive accumulation features.
    for window in (24, 48, 96):
        rolling_high = d["high"].rolling(window, min_periods=window).max()
        rolling_low = d["low"].rolling(window, min_periods=window).min()
        d[f"base_range_width_{window}_pct"] = (rolling_high - rolling_low) / d["close"] * 100.0
        d[f"accumulated_quote_volume_{window}"] = d["quote_volume"].rolling(window, min_periods=window).sum()
    prior_support_48 = d["low"].shift(1).rolling(48, min_periods=48).min()
    support_test = (
        (d["low"] <= prior_support_48 * 1.01) & (d["close"] >= prior_support_48)
    )
    d["support_test_count_48"] = support_test.fillna(False).rolling(48, min_periods=1).sum()
    base_width_pct = d["base_range_width_48_pct"]
    base_width_percentile = base_width_pct.rolling(100, min_periods=40).rank(pct=True)
    d["base_range_percentile100"] = base_width_percentile
    d["prior_base_range_width_48_pct"] = d["base_range_width_48_pct"].shift(1)
    base_compressed = base_width_percentile <= 0.20
    base_groups = (~base_compressed.fillna(False)).cumsum()
    d["base_duration_48_bars"] = base_compressed.fillna(False).groupby(base_groups).cumsum()

    # Wilder directional movement / ADX(14).
    up_move = d["high"].diff()
    down_move = -d["low"].diff()
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=d.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=d.index)
    smoothed_tr = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    plus_di = 100.0 * _safe_div(plus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean(), smoothed_tr)
    minus_di = 100.0 * _safe_div(minus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean(), smoothed_tr)
    dx = 100.0 * _safe_div((plus_di - minus_di).abs(), plus_di + minus_di)
    d["plus_di14"] = plus_di
    d["minus_di14"] = minus_di
    d["adx14"] = dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()

    typical = (d["high"] + d["low"] + d["close"]) / 3.0
    d["vwap24"] = _safe_div(
        (typical * d["volume"]).rolling(24, min_periods=12).sum(),
        d["volume"].rolling(24, min_periods=12).sum()
    )
    d["price_volume_efficiency"] = _safe_div(
        d["return_1bar_pct"].abs(), d["quote_volume"]
    )

    # Prior N-bar resistance/support excludes the current candle.
    for window in (20, 48, 96):
        d[f"prior_high_{window}"] = d["high"].shift(1).rolling(window, min_periods=window).max()
        d[f"prior_low_{window}"] = d["low"].shift(1).rolling(window, min_periods=window).min()
        d[f"breakout_{window}"] = d["close"] > d[f"prior_high_{window}"]
        d[f"breakdown_{window}"] = d["close"] < d[f"prior_low_{window}"]

    # Support defense and spring/reclaim are computed against prior bars only.
    prior_low_20 = d["prior_low_20"]
    d["support_defended_20"] = (
        (d["low"] <= prior_low_20 * 1.01) & (d["close"] > prior_low_20)
    )
    d["spring_reclaim_20"] = (
        (d["low"] < prior_low_20) & (d["close"] > prior_low_20)
    )
    prior_breakout_level = d["prior_high_20"].shift(1)
    d["breakout_retest_20"] = (
        d["breakout_20"].shift(1).fillna(False)
        & (d["low"] <= prior_breakout_level * 1.01)
        & (d["close"] >= prior_breakout_level)
    )
    d["prior_ath"] = d["high"].shift(1).cummax()
    d["ath_price_discovery"] = d["close"] > d["prior_ath"]

    # A pivot low is only confirmed after two right-hand bars have closed.
    # Store the confirmation on the current bar to avoid centered-window leakage.
    confirmed_pivot_lows = []
    latest_pivot_values = []
    for i in range(len(d)):
        if i >= 4:
            pivot_idx = i - 2
            window = d["low"].iloc[pivot_idx - 2 : pivot_idx + 3]
            pivot_value = float(d["low"].iloc[pivot_idx])
            if pivot_value == float(window.min()) and int((window == pivot_value).sum()) == 1:
                latest_pivot_values.append(pivot_value)
        confirmed_pivot_lows.append(
            len(latest_pivot_values) >= 2
            and latest_pivot_values[-1] > latest_pivot_values[-2]
        )
    d["higher_lows_confirmed"] = confirmed_pivot_lows
    d["adx_di_bullish"] = (d["plus_di14"] > d["minus_di14"]) & d["adx14"].notna()

    d["ema50"] = d["close"].ewm(span=50, adjust=False, min_periods=50).mean()
    d["ema200"] = d["close"].ewm(span=200, adjust=False, min_periods=200).mean()
    # ATR levels are research comparisons only, not executable orders or a replacement for structure.
    for multiple in (1.5, 2.0, 2.5, 3.0):
        label = str(multiple).replace(".", "_")
        d[f"research_atr_trail_{label}"] = d["close"] - multiple * d["atr14"]
    return d


def build_trade_flow_features(trades: pd.DataFrame) -> pd.DataFrame:
    """Calculate executed-trade signed notional; requires aggressor-side semantics.

    Required columns: timestamp, price, amount, side where side is the taker/
    aggressor side ('buy' or 'sell'). If the venue's side semantics are unknown,
    do not call this function or label its output Spot CVD.
    """
    required = {"timestamp", "price", "amount", "side"}
    missing = required - set(trades.columns)
    if missing:
        raise ValueError(f"missing required trade columns: {sorted(missing)}")
    d = trades.copy().sort_values("timestamp").reset_index(drop=True)
    d["price"] = pd.to_numeric(d["price"], errors="coerce")
    d["amount"] = pd.to_numeric(d["amount"], errors="coerce")
    side = d["side"].astype(str).str.lower()
    if not side.isin({"buy", "sell"}).all():
        raise ValueError("trade side must be verified aggressor-side buy/sell")
    if d[["price", "amount"]].isna().any().any() or (d[["price", "amount"]] <= 0).any().any():
        raise ValueError("trade price and amount must be positive numeric values")
    d["signed_notional"] = d["price"] * d["amount"] * np.where(side == "buy", 1.0, -1.0)
    d["cvd"] = d["signed_notional"].cumsum()
    d["buy_notional"] = np.where(side == "buy", d["price"] * d["amount"], 0.0)
    d["sell_notional"] = np.where(side == "sell", d["price"] * d["amount"], 0.0)
    rolling_buy = d["buy_notional"].rolling(100, min_periods=20).sum()
    rolling_sell = d["sell_notional"].rolling(100, min_periods=20).sum()
    d["taker_buy_sell_ratio_100"] = _safe_div(rolling_buy, rolling_sell)
    d["cvd_change_100"] = d["cvd"] - d["cvd"].shift(100)
    return d


def feature_availability(features: pd.DataFrame, trade_flow: Optional[pd.DataFrame] = None) -> dict:
    """Return explicit availability states; absence is never interpreted as positive."""
    result = {}
    latest = features.iloc[-1] if not features.empty else pd.Series(dtype="object")
    for name in ("rvol20", "time_of_day_rvol", "quote_volume_z50", "trade_count_z50", "bbw20",
                 "bbw_percentile100", "adx14", "plus_di14", "minus_di14",
                 "vwap24", "ema50", "ema200", "rsi14", "macd_histogram",
                 "base_range_width_48_pct", "prior_base_range_width_48_pct", "base_range_percentile100", "base_duration_48_bars",
                 "support_test_count_48", "bbw_squeeze_duration_bars", "breakout_retest_20",
                 "ath_price_discovery"):
        result[name] = "available" if name in latest.index and pd.notna(latest[name]) else "unknown"
    latest_flow = trade_flow.iloc[-1] if trade_flow is not None and not trade_flow.empty else None
    result["spot_cvd"] = (
        "available" if latest_flow is not None and "cvd_change_100" in latest_flow.index
        and pd.notna(latest_flow["cvd_change_100"]) else "unknown"
    )
    result["taker_buy_sell_ratio"] = (
        "available" if latest_flow is not None and "taker_buy_sell_ratio_100" in latest_flow.index
        and pd.notna(latest_flow["taker_buy_sell_ratio_100"]) else "unknown"
    )
    return result
