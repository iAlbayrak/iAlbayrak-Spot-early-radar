"""Shared point-in-time technical primitives used by scan and backtest.

These functions are deliberately small and deterministic. They are not a calibrated
probability model and never interact with trading/order APIs.
"""
from __future__ import annotations
import math


def valid_number(value):
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def relative_strength_points(relative_4h, relative_30d=None, relative_60d=None, relative_90d=None):
    """Reward persistent relative strength more than a single 4h burst."""
    long_values = [v for v in (relative_30d, relative_60d, relative_90d) if valid_number(v)]
    if len(long_values) >= 2 and sum(float(v) > 0 for v in long_values) >= 2:
        return 5, "multiweek_relative_strength"
    if valid_number(relative_4h) and float(relative_4h) > 2:
        return 1, "short_horizon_relative_strength_only"
    return 0, "no_relative_strength_bonus"


def early_setup_points(relative_4h, compression, breakout_confirmed,
                       relative_30d=None, relative_60d=None, relative_90d=None):
    points, evidence = relative_strength_points(
        relative_4h, relative_30d, relative_60d, relative_90d
    )
    if compression:
        points += 3
        evidence += ["nonoverlap_range_contraction"] if isinstance(evidence, list) else ["nonoverlap_range_contraction"]
    if breakout_confirmed:
        points += 2
        evidence += ["volume_confirmed_breakout"] if isinstance(evidence, list) else ["volume_confirmed_breakout"]
    return points, evidence


def base_momentum_signal(close, ema20, ema50, rsi, relative_volume, open_price, prior_high):
    """Common simple baseline trigger; caller must supply closed-candle values."""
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
