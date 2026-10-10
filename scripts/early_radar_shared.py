"""Shared point-in-time technical primitives used by scan and backtest."""
from __future__ import annotations
import math


def valid_number(value):
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def relative_strength_points(relative_4h, relative_30d=None, relative_60d=None, relative_90d=None):
    """Reward persistent relative strength more than a single 4h burst."""
    long_values = [float(v) for v in (relative_30d, relative_60d, relative_90d) if valid_number(v)]
    if len(long_values) >= 2 and sum(v > 0 for v in long_values) >= 2:
        return 5, "multiweek_relative_strength"
    if valid_number(relative_4h) and float(relative_4h) > 2:
        return 1, "short_horizon_relative_strength_only"
    return 0, "no_relative_strength_bonus"


def early_setup_points(relative_4h, compression, breakout_confirmed,
                       relative_30d=None, relative_60d=None, relative_90d=None):
    points, evidence = relative_strength_points(
        relative_4h, relative_30d, relative_60d, relative_90d
    )
    reasons = [evidence] if evidence != "no_relative_strength_bonus" else []
    if compression:
        points += 3
        reasons.append("nonoverlap_range_contraction")
    if breakout_confirmed:
        points += 2
        reasons.append("volume_confirmed_breakout")
    return points, reasons


def base_momentum_signal(close, ema20, ema50, rsi, relative_volume, open_price, prior_high):
    """Common baseline trigger; caller supplies only closed-candle values."""
    values = (close, ema20, ema50, rsi, relative_volume, open_price, prior_high)
    if not all(valid_number(v) for v in values):
        return False
    return bool(
        close > ema20 > ema50
        and 45 <= rsi <= 68
        and relative_volume >= 1.5
        and close > open_price
        and close >= prior_high * 0.975
        and close <= prior_high * 1.025
    )


def obv_flow_metrics(frame, window=20):
    """Return normalized signed-volume flow and a conservative accumulation watch.

    This is an OHLCV-derived OBV proxy, not trade-level CVD or proof of whale buying.
    The flow ratio is signed volume divided by total volume in the recent window.
    """
    if frame is None or len(frame) < window + 1:
        return {"obv_flow_ratio": None, "obv_price_return_pct": None, "obv_accumulation_watch": False}
    close = frame["close"].astype(float)
    volume = frame["volume"].astype(float).clip(lower=0)
    signed = close.diff().fillna(0).apply(lambda value: 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)) * volume
    recent_signed = float(signed.tail(window).sum())
    recent_volume = float(volume.tail(window).sum())
    flow = recent_signed / recent_volume if recent_volume > 0 else None
    start = float(close.iloc[-window - 1])
    price_return = (float(close.iloc[-1]) / start - 1.0) * 100 if start > 0 else None
    watch = bool(valid_number(flow) and valid_number(price_return) and float(flow) >= 0.20 and -2.0 <= float(price_return) <= 4.0)
    return {"obv_flow_ratio": round(float(flow), 4) if valid_number(flow) else None,
            "obv_price_return_pct": round(float(price_return), 3) if valid_number(price_return) else None,
            "obv_accumulation_watch": watch}
