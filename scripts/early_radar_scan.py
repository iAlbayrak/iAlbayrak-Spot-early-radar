"""Read-only technical screening for spot early-move research; never places orders."""
from __future__ import annotations
import csv, json, math, os, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import ccxt
import pandas as pd
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from early_radar_shared import early_setup_points as shared_early_setup_points, obv_flow_metrics
from market_universe import is_leveraged_product, is_non_crypto_wrapped_symbol, select_rotating_scan_universe
from scan_batching import select_universe_batch
from discovery_replay import (build_ohlcv_snapshot_rows, build_scan_universe_audit,
                               rolling_change_pct, rolling_peak_from_trough_pct, update_symbol_price_history)


def is_equity_linked_symbol(symbol):
    """Compatibility alias for tests/reports; includes MEXC's ON share wrappers."""
    return is_non_crypto_wrapped_symbol(symbol) or is_leveraged_product(symbol)


def is_commodity_linked_symbol(symbol):
    base = str(symbol or "").split("/")[0].upper()
    return any(token in base for token in ("XAUT", "PAXG", "GOLD"))


ROOT=Path(__file__).resolve().parents[1]
SETTINGS=json.loads((ROOT/"config/settings.json").read_text(encoding="utf-8"))
RULES=json.loads((ROOT/"config/early_radar_rules.json").read_text(encoding="utf-8"))
REPORTS=ROOT/"reports"
TFS=["1h","4h","1d"]

def ok(x):
    try: return x is not None and math.isfinite(float(x))
    except (TypeError,ValueError): return False

def candles(ex,symbol,tf,limit):
    rows=ex.fetch_ohlcv(symbol,timeframe=tf,limit=limit)
    if not rows: return pd.DataFrame()
    d=pd.DataFrame(rows,columns=["ts","open","high","low","close","volume"])
    d=d[d.ts+ex.parse_timeframe(tf)*1000<=ex.milliseconds()].copy()
    for c in ["open","high","low","close","volume"]: d[c]=pd.to_numeric(d[c],errors="coerce")
    return d.dropna().drop_duplicates("ts").sort_values("ts").reset_index(drop=True)

def features(d):
    d=d.copy(); c=d.close; p=c.shift(1)
    tr=pd.concat([d.high-d.low,(d.high-p).abs(),(d.low-p).abs()],axis=1).max(axis=1)
    d["atr"]=tr.rolling(14,min_periods=14).mean()
    for n in [5,9,13,20,21,34,50,200]: d[f"ema{n}"]=c.ewm(span=n,adjust=False).mean()
    delta=c.diff(); gain=delta.clip(lower=0).ewm(alpha=1/14,min_periods=14,adjust=False).mean()
    loss=(-delta.clip(upper=0)).ewm(alpha=1/14,min_periods=14,adjust=False).mean()
    d["rsi"]=100-100/(1+gain/loss.replace(0,float("nan")))
    # RSI edge cases: no losses means 100; no gains means 0; flat series means 50.
    d.loc[(loss==0)&(gain>0),"rsi"]=100
    d.loc[(gain==0)&(loss>0),"rsi"]=0
    d.loc[(gain==0)&(loss==0),"rsi"]=50
    # Compare current closed candle with previous candles, excluding itself.
    d["volavg"]=d.volume.shift(1).rolling(20,min_periods=10).mean()
    d["vr"]=d.volume/d.volavg.replace(0,float("nan"))
    d["priorhigh"]=d.high.shift(1).rolling(20,min_periods=10).max()
    d["priorlow"]=d.low.shift(1).rolling(20,min_periods=10).min()
    d["range_pct"]=(d.high.rolling(20,min_periods=10).max()-d.low.rolling(20,min_periods=10).min())/c.replace(0,float("nan"))*100
    d["range_pct_prev"]=d["range_pct"].shift(20)  # compare non-overlapping windows
    # Longer base: spot moves often develop over several days, not only the last 20 hours.
    d["base_range_pct"]=(d.high.rolling(72,min_periods=48).max()-d.low.rolling(72,min_periods=48).min())/c.replace(0,float("nan"))*100
    d["base_range_pct_prev"]=d["base_range_pct"].shift(72)
    # Daily-frame callers use these 30/60-bar windows as multi-week base context.
    d["range_30bar_pct"]=(d.high.rolling(30,min_periods=24).max()-d.low.rolling(30,min_periods=24).min())/c.replace(0,float("nan"))*100
    d["range_30bar_pct_prev"]=d["range_30bar_pct"].shift(30)
    d["range_60bar_pct"]=(d.high.rolling(60,min_periods=48).max()-d.low.rolling(60,min_periods=48).min())/c.replace(0,float("nan"))*100
    for bars, label in [(30, "ret_30d"), (60, "ret_60d"), (90, "ret_90d")]:
        d[label]=(c/c.shift(bars)-1)*100
    d["upperwick"]=(d.high-pd.concat([d.open,c],axis=1).max(axis=1))/d.open.replace(0,float("nan"))*100
    return d

def calculate_score(structure, confirmation, entry, regime_score):
    """Normalize the live ranking score with price structure as the dominant family.

    Structure is intentionally weighted more heavily than volume. Volume confirms
    participation and liquidity, but total candle volume alone cannot distinguish
    buying from selling pressure.
    """
    raw = structure * 1.7 + confirmation + entry + regime_score
    # Keep the diagnostic ranking score below saturation for normal setups so
    # bullish/bearish regime context can still change the ordering.
    return round(max(0, min(100, raw / 70 * 100)), 1)


def technical_pattern_assessment(frame):
    """Describe closed-candle formations only; no Fibonacci, SAR or heuristic Libra layer."""
    if frame is None or len(frame) < 60:
        return {"points": 0, "candlestick_patterns": [],
                "head_shoulders_state": "unknown",
                "inverse_head_shoulders_state": "unknown",
                "reasons": ["technical_pattern_history_insufficient"]}
    d = frame.tail(120).reset_index(drop=True).copy()
    close = d.close.astype(float).to_list()
    high = d.high.astype(float).to_list()
    low = d.low.astype(float).to_list()
    opn = d.open.astype(float).to_list()
    n = len(d)

    body = abs(close[-1] - opn[-1])
    lower_wick = min(opn[-1], close[-1]) - low[-1]
    upper_wick = high[-1] - max(opn[-1], close[-1])
    patterns = []
    if (close[-2] < opn[-2] and close[-1] > opn[-1]
            and opn[-1] <= close[-2] and close[-1] >= opn[-2]):
        patterns.append("bullish_engulfing")
    if body > 0 and lower_wick >= 2 * body and upper_wick <= 1.2 * body and close[-1] >= opn[-1]:
        patterns.append("hammer")
    if body == 0 and lower_wick > 0 and upper_wick == 0:
        patterns.append("doji_lower_rejection")

    # Pivot patterns are descriptive only, not independent trade triggers.
    peaks = [i for i in range(2, n - 2)
             if high[i] > max(high[i-2:i]) and high[i] >= max(high[i+1:i+3])]
    troughs = [i for i in range(2, n - 2)
               if low[i] < min(low[i-2:i]) and low[i] <= min(low[i+1:i+3])]
    hs_state, ihs_state = "not_detected", "not_detected"
    if len(peaks) >= 3:
        p1, p2, p3 = peaks[-3:]
        shoulders_close = abs(high[p1] - high[p3]) / max(high[p1], high[p3]) <= 0.04
        shoulders_spaced = (p2 - p1) >= 3 and (p3 - p2) >= 3
        head_higher = high[p2] >= max(high[p1], high[p3]) * 1.02
        between = [low[i] for i in troughs if p1 < i < p3]
        neckline = sum(between) / len(between) if len(between) >= 2 else None
        if shoulders_close and shoulders_spaced and head_higher:
            hs_state = "breakdown_confirmed" if neckline is not None and close[-1] < neckline else "forming"
    if len(troughs) >= 3:
        p1, p2, p3 = troughs[-3:]
        shoulders_close = abs(low[p1] - low[p3]) / max(abs(low[p1]), abs(low[p3]), 1e-12) <= 0.04
        shoulders_spaced = (p2 - p1) >= 3 and (p3 - p2) >= 3
        head_lower = low[p2] <= min(low[p1], low[p3]) * 0.98
        between = [high[i] for i in peaks if p1 < i < p3]
        neckline = sum(between) / len(between) if len(between) >= 2 else None
        if shoulders_close and shoulders_spaced and head_lower:
            ihs_state = "breakout_confirmed" if neckline is not None and close[-1] > neckline else "forming"

    reasons = []
    if patterns:
        reasons.append("bullish_candlestick:" + ",".join(patterns))
    if ihs_state == "breakout_confirmed":
        reasons.append("inverse_head_shoulders_neckline_breakout")
    if hs_state == "breakdown_confirmed":
        reasons.append("head_shoulders_neckline_breakdown_risk")
    points = int(bool(patterns)) + (2 if ihs_state == "breakout_confirmed" else 0)
    return {"points": points, "candlestick_patterns": patterns,
            "head_shoulders_state": hs_state,
            "inverse_head_shoulders_state": ihs_state, "reasons": reasons}


def is_price_extended(return_1h, return_4h, breakout_state="not_ready"):
    """Detect price extension from price movement/structure, never from high volume alone."""
    return bool(
        breakout_state == "confirmed_extended"
        or (ok(return_1h) and abs(float(return_1h)) > 12.0)
        or (ok(return_4h) and float(return_4h) >= 20.0)
    )


def assess_breakout(price, resistance, prior_high, volume_ratio, return_1h, return_4h, atr, upper_wick_pct):
    """Classify breakout readiness from closed candles only; no intrabar/look-ahead data."""
    if not all(ok(v) for v in (price, resistance, volume_ratio, return_1h, atr)) or price <= 0 or resistance <= 0:
        return {"state": "unknown", "score": 0, "distance_to_resistance_pct": None,
                "confirmed": False, "approaching": False, "retest": False,
                "reasons": ["breakout_data_incomplete"]}
    distance = (float(resistance) / float(price) - 1.0) * 100.0
    confirmed_raw = bool(price > resistance and volume_ratio >= 1.5 and return_1h > 0)
    confirmed_extended = bool(confirmed_raw and distance < -3.0)
    confirmed = bool(confirmed_raw and not confirmed_extended)
    approaching = bool(0 <= distance <= 2.0 and volume_ratio >= 1.0 and return_1h >= -0.5
                       and (not ok(upper_wick_pct) or upper_wick_pct <= 3.0))
    retest = bool(-1.5 <= distance < 0 and volume_ratio >= 0.8 and return_1h >= -1.0
                  and (not ok(return_4h) or return_4h > -5.0))
    if confirmed_extended:
        state, score, reasons = "confirmed_extended", 0, ["breakout_confirmed_but_price_extended_over_3pct_above_resistance"]
    elif confirmed:
        state, score, reasons = "confirmed", 5, ["breakout_confirmed_closed_candle_volume"]
    elif approaching:
        state, score, reasons = "approaching", 5, ["resistance_within_2pct_volume_support"]
    elif retest:
        state, score, reasons = "retest_watch", 3, ["breakout_level_retest_watch"]
    else:
        state, score, reasons = "not_ready", 0, []
    return {"state": state, "score": score, "distance_to_resistance_pct": round(distance, 2),
            "confirmed": confirmed, "approaching": approaching, "retest": retest,
            "reasons": reasons}


def assess_recent_breakout_window(frame, lookback=4):
    """Find the newest valid breakout among recent closed 1h candles.

    A 3-hour scanner must not require the breakout to occur on the single most
    recent 1h candle. Each candidate candle is evaluated only against information
    available before that candle, then the current price must still be holding the
    breakout area.
    """
    if frame is None or len(frame) < 55:
        return {"state": "not_ready", "age_bars": None, "resistance": None,
                "reasons": ["recent_breakout_history_insufficient"]}
    d = frame.reset_index(drop=True)
    start = max(1, len(d) - int(max(1, lookback)))
    for idx in range(len(d) - 1, start - 1, -1):
        prior = d.iloc[max(0, idx - 48):idx]
        if len(prior) < 20:
            continue
        resistance = float(prior["high"].max())
        support = float(prior["low"].min())
        row = d.iloc[idx]
        previous_close = float(d.iloc[idx - 1]["close"])
        ret1 = (float(row["close"]) / previous_close - 1.0) * 100.0 if previous_close > 0 else None
        state = assess_breakout(
            float(row["close"]), resistance,
            float(prior["high"].tail(20).max()),
            float(row["vr"]) if ok(row.get("vr")) else None,
            ret1, None,
            float(row["atr"]) if ok(row.get("atr")) else float(row["close"]) * 0.03,
            float(row["upperwick"]) if ok(row.get("upperwick")) else None,
        )
        if state["state"] in {"confirmed", "confirmed_extended"}:
            age_bars = len(d) - 1 - idx
            current_close = float(d.iloc[-1]["close"])
            # Do not revive a breakout that has already failed back through the
            # level. A small tolerance allows normal post-breakout retests.
            if current_close >= resistance * 0.985:
                # Reclassify using the CURRENT close, not only the historical
                # breakout candle. Otherwise a breakout that ran 5-10% between
                # 3-hour scans could still be mislabeled as a fresh entry.
                current_distance_pct = (resistance / current_close - 1.0) * 100.0
                if current_close < resistance:
                    current_state = {
                        **state, "state": "retest_watch", "score": 3,
                        "confirmed": False, "approaching": False, "retest": True,
                        "reasons": ["recent_breakout_retesting_near_resistance"],
                    }
                elif current_distance_pct < -3.0:
                    current_state = {
                        **state, "state": "confirmed_extended", "score": 0,
                        "confirmed": False, "approaching": False, "retest": False,
                        "reasons": ["recent_breakout_now_more_than_3pct_extended"],
                    }
                else:
                    current_state = {
                        **state, "state": "confirmed", "score": 5,
                        "confirmed": True, "approaching": False, "retest": False,
                    }
                return {
                    **current_state, "age_bars": age_bars, "resistance": resistance,
                    "support": support, "breakout_index": idx,
                    "confirmation_volume_ratio": float(row["vr"]) if ok(row.get("vr")) else None,
                    "confirmation_return_1h": ret1,
                    "current_distance_to_resistance_pct": round(current_distance_pct, 2),
                    "reasons": current_state.get("reasons", []) + [f"breakout_detected_within_last_{age_bars + 1}_closed_1h_bars"],
                }
    return {"state": "not_ready", "age_bars": None, "resistance": None, "reasons": []}


def _confirmed_swing_points(values, kind, left=2, right=2, min_prominence_pct=None):
    """Find closed-window local pivots with a minimum move away from the pivot."""
    if min_prominence_pct is None:
        min_prominence_pct = float(RULES.get("swing_pivot_min_prominence_pct", 0.6))
    points = []
    for i in range(left, len(values) - right):
        value = float(values[i])
        before = [float(v) for v in values[i-left:i]]
        after = [float(v) for v in values[i+1:i+right+1]]
        if kind == "low":
            is_pivot = value < min(before) and value <= min(after)
            prominence = (min(max(before), max(after)) / value - 1.0) * 100 if value > 0 else 0
        else:
            is_pivot = value > max(before) and value >= max(after)
            local_floor = max(min(before), min(after))
            prominence = (value / local_floor - 1.0) * 100 if local_floor > 0 else 0
        if is_pivot and prominence >= min_prominence_pct:
            points.append((i, value))
    return points


def _swing_sequence_assessment(values, kind, min_rises=2, tolerance_pct=0.35):
    """Compare the latest confirmed swing pivots, not arbitrary time-block extremes."""
    values = [float(v) for v in (values or []) if ok(v) and float(v) > 0]
    pivots = _confirmed_swing_points(values, kind)
    # A true higher-low / higher-high sequence must be monotonic across the
    # latest three confirmed pivots. Do not let an older rise outweigh a fresh
    # lower low / lower high in a four-pivot zig-zag.
    recent = pivots[-(min_rises + 1):]
    key = "rising_lows" if kind == "low" else "rising_highs"
    count_key = key + "_count"
    strength_key = key + "_strength_pct"
    if len(recent) < min_rises + 1:
        return {key: False, count_key: 0, strength_key: None,
                f"{kind}_pivot_count": len(pivots)}
    levels = [point[1] for point in recent]
    rises = sum(levels[i] > levels[i-1] * (1 + tolerance_pct / 100)
                for i in range(1, len(levels)))
    strength = (levels[-1] / levels[0] - 1) * 100 if levels[0] else None
    sequence_valid = rises == min_rises
    return {key: bool(sequence_valid and strength is not None and strength > 0),
            count_key: rises,
            strength_key: round(strength, 3) if strength is not None else None,
            f"{kind}_pivot_count": len(pivots)}


def rising_lows_assessment(lows, min_rises=2, tolerance_pct=0.35):
    """Detect successive higher confirmed swing lows on closed candles."""
    return _swing_sequence_assessment(lows, "low", min_rises, tolerance_pct)


def rising_highs_assessment(highs, min_rises=2, tolerance_pct=0.35):
    """Detect successive higher confirmed swing highs on closed candles."""
    return _swing_sequence_assessment(highs, "high", min_rises, tolerance_pct)




def assess_structure_health(frame_4h, relative_4h=None, relative_1d=None):
    """Detect confirmed 4h structure damage and persistent deterioration."""
    result = {"state": "healthy", "hard_break": False, "degrading": False,
              "warnings": [], "warning_count": 0, "latest_confirmed_swing_low": None}
    if frame_4h is None or len(frame_4h) < 12:
        result["state"] = "unknown"
        result["warnings"].append("insufficient_4h_structure_history")
        return result
    d = frame_4h.tail(36).reset_index(drop=True).copy()
    lows = [float(v) for v in d["low"].tolist() if ok(v) and float(v) > 0]
    pivots = _confirmed_swing_points(lows, "low")
    if pivots:
        latest_low = pivots[-1][1]
        result["latest_confirmed_swing_low"] = round(float(latest_low), 10)
        if len(pivots) >= 2 and latest_low < pivots[-2][1] * 0.9965:
            result["hard_break"] = True
            result["warnings"].append("4h_confirmed_lower_swing_low")
        if float(d.iloc[-1]["close"]) < latest_low * 0.997:
            result["hard_break"] = True
            result["warnings"].append("4h_close_below_confirmed_swing_low")
    if len(d) >= 5 and "vr" in d.columns:
        recent = d.tail(4)
        stalled = 0
        for i in range(1, len(recent)):
            row, prev = recent.iloc[i], recent.iloc[i - 1]
            change = (float(row["close"]) / float(prev["close"]) - 1.0) * 100 if float(prev["close"]) > 0 else 0
            if ok(row.get("vr")) and float(row["vr"]) >= 1.5 and change <= 0.25:
                stalled += 1
        if stalled >= 2:
            result["warnings"].append("persistent_4h_volume_without_price_progress")
    if len(d) >= 8:
        prior = d.iloc[-13:-1] if len(d) >= 13 else d.iloc[:-1]
        ceiling = float(prior["high"].max()) if len(prior) else 0
        if ceiling > 0:
            taps = 0
            for _, row in d.tail(5).iterrows():
                touched = float(row["high"]) >= ceiling * 0.99
                rejected = float(row["close"]) <= ceiling * 0.997
                wick = float(row.get("upperwick", 0) or 0)
                if touched and rejected and wick >= 1.2:
                    taps += 1
            if taps >= 3:
                result["warnings"].append("repeated_4h_resistance_rejection")
    if (ok(relative_4h) and float(relative_4h) <= -1.5
            and ok(relative_1d) and float(relative_1d) <= -1.0):
        result["warnings"].append("4h_and_daily_relative_strength_underperformance")
    result["warning_count"] = len(result["warnings"])
    result["degrading"] = result["warning_count"] >= 2 and not result["hard_break"]
    if result["hard_break"]:
        result["state"] = "broken"
    elif result["degrading"]:
        result["state"] = "degrading"
    elif result["warning_count"]:
        result["state"] = "caution"
    return result


def ema_alignment_assessment(frame_1h, frame_4h, frame_1d):
    """Research-only EMA alignment across closed 1h/4h/daily candles."""
    specs = (("1h", frame_1h, 5, 9, 13, 2),
             ("4h", frame_4h, 13, 21, 34, 3),
             ("1d", frame_1d, 9, 21, 50, 3))
    states = {}
    reasons = []
    score = 0
    for label, frame, fast_n, mid_n, slow_n, weight in specs:
        state = "unknown"
        if frame is not None and len(frame) >= 2:
            latest, previous = frame.iloc[-1], frame.iloc[-2]
            keys = (f"ema{fast_n}", f"ema{mid_n}", f"ema{slow_n}")
            vals = [latest.get(key) for key in keys]
            if all(ok(v) for v in vals):
                fast, mid, slow = map(float, vals)
                rising_fast = ok(previous.get(keys[0])) and fast > float(previous.get(keys[0]))
                if fast > mid > slow and float(latest["close"]) >= fast:
                    state = "bullish_stack"
                    score += weight
                    reasons.append(f"ema_{label}_bullish_stack")
                elif fast > mid and rising_fast:
                    state = "early_bullish"
                    score += max(1, weight - 1)
                    reasons.append(f"ema_{label}_early_bullish_turn")
                else:
                    state = "not_aligned"
        states[label] = state
    cross_up = False
    if frame_1d is not None and len(frame_1d) >= 2:
        prev, last = frame_1d.iloc[-2], frame_1d.iloc[-1]
        if all(ok(row.get(key)) for row in (prev, last) for key in ("ema50", "ema200")):
            cross_up = bool(float(prev["ema50"]) <= float(prev["ema200"])
                            and float(last["ema50"]) > float(last["ema200"]))
            if cross_up:
                score += 2
                reasons.append("ema_daily_50_200_golden_cross")
    return {"ema_alignment_score": score, "ema_alignment_reasons": reasons,
            "ema_1h_state": states["1h"], "ema_4h_state": states["4h"],
            "ema_1d_state": states["1d"], "ema_daily_50_200_cross_up": cross_up}


def early_watch_assessment(*, compression, obv_watch, relative_4h, relative_30d, relative_60d, relative_90d, volume_ratio, return_1h, return_4h, rsi, close, ema20, rising_lows=False, rising_highs=False, ema_alignment_score=0, ema_alignment_reasons=None):
    """Rank quiet pre-move clues separately from confirmed/eligible setups."""
    score = int(ema_alignment_score or 0)
    reasons = list(ema_alignment_reasons or [])
    if compression:
        score += 10
        reasons.append("range_compression")
    if rising_lows:
        score += int(RULES.get("rising_lows_score", 8))
        reasons.append("successive_higher_lows")
    if rising_highs:
        score += int(RULES.get("rising_highs_score", 6))
        reasons.append("successive_higher_highs")
    if obv_watch:
        score += 10
        reasons.append("positive_obv_style_flow_with_contained_price")
    long_rs = [v for v in (relative_30d, relative_60d, relative_90d) if ok(v)]
    if len(long_rs) >= 2 and sum(v > 0 for v in long_rs) >= 2:
        score += 8
        reasons.append("multiweek_relative_strength")
    if ok(relative_4h) and relative_4h >= 1.0:
        score += 5
        reasons.append("short_term_relative_strength")
    if ok(volume_ratio) and volume_ratio >= 1.2 and ok(return_1h) and -1.0 <= return_1h <= 2.0:
        score += 6
        reasons.append("volume_expansion_before_price_spike")
    if ok(close) and ok(ema20) and ema20 > 0 and abs(close / ema20 - 1) <= 0.025:
        score += 3
        reasons.append("price_near_1h_ema20")
    if ok(rsi) and 42 <= rsi <= 62:
        score += 2
        reasons.append("momentum_not_extreme")
    if ok(return_4h) and return_4h <= -8:
        reasons.append("strong_recent_4h_weakness")
    # Require several independent pre-move clues; this is a raw score, not a probability.
    return {"early_watch_score": score, "early_watch_reasons": reasons,
            "early_watch_note": "Diagnostic evidence summary only; raw points are not used to gate alerts."}


def double_bottom_assessment(frame, tolerance_pct=2.5, min_separation=6, max_separation=80,
                               min_rebound_pct=3.0):
    """Detect two confirmed, similarly priced swing lows and their intervening neckline."""
    if frame is None or len(frame) < min_separation + 6:
        return {"state": "unknown", "is_candidate": False, "is_confirmed": False,
                "low_1": None, "low_2": None, "neckline": None, "rebound_pct": None}
    d = frame.tail(120).reset_index(drop=True)
    lows = [float(v) for v in d["low"].tolist() if ok(v) and float(v) > 0]
    pivots = _confirmed_swing_points(lows, "low")
    pairs = []
    for left_idx in range(len(pivots)):
        for right_idx in range(left_idx + 1, len(pivots)):
            i1, low1 = pivots[left_idx]
            i2, low2 = pivots[right_idx]
            separation = i2 - i1
            if separation < min_separation or separation > max_separation:
                continue
            similarity = abs(low2 / low1 - 1.0) * 100.0
            if similarity > tolerance_pct:
                continue
            between = d.iloc[i1 + 1:i2]
            if between.empty:
                continue
            neckline = float(between["high"].max())
            rebound = (neckline / max(low1, low2) - 1.0) * 100.0
            if rebound >= min_rebound_pct:
                pairs.append((i2, low1, low2, neckline, rebound))
    if not pairs:
        return {"state": "not_detected", "is_candidate": False, "is_confirmed": False,
                "low_1": None, "low_2": None, "neckline": None, "rebound_pct": None}
    _, low1, low2, neckline, rebound = max(pairs, key=lambda item: item[0])
    current_close = float(d.iloc[-1]["close"])
    confirmed = current_close > neckline
    return {
        "state": "confirmed" if confirmed else "forming",
        "is_candidate": True,
        "is_confirmed": confirmed,
        "low_1": round(low1, 12), "low_2": round(low2, 12),
        "neckline": round(neckline, 12), "rebound_pct": round(rebound, 2),
    }


def spot_bottoming_assessment(*, compression, long_consolidation, swing_structure,
                               obv_watch, volume_ratio, return_1h, return_4h,
                               relative_4h, relative_1d, btc_daily_state,
                               rsi, trend_4h, trend_1d, trend_1w,
                               breakout_state, structure_broken=False,
                               price_extended=False, quality_class="unknown",
                               daily_base_compression=False, double_bottom=False):
    """Research-only spot phase classifier focused on base formation before expansion.

    Daily trend is the primary directional context, 4h is tactical timing,
    and weekly is the broader regime. Relative strength can be expressed as
    resilience during a bearish BTC day; positive 4h leadership is not mandatory.
    This classifier never changes entry, Telegram, or execution eligibility.
    """
    base = bool(compression or long_consolidation or daily_base_compression)
    flow = bool(
        obv_watch or (
            ok(volume_ratio) and float(volume_ratio) >= 1.2
            and ok(return_1h) and -1.0 <= float(return_1h) <= 2.0
        )
    )
    market_resilience = bool(
        (ok(relative_1d) and float(relative_1d) >= 0.0)
        or (ok(relative_4h) and float(relative_4h) >= 0.0)
        or (
            btc_daily_state == "bearish"
            and ok(relative_1d) and float(relative_1d) >= -1.5
        )
    )
    families = {
        "base_contraction": base,
        "swing_support": bool(swing_structure),
        "double_bottom_support": bool(double_bottom),
        "accumulation_flow": flow,
        "market_resilience": market_resilience,
    }
    evidence_count = sum(families.values())
    valid_rsi = bool(ok(rsi) and 35.0 <= float(rsi) <= 68.0)
    no_active_breakdown = not structure_broken and (
        not ok(return_4h) or float(return_4h) > -8.0
    )
    # Unknown execution metadata must not erase a valid OHLCV research observation.
    # It remains explicitly cautioned and cannot by itself authorize a live alert.
    data_ok = quality_class != "needs_data_review"
    candidate = bool(
        evidence_count >= 2
        and (base or bool(swing_structure) or bool(double_bottom))
        and valid_rsi and no_active_breakdown and data_ok
        and not price_extended
    )

    if breakout_state == "confirmed":
        phase = "BREAKOUT_CONFIRMED"
    elif trend_1d == "bearish" and trend_4h in {"bullish", "mixed"}:
        phase = "SHORT_TERM_BOUNCE_LONG_TERM_BEARISH"
    elif candidate and trend_1d in {"bullish", "mixed"}:
        phase = "BOTTOMING_OR_BASE_CANDIDATE"
    elif candidate:
        phase = "BASE_FORMING_UNCONFIRMED"
    elif trend_1d == "bearish":
        phase = "DOWNTREND_WAIT_FOR_NEW_BASE"
    elif trend_1d == "bullish":
        phase = "DAILY_UPTREND"
    else:
        phase = "MIXED_OR_INSUFFICIENT_EVIDENCE"

    return {
        "phase": phase,
        "bottoming_candidate": candidate,
        "daily_base_compression": bool(daily_base_compression),
        "double_bottom": bool(double_bottom),
        "data_quality_caution": quality_class in {"unknown", "high_execution_risk"},
        "evidence_count": evidence_count,
        "evidence_families": [name for name, present in families.items() if present],
        "trend_hierarchy": {
            "weekly": trend_1w or "unknown",
            "daily_primary": trend_1d or "unknown",
            "four_hour_tactical": trend_4h or "unknown",
        },
        "note": (
            "Research-only base/bottom assessment. Daily trend is primary; "
            "4h is tactical. Not a buy instruction or probability."
        ),
    }


def early_reversal_discovery_assessment(*, compression, swing_structure, obv_watch,
                                        volume_ratio, relative_4h, rsi, return_4h,
                                        quality_class, price_extended=False):
    """Surface early reversal evidence internally without relaxing entry/Telegram gates.

    At least three of four independent evidence families are required: base
    contraction, confirmed swing structure, positive flow/volume expansion, and
    coin-specific 4h leadership. High-execution-risk observations remain report-only.
    Bearish 4h trend is allowed here because this is discovery-only, not an entry.
    """
    flow_confirmation = bool(
        obv_watch or (ok(volume_ratio) and float(volume_ratio) >= 1.5)
    )
    relative_leadership = bool(ok(relative_4h) and float(relative_4h) >= 0.5)
    families = {
        "base_contraction": bool(compression),
        "confirmed_swing_structure": bool(swing_structure),
        "flow_or_volume_expansion": flow_confirmation,
        "positive_4h_relative_strength": relative_leadership,
    }
    evidence_count = sum(families.values())
    valid_momentum = bool(
        ok(rsi) and 40.0 <= float(rsi) <= 68.0
        and (not ok(return_4h) or float(return_4h) > -8.0)
    )
    # This is an observation-only discovery lane, not an execution gate.
    # Keep data-integrity failures out, but retain high-execution-risk movers
    # when three independent reversal families agree. Their risk label is
    # carried into the report; Telegram eligibility remains separately gated.
    acceptable_quality = quality_class not in {"needs_data_review", "unknown"}
    eligible = bool(
        evidence_count >= 3 and valid_momentum and acceptable_quality
        and not price_extended
    )
    return {
        "eligible": eligible,
        "evidence_count": evidence_count,
        "evidence_families": [name for name, present in families.items() if present],
        "note": (
            "RESEARCH_ONLY_REVERSAL: bearish trend may be turning; wait for a separate "
            "confirmed structure reclaim and full execution/risk checks."
            if eligible else None
        ),
    }


def build_tp_plan(price, atr, risk, resistance_1h, resistance_4h, resistance_1d, trend_4h, flags, breakout_state="not_ready", support_1h=None):
    """Build targets from observed resistance and a confirmed breakout measured move.

    TP1 is the nearest supported overhead structural target, even below +20%.
    A +20% move is reported separately as a research scenario, not an alert gate.
    TP2/TP3 are subsequent observed structural levels and remain optional.
    """
    if not ok(price) or float(price) <= 0:
        return {
                "tp1_reference": None, "tp1_upside_pct": None,
            "tp1_status": "NO_VALID_PRICE",
            "tp2_reference": None, "tp2_upside_pct": None,
            "tp2_status": "NO_STRUCTURAL_EXTENSION",
            "tp3_reference": None, "tp3_upside_pct": None,
            "tp3_status": "NO_STRUCTURAL_EXTENSION",
            "target_20_potential_eligible": False,
            "overhead_resistance_levels": [],
            "intermediate_resistance_levels": [],
            "management_guidance": {
                "tp1": "No valid price; no target issued.",
                "after_tp1": "No extension target issued without structural evidence.",
                "invalidation": "Reassess the setup if structural support/invalidation fails.",
            },
            "confidence_note": "Targets are structural price scenarios, not calibrated probabilities."
        }

    price = float(price)
    atr_value = float(atr) if ok(atr) and float(atr) > 0 else price * 0.03
    # Place targets slightly before resistance to avoid treating the exact high as
    # a guaranteed fill. Ignore tiny levels too close to price.
    buffer = max(0.25 * atr_value, price * 0.001)
    min_clearance = max(0.25 * atr_value, price * 0.005)
    raw_levels = []
    for label, level in (("1h", resistance_1h), ("4h", resistance_4h), ("1d", resistance_1d)):
        if ok(level) and float(level) > price + min_clearance:
            level = float(level)
            raw_levels.append({
                "level": level,
                "target": level - buffer,
                "timeframes": [label],
                "source": f"RESISTANCE_{label.upper()}",
            })

    # A confirmed breakout can use a measured-move projection from the prior
    # 48h range. This is only a candidate target; it is not manufactured when the
    # breakout is unconfirmed or the projected level is already behind price.
    if (breakout_state == "confirmed" and ok(support_1h) and ok(resistance_1h)
            and float(resistance_1h) > float(support_1h) > 0):
        range_height = float(resistance_1h) - float(support_1h)
        projected_level = float(resistance_1h) + range_height
        projected_target = projected_level - buffer
        if projected_target > price + min_clearance:
            raw_levels.append({
                "level": projected_level,
                "target": projected_target,
                "timeframes": ["1h measured move"],
                "source": "MEASURED_MOVE_1H_BREAKOUT",
            })

    # If a clean breakout has no mapped overhead resistance, do not discard
    # the setup solely because TP1 would otherwise be None. Use a conservative
    # ATR/risk projection as an explicitly labelled fallback.
    if not raw_levels and breakout_state == "confirmed":
        fallback_distance = max(2.0 * atr_value, 1.5 * float(risk) if ok(risk) and float(risk) > 0 else 0.0)
        projected_level = price + fallback_distance
        if projected_level > price + min_clearance:
            raw_levels.append({
                "level": projected_level, "target": projected_level,
                "timeframes": ["1h ATR fallback"],
                "source": "ATR_BREAKOUT_EXTENSION",
            })

    raw_levels.sort(key=lambda item: item["target"])
    # Merge nearly identical highs from multiple timeframes so one price area is
    # not falsely presented as several independent targets.
    clustered = []
    cluster_tolerance = max(0.5 * atr_value, price * 0.005)
    for item in raw_levels:
        if clustered and abs(item["target"] - clustered[-1]["target"]) <= cluster_tolerance:
            cluster = clustered[-1]
            cluster["target"] = min(cluster["target"], item["target"])
            cluster["level"] = min(cluster["level"], item["level"])
            for timeframe in item["timeframes"]:
                if timeframe not in cluster["timeframes"]:
                    cluster["timeframes"].append(timeframe)
            if item["source"] == "MEASURED_MOVE_1H_BREAKOUT":
                cluster["source"] = item["source"]
        else:
            clustered.append(dict(item, timeframes=list(item["timeframes"])))

    structural_targets = [
        item for item in clustered
        if item["target"] > price + min_clearance
    ]
    minimum_target = price + min_clearance
    qualified_targets = structural_targets
    extended_move = "extended_move" in flags
    trend_supportive = trend_4h in {"bullish", "mixed"}
    setup_ready = breakout_state in {"confirmed", "approaching", "retest_watch"}
    target_eligible = bool(qualified_targets) and not extended_move and trend_supportive
    plus_20_supported = any(item["target"] >= price * 1.20 for item in structural_targets)

    # TP1 is the nearest real resistance target, even when it is below +20%.
    # +20% remains a separate upside scenario flag, never a target-selection floor.
    selected = qualified_targets if target_eligible else []
    tp1 = selected[0] if selected else None
    tp2 = selected[1] if len(selected) > 1 else None
    tp3 = selected[2] if len(selected) > 2 and trend_4h == "bullish" and breakout_state == "confirmed" else None

    def target_pct(item):
        return round((item["target"] / price - 1.0) * 100.0, 2) if item else None

    def target_r(item):
        return round((item["target"] - price) / float(risk), 2) if item and ok(risk) and float(risk) > 0 else None

    overhead = [{
        "timeframe": " + ".join(item["timeframes"]),
        "price": round(item["level"], 12),
        "target_price": round(item["target"], 12),
        "distance_pct": round((item["level"] / price - 1.0) * 100.0, 2),
        "target_upside_pct": target_pct(item),
        "source": item["source"],
    } for item in structural_targets]
    intermediate = [item for item in overhead if item["price"] < (tp1["level"] if tp1 else minimum_target)]
    if extended_move:
        tp1_status = "ENTRY_EXTENDED_REASSESS_BEFORE_ALERT"
    elif not trend_supportive:
        tp1_status = "TREND_NOT_SUPPORTIVE_FOR_TARGET"
    elif not qualified_targets:
        tp1_status = "NO_STRUCTURAL_TARGET"
    elif not setup_ready:
        tp1_status = "BREAKOUT_CONFIRMATION_REQUIRED"
    elif intermediate:
        tp1_status = "STRUCTURE_TARGET_WITH_INTERMEDIATE_RESISTANCE"
    elif tp1 is not None and tp1.get("source") == "ATR_BREAKOUT_EXTENSION":
        tp1_status = "ATR_BREAKOUT_EXTENSION"
    else:
        tp1_status = "STRUCTURE_TARGET_CONFIRMED"

    def status_for(item, level_no):
        if item is None:
            return "NO_STRUCTURAL_EXTENSION"
        if item["source"] == "MEASURED_MOVE_1H_BREAKOUT":
            return "MEASURED_MOVE_TARGET"
        if item["source"] == "ATR_BREAKOUT_EXTENSION":
            return "ATR_BREAKOUT_EXTENSION"
        return f"STRUCTURE_TARGET_{level_no}"

    evidence_source = " + ".join(tp1["timeframes"]) if tp1 else "no qualifying structural level"
    return {
        "tp1_reference": round(tp1["target"], 12) if tp1 else None,
        "tp1_upside_pct": target_pct(tp1),
        "tp1_r_multiple_gross": target_r(tp1),
        "tp1_status": tp1_status,
        "tp1_source": tp1["source"] if tp1 else None,
        "tp1_evidence": (
            f"TP1 derives from {evidence_source}; targets are placed before resistance. "
            f"{len(intermediate)} intermediate resistance level(s) are shown separately."
            if tp1 else "No valid overhead structural target; TP1 intentionally omitted."
        ),
        "tp2_reference": round(tp2["target"], 12) if tp2 else None,
        "tp2_upside_pct": target_pct(tp2),
        "tp2_r_multiple_gross": target_r(tp2),
        "tp2_status": status_for(tp2, 2),
        "tp2_source": tp2["source"] if tp2 else None,
        "tp3_reference": round(tp3["target"], 12) if tp3 else None,
        "tp3_upside_pct": target_pct(tp3),
        "tp3_r_multiple_gross": target_r(tp3),
        "tp3_status": status_for(tp3, 3),
        "tp3_source": tp3["source"] if tp3 else None,
        "tp100_reference": None,
        "tp100_status": "NOT_ISSUED_NO_VALIDATED_100_PERCENT_TARGET",
        "target_20_potential_eligible": bool(plus_20_supported and not extended_move and trend_supportive),
        "overhead_resistance_levels": overhead,
        "intermediate_resistance_levels": intermediate,
        "management_guidance": {
            "tp1": "TP1 is the nearest supported structural resistance target; it may be below or above +20%. No percentage target is fabricated when no valid resistance exists.",
            "after_tp1": "TP2/TP3 are later structural levels, not fixed percentage extensions; retain them only while breakout/support structure holds.",
            "invalidation": "If price closes below structural invalidation/support, the original setup is invalidated; do not keep targets unchanged.",
        },
        "confidence_note": "Targets are structural price scenarios, not calibrated probabilities. Historical point-in-time testing must establish hit rates and maximum adverse excursion before score bands can be interpreted probabilistically."
    }

def build_spot_target_scenarios(price, atr, structural_levels, high_30d=None, high_90d=None):
    """Build upside scenarios only from observed overhead structure.

    These are price levels, not probabilities or promised returns. No fixed
    +20/+50/+100/+200 percent target is manufactured when no historical
    resistance supports it.
    """
    if not ok(price) or float(price) <= 0:
        return []
    price = float(price)
    atr_value = float(atr) if ok(atr) and float(atr) > 0 else price * 0.03
    buffer = max(0.25 * atr_value, price * 0.001)
    candidates = []
    for item in structural_levels or []:
        if not isinstance(item, dict):
            continue
        level = item.get("price")
        if not ok(level) or float(level) <= price:
            continue
        target = float(item.get("target_price")) if ok(item.get("target_price")) else float(level) - buffer
        if target <= price:
            continue
        candidates.append({
            "target_price": round(target, 12),
            "upside_pct": round((target / price - 1.0) * 100.0, 2),
            "resistance_price": round(float(level), 12),
            "source": item.get("source", "OBSERVED_OVERHEAD_RESISTANCE"),
            "timeframe": item.get("timeframe", "structural"),
            "status": "OBSERVED_STRUCTURE_SCENARIO",
        })
    for label, level in (("30d_high", high_30d), ("90d_high", high_90d)):
        if not ok(level) or float(level) <= price:
            continue
        target = float(level) - buffer
        if target <= price:
            continue
        candidates.append({
            "target_price": round(target, 12),
            "upside_pct": round((target / price - 1.0) * 100.0, 2),
            "resistance_price": round(float(level), 12),
            "source": label.upper(),
            "timeframe": label,
            "status": "HISTORICAL_HIGH_SCENARIO",
        })
    candidates.sort(key=lambda item: item["target_price"])
    deduped = []
    for item in candidates:
        if deduped and abs(item["target_price"] / deduped[-1]["target_price"] - 1.0) <= 0.01:
            # Preserve the closest observed source and attach the corroborating source.
            existing = deduped[-1]
            sources = existing.setdefault("corroborating_sources", [])
            if item["source"] not in sources and item["source"] != existing["source"]:
                sources.append(item["source"])
            continue
        deduped.append(item)
    return deduped[:5]


def build_support_resistance_comment(price, support, resistance, trend_1h, trend_4h, room_pct, flags):
    """Return a short Turkish note only when it adds decision-relevant context."""
    notes = []
    # Prefer the most actionable caution; do not restate every field already in the report.
    if "volume_without_price_progress" in flags:
        notes.append("Hacim yüksek ama fiyat ilerlemiyor; satış baskısı olabilir")
    if "extended_move" in flags:
        notes.append("Fiyat kısa vadede uzamış; yukarıdan kovalamak riskli")
    if room_pct < 2 and "breakout_confirmed" not in flags:
        notes.append("Direnç yakın; yukarı alan dar")
    if "btc_4h_bearish" in flags:
        notes.append("BTC 4s görünümü altcoinler için ters rüzgâr oluşturabilir")
    if trend_1h != trend_4h and "unknown" not in (trend_1h, trend_4h):
        notes.append("1s ve 4s trendleri uyumsuz; teyit zayıf")
    # Keep alerts readable: at most two short observations, and no filler disclaimer.
    return ". ".join(notes[:2]) + "." if notes else None

def regime(d):
    if len(d)<55:return {"state":"unknown"}
    x=features(d).iloc[-1]
    state="bullish" if x.close>x.ema20>x.ema50 and x.rsi>=50 else "bearish" if x.close<x.ema20<x.ema50 and x.rsi<50 else "mixed"
    return {"state":state,"close":float(x.close),"rsi":round(float(x.rsi),2) if ok(x.rsi) else None,
      "last_closed_utc":datetime.fromtimestamp(int(x.ts)/1000,tz=timezone.utc).isoformat()}


def higher_timeframe_context(daily):
    """Derive optional weekly and monthly context from already-fetched closed daily candles.

    The live decision hierarchy is 4h structure, daily trend and 1h entry timing.
    Weekly/monthly states are supporting context only and never hard vetoes.
    """
    out = {"weekly_state": "unknown", "daily_history_days": int(len(daily) if daily is not None else 0),
           "weekly_bars": 0, "weekly_return_pct": None,
           "monthly_state": "unknown", "monthly_bars": 0, "monthly_return_pct": None}
    if daily is None or len(daily) < 30:
        return out
    d = daily.copy()
    d["dt"] = pd.to_datetime(d["ts"], unit="ms", utc=True)
    d = d.set_index("dt").sort_index()
    weekly = d.resample("W-SUN", label="right", closed="right").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna(subset=["close"])
    # Exclude the still-forming current week; only completed weekly candles are context.
    weekly = weekly[weekly.index <= d.index[-1]]
    out["weekly_bars"] = int(len(weekly))
    if len(weekly) >= 20:
        wc = weekly["close"]
        e20 = wc.ewm(span=20, adjust=False).mean()
        out["weekly_state"] = "bullish" if wc.iloc[-1] > e20.iloc[-1] and e20.iloc[-1] >= e20.iloc[-5] else (
            "bearish" if wc.iloc[-1] < e20.iloc[-1] and e20.iloc[-1] <= e20.iloc[-5] else "mixed")
        if len(wc) >= 5 and wc.iloc[-5] > 0:
            out["weekly_return_pct"] = round((wc.iloc[-1] / wc.iloc[-5] - 1) * 100, 2)

    # Monthly context is derived from already-fetched daily candles; no API calls added.
    monthly = d.resample("ME", label="right", closed="right").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna(subset=["close"])
    # Exclude the still-forming current month; partial monthly candles must not bias context.
    monthly = monthly[monthly.index <= d.index[-1]]
    out["monthly_bars"] = int(len(monthly))
    if len(monthly) >= 12:
        mc = monthly["close"]
        e12 = mc.ewm(span=12, adjust=False).mean()
        out["monthly_state"] = "bullish" if mc.iloc[-1] > e12.iloc[-1] and e12.iloc[-1] >= e12.iloc[-4] else (
            "bearish" if mc.iloc[-1] < e12.iloc[-1] and e12.iloc[-1] <= e12.iloc[-4] else "mixed")
        if mc.iloc[-4] > 0:
            out["monthly_return_pct"] = round((mc.iloc[-1] / mc.iloc[-4] - 1) * 100, 2)
    return out

def structural_support_reference(frame, price, atr, lookback=48, max_distance_pct=12.0):
    """Choose the nearest confirmed local swing low for trade invalidation.

    A deep wick from an older selloff must not define the stop for a fresh,
    higher-low rebound. A pivot is confirmed only after two closed candles
    to its right. The 48h extreme remains a separate context reference.
    """
    if frame is None or len(frame) < 8 or not ok(price) or float(price) <= 0:
        return None
    d = frame.reset_index(drop=True)
    start = max(2, len(d) - int(lookback))
    end = len(d) - 2
    pivots = []
    for i in range(start, end):
        low = float(d.iloc[i]["low"])
        neighbors = [float(v) for v in d.iloc[i-2:i]["low"]]
        neighbors += [float(v) for v in d.iloc[i+1:i+3]["low"]]
        if low < min(neighbors) and low < float(price):
            distance = (float(price) / low - 1.0) * 100.0
            if distance <= float(max_distance_pct):
                pivots.append((i, low))
    if pivots:
        return float(pivots[-1][1])
    return None


def select_structural_support(frame, price, atr, support_48h, max_distance_pct=12.0):
    """Return nearest swing support, then a nearby 24h/48h fallback.

    Fallback status is explicit so reports distinguish a confirmed local pivot
    from a range-low substitute. No fallback farther than max_distance_pct is
    accepted as an actionable stop reference.
    """
    local = structural_support_reference(frame, price, atr, max_distance_pct=max_distance_pct)
    if local is not None:
        return local, False
    if not ok(price) or float(price) <= 0:
        return None, True
    if frame is not None and len(frame):
        recent_low = float(frame["low"].tail(24).min())
        if recent_low > 0:
            distance_24h = (float(price) / recent_low - 1.0) * 100.0
            if 0 < distance_24h <= float(max_distance_pct):
                return recent_low, True
    if not ok(support_48h) or float(support_48h) <= 0:
        return None, True
    distance_48h = (float(price) / float(support_48h) - 1.0) * 100.0
    if 0 < distance_48h <= float(max_distance_pct):
        return float(support_48h), True
    return None, True


def analyse(symbol,fs,ticker,qclass,regimes):
    h=features(fs["1h"]); f=features(fs["4h"]); day=features(fs["1d"]); higher=higher_timeframe_context(fs["1d"])
    x,y=h.iloc[-1],f.iloc[-1]; z=day.iloc[-1] if len(day) else None; price=float(x.close)
    atr=float(x.atr) if ok(x.atr) and x.atr>0 else price*.03
    if price<=0: raise ValueError("invalid close")
    prior_h=h.iloc[:-1]
    support_48h=float(prior_h.low.tail(48).min()) if len(prior_h) else float(h.low.min())
    structural_support, support_fallback_used = select_structural_support(
        prior_h, price, max(atr, float(y.atr) if ok(y.atr) and y.atr>0 else atr), support_48h
    )
    support_48h_distance_pct = (price / support_48h - 1.0) * 100.0 if support_48h > 0 else float("inf")
    # Missing nearby support is explicitly non-actionable, never a forced stop.
    support = structural_support if structural_support is not None else 0.0
    resistance=float(prior_h.high.tail(48).max()) if len(prior_h) else float(h.high.max())
    resistance_4h=float(f.high.tail(30).max()) if len(f) else None
    resistance_1d=float(day.high.tail(30).max()) if len(day)>=20 else None
    rsi=float(x.rsi) if ok(x.rsi) else 50; vr=float(x.vr) if ok(x.vr) else 0
    ret1=(price/float(h.iloc[-2].close)-1)*100
    ret4=(price/float(h.iloc[-5].close)-1)*100 if len(h)>5 else 0
    room=(resistance/price-1)*100 if resistance>price else 0
    above=(price/support-1)*100 if support>0 else 999
    breakout_confirmed=bool(price>resistance and ok(x.vr) and float(x.vr)>=1.5 and ret1>0)
    breakout=assess_breakout(price, resistance, float(x.priorhigh) if ok(x.priorhigh) else None, vr, ret1, ret4, atr, float(x.upperwick) if ok(x.upperwick) else None)
    recent_breakout = assess_recent_breakout_window(h, int(RULES.get("breakout_lookback_closed_bars", 4)))
    if breakout["state"] not in {"confirmed", "confirmed_extended"} and recent_breakout["state"] in {"confirmed", "confirmed_extended"}:
        breakout = recent_breakout
        breakout_confirmed = recent_breakout["state"] == "confirmed"
        resistance = float(recent_breakout["resistance"]) if ok(recent_breakout.get("resistance")) else resistance
    breakout_state=breakout["state"]
    patterns_1h=technical_pattern_assessment(h)
    patterns_4h=technical_pattern_assessment(f)
    patterns_1d=technical_pattern_assessment(day)
    # Pattern structure is read primarily on 4h; daily is a slower supporting check.
    patterns=patterns_4h
    spread=None
    if ok(ticker.get("bid")) and ok(ticker.get("ask")) and ticker["bid"]>0 and ticker["ask"]>=ticker["bid"]:
        spread=(ticker["ask"]-ticker["bid"])/((ticker["ask"]+ticker["bid"])/2)*100
    structure=0; reasons=[]; flags_daily_unknown=False
    if x.close>x.ema20>x.ema50: reasons.append("1h EMA20>EMA50 (context only)")
    if higher["weekly_state"] == "bullish": reasons.append("weekly structure supportive (derived from closed daily candles)")
    elif higher["weekly_state"] == "bearish": reasons.append("weekly structure bearish; long-term overhead risk")
    if y.close>y.ema20>y.ema50: structure+=8; reasons.append("4h trend bullish")
    # Daily context should not disappear on assets with only a few months of history.
    if z is not None and len(day)>=20 and z.close>z.ema20: structure+=5; reasons.append("daily trend supportive")
    elif z is None or len(day)<20: flags_daily_unknown=True
    else: flags_daily_unknown=False
    if rsi>75: reasons.append("RSI overbought veto/context")
    if ok(x.priorhigh) and price>=x.priorhigh*.985 and price<=x.priorhigh*1.025: reasons.append("near prior 20-bar breakout level (context only)")
    if breakout_confirmed:
        reasons.append("confirmed close above prior 48h high with relative-volume expansion")
    if breakout_state == "approaching": reasons.append("breakout approaching: price within 2% of 48h resistance with supportive volume")
    elif breakout_state == "retest_watch": reasons.append("breakout-level retest watch: price holding near prior resistance")
    reasons.extend(breakout.get("reasons", []))
    # Compression is measured before scoring so it can support market structure,
    # rather than acting as a standalone signal.
    compression=False
    if ok(x.range_pct) and ok(x.range_pct_prev) and x.range_pct_prev>0:
        compression=float(x.range_pct)<=float(x.range_pct_prev)*0.75
    long_consolidation=False
    if ok(x.base_range_pct) and ok(x.base_range_pct_prev) and x.base_range_pct_prev>0:
        long_consolidation=float(x.base_range_pct)<=float(x.base_range_pct_prev)*0.85

    # Market structure is the primary decision family: repeated higher lows/highs
    # over the recent multi-day base matter more than a single indicator candle.
    lows_for_structure = list(fs["1h"].low.tail(int(RULES.get("rising_lows_lookback_1h", 72))).astype(float))
    highs_for_structure = list(fs["1h"].high.tail(int(RULES.get("rising_lows_lookback_1h", 72))).astype(float))
    rising_lows = rising_lows_assessment(lows_for_structure)
    rising_highs = rising_highs_assessment(highs_for_structure)
    # Higher-timeframe swing structure is a primary input; 1h remains the entry-timing layer.
    lows_4h = list(fs["4h"].low.tail(36).astype(float))
    highs_4h = list(fs["4h"].high.tail(36).astype(float))
    rising_lows_4h = rising_lows_assessment(lows_4h)
    rising_highs_4h = rising_highs_assessment(highs_4h)
    rising_lows_1d = rising_lows_assessment(list(fs["1d"].low.tail(90).astype(float)))
    rising_highs_1d = rising_highs_assessment(list(fs["1d"].high.tail(90).astype(float)))
    # 4h structure leads; daily structure validates the broader sequence; 1h only times entry.
    if rising_lows_4h["rising_lows"]:
        structure += 8; reasons.append("4h successive confirmed higher lows: primary bullish structure")
    if rising_highs_4h["rising_highs"]:
        structure += 6; reasons.append("4h successive confirmed higher highs: primary bullish structure")
    if rising_lows_1d["rising_lows"]:
        structure += 5; reasons.append("daily successive confirmed higher lows: broader structure support")
    if rising_highs_1d["rising_highs"]:
        structure += 4; reasons.append("daily successive confirmed higher highs: broader structure support")
    if rising_lows["rising_lows"]:
        structure += 3; reasons.append("1h successive confirmed higher lows: entry-timing support")
    if rising_highs["rising_highs"]:
        structure += 2; reasons.append("1h successive confirmed higher highs: entry-timing support")
    if rising_lows_4h["rising_lows"] and rising_highs_4h["rising_highs"]:
        structure += 2; reasons.append("4h higher-high/higher-low structure alignment")
    if compression:
        structure += 5; reasons.append("range compression supports breakout preparation")
    if long_consolidation:
        structure += 3; reasons.append("multi-day base contraction")
    if breakout_state in {"approaching", "retest_watch"}:
        structure += 5; reasons.append("price is in a defined breakout/retest trigger zone")
    if patterns_4h.get("candlestick_patterns") or patterns_1h.get("candlestick_patterns"):
        structure += 2; reasons.append("closed-candle bullish pattern supports setup")
    # Heuristic H&S / inverse H&S labels remain descriptive only. They do not
    # add ranking points or gate entries until the geometry is independently
    # validated; confirmed swing structure and actual resistance behavior lead.

    volume=0; flags=[]
    if rsi>75: flags.append("rsi_overbought")
    if breakout_state == "confirmed_extended":
        flags.append("extended_move")
        reasons.append("Breakout confirmed but price is already >3% above resistance; avoid chasing, wait for retest")
    obv_metrics=obv_flow_metrics(h, 20)
    obv_accumulation_watch=obv_metrics["obv_accumulation_watch"]
    obv_points=3 if obv_accumulation_watch else 0
    if obv_accumulation_watch: reasons.append("OBV-style signed-volume accumulation watch: positive flow while price remains relatively contained")
    if breakout_confirmed: flags.append("breakout_confirmed")
    if vr>=3.0 and ret1>0 and (not ok(x.upperwick) or x.upperwick<1.8):
        volume=12; reasons.append("strong volume anomaly: >=3x prior 20h baseline with positive close")
    elif vr>=2.0 and ret1>0 and (not ok(x.upperwick) or x.upperwick<1.8):
        volume=10; reasons.append("volume anomaly: >=2x prior 20h baseline with positive close")
    elif vr>=1.5 and ret1>0 and (not ok(x.upperwick) or x.upperwick<1.8):
        volume=7; reasons.append("volume expansion with positive close")
    elif vr>=1.2 and ret1>0: volume=4; reasons.append("positive candle above prior 20h average volume")
    if vr>=2 and ret1<=0: flags.append("volume_without_price_progress"); reasons.append("high volume without positive progress")
    entry=0
    if room>=4: reasons.append("room to recent resistance")
    elif room>=2: reasons.append("some room to recent resistance")
    if above<=4: entry+=5; reasons.append("near recent support")
    if abs(ret1)>7 or ret4>18: entry=max(0,entry-10); flags.append("extended_move"); reasons.append("extended move / chase risk")
    if ok(x.upperwick) and x.upperwick>3: entry=max(0,entry-5); flags.append("upper_wick_supply_risk")
    if spread is None: flags.append("spread_unknown")
    elif spread>1: flags.append("spread_very_wide")
    elif spread>.5: entry=max(0,entry-8); flags.append("wide_spread")
    # BTC/ETH provide market context, not a hard veto. Strong individual coins can
    # legitimately diverge from the benchmarks.
    regime_score=0; btc=regimes.get("BTC/USDT",{}); eth=regimes.get("ETH/USDT",{})
    if btc.get("4h",{}).get("state")=="bullish": regime_score+=2
    if btc.get("1d",{}).get("state")=="bullish": regime_score+=1
    if eth.get("4h",{}).get("state")=="bullish": regime_score+=1
    if btc.get("4h",{}).get("state")=="bearish": regime_score-=2; flags.append("btc_4h_bearish_context")
    if btc.get("1d",{}).get("state")=="bearish": regime_score-=1; flags.append("btc_daily_bearish_context")
    regime_score=max(-3,min(4,regime_score))
    # Relative strength is measured against BTC using matched closed-candle horizons.
    rel={}
    for tf,df,benchmark_key in [("1h",h,"1h"),("4h",f,"4h"),("1d",day,"1d")]:
        if len(df)>1:
            coin_ret=(float(df.iloc[-1].close)/float(df.iloc[-2].close)-1)*100
            btc_ret=regimes.get("BTC/USDT",{}).get(benchmark_key,{}).get("return_pct")
            rel[tf]=round(coin_ret-float(btc_ret),3) if ok(btc_ret) else None
        else: rel[tf]=None
    if rel.get("4h") is not None and rel["4h"]>2:
        reasons.append("4h relative strength vs BTC")
    elif rel.get("4h") is not None and rel["4h"] < -3:
        flags.append("underperforming_btc_4h")
    for label in ("30d","60d","90d"):
        coin_col=f"ret_{label}"
        coin_value=float(day.iloc[-1][coin_col]) if len(day) and ok(day.iloc[-1].get(coin_col)) else None
        btc_value=regimes.get("BTC/USDT",{}).get("1d",{}).get(f"return_{label}_pct")
        rel[label]=round(coin_value-float(btc_value),3) if ok(coin_value) and ok(btc_value) else None
    structure_health = assess_structure_health(f, rel.get("4h"), rel.get("1d"))
    if structure_health["hard_break"]:
        flags.append("market_structure_broken")
        reasons.extend(structure_health["warnings"])
    elif structure_health["degrading"]:
        flags.append("market_structure_degrading")
        reasons.extend(structure_health["warnings"])
    elif structure_health["warning_count"]:
        flags.append("market_structure_caution")
        reasons.extend(structure_health["warnings"])
    # Compression and breakout readiness already contribute to the primary
    # structure family. Keep this helper for persistent relative strength only
    # so the same evidence is not counted twice.
    early_setup_points, early_reasons=shared_early_setup_points(
        rel.get("4h"), False, False,
        rel.get("30d"), rel.get("60d"), rel.get("90d")
    )
    reasons.extend(early_reasons)
    # Early evidence is now retained as a modest confirmation contribution rather
    # than being calculated and then discarded.
    # Do not apply a risk penalty from the heuristic H&S label alone.
    reasons.extend(patterns.get("reasons", []))
    confirmation = volume + (3 if obv_accumulation_watch else 0)
    score=calculate_score(structure,confirmation,entry+early_setup_points,regime_score)
    # Separate raw setup potential from benchmark context so a strong coin setup
    # is not confused with a favourable overall market regime.
    potential_score=calculate_score(structure,confirmation,entry+early_setup_points,0)
    if flags_daily_unknown: flags.append("daily_trend_unknown_short_history")
    invalid=max(0.0,support-0.25*max(atr, float(y.atr) if ok(y.atr) and y.atr>0 else atr))
    stoplo=invalid; stophi=invalid
    risk=price-invalid if invalid>0 and invalid<price else 0.0
    risk_pct=(risk/price*100) if price>0 else None
    if risk<=0: flags.append("invalid_structural_risk")
    if risk_pct is not None and risk_pct>12: flags.append("structural_stop_too_wide")
    if room<2 and not breakout_confirmed: flags.append("limited_resistance_room")
    if not RULES.get("fundamentals_integrated",False): flags.append("fundamentals_unknown")
    quality_risk={"liquidity_ok_for_research":0,"watchlist":12,"caution":25,
      "high_execution_risk":50,"needs_data_review":60}.get(qclass,20)
    flag_risk={"spread_unknown":12,"spread_very_wide":35,"wide_spread":20,
      "extended_move":18,"upper_wick_supply_risk":8,"btc_4h_bearish":8,
      "btc_daily_bearish":5,"volume_without_price_progress":20,
      "limited_resistance_room":15,"underperforming_btc_4h":8,
      "daily_trend_unknown_short_history":5,"structural_stop_too_wide":25,"invalid_structural_risk":50,
      "market_structure_broken":40,"market_structure_degrading":22,"market_structure_caution":8}
    risk_score=max(0,min(100,quality_risk+sum(flag_risk.get(flag,0) for flag in set(flags))))
    severe_quality=qclass in set(RULES.get("severe_quality_veto_classes",["high_execution_risk","needs_data_review"]))
    blocking_flags=set(RULES["blocking_flags"]) | {"market_structure_broken", "market_structure_degrading"}
    # Nearby resistance is expected in an imminent-breakout/retest setup; it is not
    # an automatic veto when the breakout classifier explicitly identifies that setup.
    if breakout_state in {"approaching","confirmed","confirmed_extended","retest_watch"}:
        blocking_flags.discard("limited_resistance_room")
    # Wide stop remains visible as risk context; do not silently veto a potential mover.
    blocked=any(a in flags for a in blocking_flags) or severe_quality or "invalid_structural_risk" in flags
    tp_flags=list(flags)
    if is_price_extended(ret1, ret4, breakout_state):
        if "extended_move" not in tp_flags: tp_flags.append("extended_move")
    tp_plan=build_tp_plan(price,atr,risk,resistance,resistance_4h,resistance_1d,regime(fs["4h"])["state"],tp_flags,breakout_state,support_1h=support_48h)
    # A confirmed structural breakout is not vetoed merely because a +20%
    # target is absent. Targets remain optional evidence on the Telegram card.
    breakout_vr = breakout.get("confirmation_volume_ratio", vr)
    breakout_ret1 = breakout.get("confirmation_return_1h", ret1)
    confirmed_structure = bool(
        breakout_state == "confirmed"
        and ok(breakout_vr) and float(breakout_vr) >= float(RULES.get("breakout_min_volume_ratio_1h", 1.5))
        and ok(breakout_ret1) and float(breakout_ret1) > 0
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
    )
    confirmed_eligible = bool(not blocked and confirmed_structure and not is_price_extended(ret1, ret4, breakout_state))
    # Strong early continuation is tracked separately from normal entry-ready
    # breakouts. It is a high-chase-risk momentum observation, not a replacement
    # for the stricter structural entry logic.
    momentum_ignition = bool(
        not blocked
        and breakout_state in {"confirmed", "confirmed_extended"}
        and ok(vr) and float(vr) >= float(RULES.get("momentum_min_volume_ratio", 3.0))
        and ok(ret4) and float(ret4) >= float(RULES.get("momentum_min_return_4h_pct", 6.0))
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
        and qclass not in {"high_execution_risk", "needs_data_review", "unknown"}
        and ok(spread) and float(spread) <= 0.5
        and not (ok(ret1) and float(ret1) > 12.0)
        and not (ok(ret4) and float(ret4) > 25.0)
    )
    eligible = bool(confirmed_eligible or momentum_ignition)
    tier_rules=RULES.get("tier_rules",{})
    if eligible and "fundamentals_unknown" not in flags and potential_score>=tier_rules.get("tier_a_min_potential_score",80) and risk_score<=tier_rules.get("tier_a_max_risk_score",20):
        tier="A"
    elif eligible and risk_score<=tier_rules.get("tier_b_max_risk_score",45):
        tier="B"
    elif potential_score>=tier_rules.get("tier_c_min_potential_score",55):
        tier="C_HIGH_RISK_OR_UNCONFIRMED"
    else:
        tier="REJECT_OR_LOW_SETUP_QUALITY"
    high30 = float(day.high.tail(30).max()) if len(day) >= 30 else None
    high90 = float(day.high.tail(90).max()) if len(day) >= 90 else None
    distance_high30 = (high30 / price - 1) * 100 if high30 is not None and high30 >= price else 0.0
    distance_high90 = (high90 / price - 1) * 100 if high90 is not None and high90 >= price else 0.0
    spot_target_scenarios = build_spot_target_scenarios(
        price, atr, tp_plan.get("overhead_resistance_levels", []),
        high_30d=high30, high_90d=high90,
    )

    swing_lows_any_tf = bool(
        rising_lows["rising_lows"] or rising_lows_4h["rising_lows"] or rising_lows_1d["rising_lows"]
    )
    swing_highs_any_tf = bool(
        rising_highs["rising_highs"] or rising_highs_4h["rising_highs"] or rising_highs_1d["rising_highs"]
    )
    swing_structure_any_tf = swing_lows_any_tf or swing_highs_any_tf
    double_bottom_4h = double_bottom_assessment(fs["4h"])
    double_bottom_1d = double_bottom_assessment(day)
    double_bottom_any_tf = bool(double_bottom_4h["is_candidate"] or double_bottom_1d["is_candidate"])
    relative_strength_positive = bool(ok(rel.get("4h")) and float(rel.get("4h")) > 0)
    ema_alignment = ema_alignment_assessment(h, f, day)
    early_watch = early_watch_assessment(
        compression=compression or long_consolidation, obv_watch=obv_accumulation_watch,
        ema_alignment_score=ema_alignment["ema_alignment_score"],
        ema_alignment_reasons=ema_alignment["ema_alignment_reasons"],
        rising_lows=swing_lows_any_tf,
        relative_4h=rel.get("4h"), relative_30d=rel.get("30d"),
        relative_60d=rel.get("60d"), relative_90d=rel.get("90d"),
        volume_ratio=vr, return_1h=ret1, return_4h=ret4, rsi=rsi,
        close=price, ema20=float(x.ema20) if ok(x.ema20) else None,
        rising_highs=swing_highs_any_tf
    )
    overhead_rooms = [
        float(level["distance_pct"])
        for level in (tp_plan.get("overhead_resistance_levels") or [])
        if ok(level.get("distance_pct")) and float(level["distance_pct"]) > 0
    ]
    nearest_overhead_room = min(overhead_rooms) if overhead_rooms else None
    # Three explicit stages: preparation, breakout confirmation, and trade evaluation.
    # A setup is never promoted to trade-candidate solely by an early-watch score.
    # Count independent evidence families, not correlated variants of the
    # same clue: 20h/72h contraction is one family; HH/HL across timeframes
    # is one family; OBV flow and 4h relative strength are separate families.
    preparation_evidence_families = [
        name for name, present in (
            ("compression", bool(compression or long_consolidation)),
            ("swing_structure", bool(swing_structure_any_tf)),
            ("obv_flow", bool(obv_accumulation_watch)),
            ("relative_strength", bool(relative_strength_positive)),
        ) if present
    ]
    preparation_evidence_count = len(preparation_evidence_families)
    preparation_ready = bool(
        preparation_evidence_count >= 2
        and ok(nearest_overhead_room)
        and (
            breakout_state == "retest_watch"
            or nearest_overhead_room <= float(RULES.get("preparation_max_resistance_distance_pct", 8.0))
        )
        and (not ok(ret4) or float(ret4) > -8.0)
    )
    breakout_confirmed = bool(
        breakout_state == "confirmed"
        and ok(breakout_vr) and float(breakout_vr) >= float(RULES.get("breakout_min_volume_ratio_1h", 1.5))
        and ok(breakout_ret1) and float(breakout_ret1) > 0
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
    )
    # A strict pre-breakout entry state bridges the gap between "interesting"
    # preparation and a breakout that may already be moving. It still requires
    # price structure, nearby trigger/retest, positive relative strength,
    # valid execution data and a structural reward/risk plan.
    tp1_for_entry = (tp_plan or {}).get("tp1_reference")
    trend_4h_state = regime(fs["4h"])["state"]
    trend_1d_state = regime(fs["1d"])["state"]
    # With shorter listing history, EMA20 still gives a usable context check;
    # unknown is not silently treated as bullish when price is below that EMA.
    four_hour_context_ok = trend_4h_state in {"bullish", "mixed"} or (
        trend_4h_state == "unknown" and ok(y.ema20) and float(y.close) > float(y.ema20)
    )
    daily_context_ok = trend_1d_state in {"bullish", "mixed"} or (
        trend_1d_state == "unknown" and z is not None and ok(z.ema20) and float(z.close) > float(z.ema20)
    )
    entry_ready_prebreakout = bool(
        not blocked
        and breakout_state in {"approaching", "retest_watch"}
        and preparation_ready
        and four_hour_context_ok
        and daily_context_ok
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
        and ok(vr) and float(vr) >= (0.8 if breakout_state == "retest_watch" else 1.0)
        and qclass not in {"high_execution_risk", "needs_data_review", "unknown"}
        and ok(spread) and float(spread) <= 0.5
        and ok(risk_pct) and 0 < float(risk_pct) <= 10.0
        and risk > 0
        and ok(tp1_for_entry) and float(tp1_for_entry) > float(price)
        and ((float(tp1_for_entry) / float(price) - 1.0) * 100.0 / float(risk_pct)) >= 1.5
        and not is_price_extended(ret1, ret4, breakout_state)
    )
    # Actionable early entry before the breakout trigger: strict structure, execution,
    # invalidation and >=1.5R checks remain mandatory. This is an entry card, not a watch alert.
    early_entry_ready = bool(
        not blocked
        and preparation_ready
        and breakout_state == "not_ready"
        and four_hour_context_ok
        and daily_context_ok
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
        and ((ok(vr) and float(vr) >= 0.8) or obv_accumulation_watch)
        and qclass not in {"high_execution_risk", "needs_data_review", "unknown"}
        and ok(spread) and float(spread) <= 0.5
        and ok(risk_pct) and 0 < float(risk_pct) <= 10.0
        and risk > 0
        and ok(tp1_for_entry) and float(tp1_for_entry) > float(price)
        and ((float(tp1_for_entry) / float(price) - 1.0) * 100.0 / float(risk_pct)) >= 1.5
        and not is_price_extended(ret1, ret4, breakout_state)
    )
    eligible = bool(confirmed_eligible or entry_ready_prebreakout or early_entry_ready or momentum_ignition)
    # Stage-based eligibility replaces the old raw-score threshold. A setup
    # needs at least two independent preparation evidence families plus a
    # nearby trigger/retest, or a valid confirmed breakout. Execution quality
    # and structural invalidation remain mandatory.
    early_watch["preparation_evidence_count"] = preparation_evidence_count
    early_watch["early_watch_candidate"] = bool(
        (preparation_ready or breakout_state in {"approaching", "retest_watch"} or breakout_confirmed)
        and not is_price_extended(ret1, ret4, breakout_state)
        and qclass not in {"high_execution_risk", "needs_data_review", "unknown"}
        and ok(spread) and float(spread) <= 0.75
        and ok(risk_pct) and 0 < float(risk_pct) <= 12.0
        and risk > 0
        and not ("volume_without_price_progress" in flags and not obv_accumulation_watch)
    )
    # Separate quiet-mover discovery from setup/entry qualification. This research-only
    # lane catches developing structure before the two-family preparation gate;
    # it never changes eligible, entry_ready, Telegram, or execution conditions.
    continuation_discovery = bool(
        early_watch["early_watch_score"] >= int(RULES.get("early_discovery_min_score", 12))
        and trend_4h_state in {"bullish", "mixed"}
        and trend_1d_state in {"bullish", "mixed", "unknown"}
        and ok(rsi) and 40.0 <= float(rsi) <= 68.0
        and (not ok(ret4) or float(ret4) > -8.0)
        and not is_price_extended(ret1, ret4, breakout_state)
        and qclass not in {"high_execution_risk", "needs_data_review", "unknown"}
    )
    daily_base_compression = bool(
        z is not None and ok(z.get("range_30bar_pct"))
        and ok(z.get("range_30bar_pct_prev"))
        and float(z.get("range_30bar_pct_prev")) > 0
        and float(z.get("range_30bar_pct")) <= float(z.get("range_30bar_pct_prev")) * 0.85
    )
    btc_daily_state = btc.get("1d", {}).get("state", "unknown")
    spot_phase = spot_bottoming_assessment(
        compression=bool(compression), long_consolidation=bool(long_consolidation),
        daily_base_compression=daily_base_compression,
        swing_structure=swing_lows_any_tf, double_bottom=double_bottom_any_tf,
        obv_watch=obv_accumulation_watch,
        volume_ratio=vr, return_1h=ret1, return_4h=ret4,
        relative_4h=rel.get("4h"), relative_1d=rel.get("1d"),
        btc_daily_state=btc_daily_state, rsi=rsi,
        trend_4h=trend_4h_state, trend_1d=trend_1d_state,
        trend_1w=higher.get("weekly_state", "unknown"),
        breakout_state=breakout_state,
        structure_broken=structure_health["hard_break"] or structure_health["degrading"],
        price_extended=is_price_extended(ret1, ret4, breakout_state),
        quality_class=qclass,
    )
    reversal_discovery = early_reversal_discovery_assessment(
        compression=bool(compression or long_consolidation),
        swing_structure=swing_structure_any_tf,
        obv_watch=obv_accumulation_watch,
        volume_ratio=vr,
        relative_4h=rel.get("4h"),
        rsi=rsi,
        return_4h=ret4,
        quality_class=qclass,
        price_extended=is_price_extended(ret1, ret4, breakout_state),
    )
    early_watch["early_discovery_watch"] = bool(
        continuation_discovery or reversal_discovery["eligible"]
    )
    early_watch["early_discovery_type"] = (
        "REVERSAL_PREPARATION" if reversal_discovery["eligible"]
        else "TREND_CONTINUATION" if continuation_discovery else None
    )
    early_watch["early_reversal_evidence_count"] = reversal_discovery["evidence_count"]
    early_watch["early_reversal_evidence_families"] = reversal_discovery["evidence_families"]
    early_watch["early_discovery_note"] = (
        (
            reversal_discovery["note"]
            + (" HIGH_EXECUTION_RISK: observation only; never an entry/Telegram signal."
               if qclass == "high_execution_risk" else "")
        ) if reversal_discovery["eligible"] else
        "RESEARCH_ONLY: developing pre-move evidence; not an entry or Telegram signal."
        if continuation_discovery else None
    )
    early_watch["early_discovery_quality_class"] = qclass if early_watch["early_discovery_watch"] else None
    early_watch["early_discovery_execution_warning"] = bool(
        early_watch["early_discovery_watch"] and qclass == "high_execution_risk"
    )
    extended_move = ("extended_move" in flags or is_price_extended(ret1, ret4, breakout_state))
    if momentum_ignition:
        alert_phase = "MOMENTUM_IGNITION_WATCH"
    elif extended_move:
        alert_phase = "ALREADY_MOVING_WAIT_FOR_RETEST"
    elif breakout_state == "confirmed":
        alert_phase = "CONFIRMED_BREAKOUT"
    elif entry_ready_prebreakout:
        alert_phase = "TRIGGER_NEAR"
    elif early_entry_ready:
        alert_phase = "EARLY_ENTRY_READY"
    elif breakout_state in {"approaching", "retest_watch"}:
        alert_phase = "TRIGGER_NEAR"
    elif early_watch["early_watch_candidate"] and not extended_move:
        alert_phase = "ACCUMULATION_COMPRESSION_WATCH"
    else:
        alert_phase = "MONITOR"
    analysis_comment_tr=build_support_resistance_comment(price,support,resistance,regime(fs["1h"])["state"],regime(fs["4h"])["state"],room,flags)
    # Removed legacy 70-100 score: floor and near-constant TP bonuses were misleading.
    return {"symbol":symbol,"price_last_closed_1h":price,"score":score,
      "potential_score_excluding_market_regime":potential_score,"risk_score_heuristic_0_100":risk_score,"alert_phase":alert_phase,
      "spot_market_phase":spot_phase["phase"],"spot_bottoming_candidate":spot_phase["bottoming_candidate"],"spot_bottoming_data_quality_caution":spot_phase["data_quality_caution"],"spot_daily_base_compression":spot_phase["daily_base_compression"],"spot_double_bottom_candidate":spot_phase["double_bottom"],"spot_double_bottom_4h":double_bottom_4h,"spot_double_bottom_1d":double_bottom_1d,"spot_bottoming_evidence_count":spot_phase["evidence_count"],"spot_bottoming_evidence_families":spot_phase["evidence_families"],"spot_trend_hierarchy":spot_phase["trend_hierarchy"],"spot_phase_note":spot_phase["note"],"spot_structural_target_scenarios":spot_target_scenarios,"spot_target_confidence_note":"Structural target scenarios only; hit probabilities and time-to-target remain uncalibrated until point-in-time replay evidence is sufficient.",
      "take_profit_plan":tp_plan,"structure_health":structure_health,
      "rising_lows":rising_lows["rising_lows"],"rising_lows_count":rising_lows["rising_lows_count"],"rising_lows_strength_pct":rising_lows["rising_lows_strength_pct"],"rising_highs":rising_highs["rising_highs"],"rising_highs_count":rising_highs["rising_highs_count"],"rising_highs_strength_pct":rising_highs["rising_highs_strength_pct"],"rising_lows_4h":rising_lows_4h["rising_lows"],"rising_highs_4h":rising_highs_4h["rising_highs"],"rising_lows_1d":rising_lows_1d["rising_lows"],"rising_highs_1d":rising_highs_1d["rising_highs"],"preparation_stage_ready":preparation_ready,"preparation_evidence_count":preparation_evidence_count,"preparation_evidence_families":preparation_evidence_families,"breakout_stage_confirmed":breakout_confirmed,"entry_ready_prebreakout":entry_ready_prebreakout,"early_entry_ready":early_entry_ready,"momentum_ignition":momentum_ignition,"breakout_detected_within_bars":breakout.get("age_bars"),"breakout_confirmation_volume_ratio":round(float(breakout_vr),2) if ok(breakout_vr) else None,"breakout_confirmation_return_1h_pct":round(float(breakout_ret1),2) if ok(breakout_ret1) else None,
      "setup_tier":tier,"status":"watch_candidate" if eligible else "monitor_or_reject",
      "score_components":{"structure":structure,"volume_price":volume,"confirmation":confirmation,"entry_room":entry,"early_setup":early_setup_points,"btc_eth_regime":regime_score},
      "score_model_audit":{
        "direct_score_inputs":{"structure":structure,"confirmation":confirmation,"entry_room":entry,"early_setup":early_setup_points,"btc_eth_regime":regime_score},
        "normalization_model":"price_structure_weighted_v2",
        "technical_pattern_points_reported_only":patterns.get("points",0),
        "direct_score_excludes":["Fibonacci proximity","Parabolic SAR state","Libra heuristic"],
        "note":"Price structure, compression, breakout readiness and modest pattern evidence contribute to the live ranking. Market context remains a soft modifier, not a veto."
      },
      "analysis_evidence_groups":{
        "structure_and_patterns":{
          "candlestick_patterns_1h":patterns_1h.get("candlestick_patterns",[]),
          "candlestick_patterns_4h":patterns_4h.get("candlestick_patterns",[]),
          "head_shoulders_state_4h":patterns_4h.get("head_shoulders_state"),
          "inverse_head_shoulders_state_4h":patterns_4h.get("inverse_head_shoulders_state"),
          "head_shoulders_state_1d":patterns_1d.get("head_shoulders_state"),
          "inverse_head_shoulders_state_1d":patterns_1d.get("inverse_head_shoulders_state"),
        },
        "price_volume_and_early_flow":{
          "relative_volume_20h":round(vr,4) if ok(vr) else None,
          "obv_flow_ratio_20h":obv_metrics.get("obv_flow_ratio"),
          "obv_accumulation_watch":obv_accumulation_watch,
          "range_compression":compression,
          "breakout_state":breakout_state,
          "breakout_reasons":breakout.get("reasons",[]),
          "relative_strength_vs_btc":rel
        },
        "market_context":{
          "btc_1h":btc.get("1h",{}).get("state","unknown"),
          "btc_4h":btc.get("4h",{}).get("state","unknown"),
          "btc_1d":btc.get("1d",{}).get("state","unknown"),
          "eth_4h":eth.get("4h",{}).get("state","unknown")
        },
        "risk_and_data_quality":{
          "risk_score":risk_score,
          "risk_flags":sorted(set(flags)),
          "quality_class":qclass,
          "spread_pct":round(spread,4) if spread is not None else None,
          "structural_risk_pct":round(risk_pct,2) if risk_pct is not None else None,
          "fundamentals_status":"unknown_not_integrated" if "fundamentals_unknown" in flags else "integrated"
        }
      },
      "breakout_confirmed":breakout_confirmed,"breakout_state":breakout_state,"breakout_score":breakout.get("score",0),
      "breakout_distance_to_resistance_pct":breakout.get("distance_to_resistance_pct"),"breakout_reasons":"; ".join(breakout.get("reasons",[])),
      "target_20_potential_eligible":tp_plan.get("target_20_potential_eligible",False),
      "technical_pattern_points":max(patterns_1h.get("points",0), patterns_4h.get("points",0), patterns_1d.get("points",0)),
      "candlestick_patterns":"; ".join(patterns_4h.get("candlestick_patterns",[]) or patterns_1h.get("candlestick_patterns",[])),
      "head_shoulders_state":patterns_4h.get("head_shoulders_state"),
      "inverse_head_shoulders_state":patterns_4h.get("inverse_head_shoulders_state"),
      "head_shoulders_state_1d":patterns_1d.get("head_shoulders_state"),
      "inverse_head_shoulders_state_1d":patterns_1d.get("inverse_head_shoulders_state"),
      "early_watch_score":early_watch["early_watch_score"],
      "ema_alignment_score":ema_alignment["ema_alignment_score"],
      "ema_alignment_reasons":"; ".join(ema_alignment["ema_alignment_reasons"]),
      "ema_1h_state":ema_alignment["ema_1h_state"],
      "ema_4h_state":ema_alignment["ema_4h_state"],
      "ema_1d_state":ema_alignment["ema_1d_state"],
      "ema_daily_50_200_cross_up":ema_alignment["ema_daily_50_200_cross_up"],
      "early_watch_candidate":early_watch["early_watch_candidate"],
      "early_discovery_watch":early_watch["early_discovery_watch"],
      "early_discovery_type":early_watch.get("early_discovery_type"),
      "early_reversal_evidence_count":early_watch.get("early_reversal_evidence_count", 0),
      "early_reversal_evidence_families":early_watch.get("early_reversal_evidence_families", []),
      "early_discovery_note":early_watch["early_discovery_note"],
      "early_watch_reasons":"; ".join(early_watch["early_watch_reasons"]),
      "early_watch_note":early_watch["early_watch_note"],
      "fundamentals_status":"unknown_not_integrated" if "fundamentals_unknown" in flags else "integrated",
      "relative_strength_vs_btc_pct_points":rel,"range_compression_watch":compression,"base_duration_hours":(72 if long_consolidation else 20 if compression else 0),"base_depth_pct":round(float(x.range_pct),2) if ok(x.range_pct) else None,"listing_age_status":"unknown_not_integrated","unlock_status":"unknown_not_integrated","multi_exchange_confirmation_status":"not_integrated","distance_to_30d_high_pct":round(distance_high30,2) if high30 is not None else None,"distance_to_90d_high_pct":round(distance_high90,2) if high90 is not None else None,
      "obv_flow_ratio_20h":obv_metrics["obv_flow_ratio"],"obv_price_return_20h_pct":obv_metrics["obv_price_return_pct"],"obv_accumulation_watch":obv_accumulation_watch,
      "structural_risk_pct":round(risk_pct,2) if risk_pct is not None else None,"tradability_label":("NOT_ACTIONABLE_SPREAD" if spread is not None and spread>1.0 else "NOT_ACTIONABLE_STOP" if risk_pct is not None and risk_pct>12 else "QUALITY_UNKNOWN" if qclass in {"unknown","needs_data_review"} else "RESEARCH_LIQUIDITY_OK" if qclass=="liquidity_ok_for_research" else "CAUTION"),
      "support_48h_context":round(support_48h,12),
      "structural_support_reference":round(support,12) if support > 0 else None,
      "support_fallback_used":support_fallback_used,
      "support_48h_distance_pct":round(support_48h_distance_pct,2) if ok(support_48h_distance_pct) else None,
      "stop_model":"nearest confirmed 1h swing low (fallback: nearby 24h base low; last resort: 48h low) minus 0.25x max(1h,4h) ATR; R targets use this exact distance",
      "trend_1h":regime(fs["1h"])["state"],"trend_4h":regime(fs["4h"])["state"],"trend_1d":regime(fs["1d"])["state"],
      "higher_timeframe_context":higher,"trend_1w":higher["weekly_state"],"trend_1mo":higher["monthly_state"],
      "rsi_1h":round(rsi,2),"relative_volume_20h":round(vr,2) if ok(vr) else None,"volume_anomaly_ratio_vs_prior_20h":round(vr,2) if ok(vr) else None,
      "volume_anomaly_watch":bool(ok(vr) and vr>=2.0),"return_1h_pct":round(ret1,2),"return_4h_pct":round(ret4,2),
      "atr_1h_pct":round(atr/price*100,2),"support_recent_48h":support,"resistance_recent_48h":resistance,
      "support_distance_pct":round((price/support-1)*100,2) if support>0 else None,
      "resistance_room_pct":round(room,2),"nearest_overhead_resistance_room_pct":round(nearest_overhead_room,2) if nearest_overhead_room is not None else None,"analysis_comment_tr":analysis_comment_tr,"spread_pct":round(spread,4) if spread is not None else None,"quality_class":qclass,
      "entry_reference_low":round(max(support,price-.5*atr),12),"entry_reference_high":round(min(price+.15*atr,(float(x.priorhigh)*1.01 if ok(x.priorhigh) else price+.15*atr)),12),
      "atr_stop_zone_low":round(stoplo,12),"atr_stop_zone_high":round(stophi,12),"structural_invalidation_reference":round(invalid,12),
      "reasons":"; ".join(reasons),"risk_flags":"; ".join(flags),
      "last_closed_1h_utc":datetime.fromtimestamp(int(x.ts)/1000,tz=timezone.utc).isoformat(),
      "disclaimer":"Research ranking only, not a probability or buy instruction. Manually review all levels."}

def main():
    primary_exchange_id = SETTINGS["exchange"]
    fallback_exchange_id = SETTINGS.get("fallback_exchange") or "okx"
    exchange_ids = list(dict.fromkeys([primary_exchange_id, fallback_exchange_id]))

    def make_exchange(exchange_id):
        return getattr(ccxt, {"gateio": "gate"}.get(exchange_id, exchange_id))({
            "enableRateLimit": True, "timeout": 8000,
            "options": {"defaultType": "spot"},
        })

    active_exchange_id = primary_exchange_id
    exchanges={}; markets_by_source={}; tickers_by_source={}
    errors=[]; results=[]; regimes={}; skipped_insufficient_history=[]; selected=[]; mover_audit_rows=[]; universe_audit_rows=[]
    snapshot_rows=[]
    price_history_samples=[]
    try:
        snapshot_slot_utc=int(os.environ.get("SCHEDULE_SLOT_UTC", "").strip())
    except ValueError:
        snapshot_slot_utc=int(datetime.now(timezone.utc).timestamp() // (3 * 60 * 60))
    # One daily archive reuses the OHLCV already fetched by the normal scan.
    snapshot_due=(snapshot_slot_utc % 8 == 0)
    try:
        # Open each public source once. OHLCV requests are still limited to the
        # selected max_symbols universe, not multiplied by the number of sources.
        for exchange_id in exchange_ids:
            ex=None
            try:
                ex=make_exchange(exchange_id)
                markets_by_source[exchange_id]=ex.load_markets()
                tickers_by_source[exchange_id]=ex.fetch_tickers()
                exchanges[exchange_id]=ex
                print(f"EXCHANGE_SCAN_SOURCE_READY={exchange_id}")
            except Exception as exc:
                errors.append({"symbol":"*","exchange":exchange_id,"timeframe":"setup","error":f"{type(exc).__name__}: {exc}"})
                print(f"EXCHANGE_UNAVAILABLE={exchange_id}:{type(exc).__name__}: {exc}")
                try: ex.close()
                except Exception: pass

        if not exchanges:
            raise RuntimeError("All exchange sources failed")
        if primary_exchange_id not in exchanges:
            active_exchange_id=next(iter(exchanges))
            print(f"FALLBACK_EXCHANGE_ACTIVE={active_exchange_id}")

        path=ROOT/"reports/spot_quality_universe.csv"
        if not path.exists():
            print("Missing reports/spot_quality_universe.csv; run quality screen first.",file=sys.stderr); return 2
        rows=list(csv.DictReader(path.open(encoding="utf-8")))
        rows.sort(key=lambda r:float(r.get("quote_volume_24h_usdt") or 0),reverse=True)

        # Benchmark context uses the primary source when available, otherwise the
        # first healthy source. It is deliberately a soft modifier.
        regime_exchange_id = primary_exchange_id if primary_exchange_id in exchanges else active_exchange_id
        regime_ex = exchanges[regime_exchange_id]
        for sym in ["BTC/USDT","ETH/USDT"]:
            regimes[sym]={}
            for tf in TFS:
                try:
                    frame=candles(regime_ex,sym,tf,RULES["ohlcv_limit"])
                    if snapshot_due:
                        snapshot_rows.extend(build_ohlcv_snapshot_rows(sym, regime_exchange_id, {tf: frame}, snapshot_slot_utc))
                    regimes[sym][tf]=regime(frame)
                    if len(frame)>1:
                        regimes[sym][tf]["return_pct"]=round((float(frame.iloc[-1].close)/float(frame.iloc[-2].close)-1)*100,4)
                    if tf=="1d":
                        for bars,label in [(30,"30d"),(60,"60d"),(90,"90d")]:
                            if len(frame)>bars:
                                regimes[sym][tf][f"return_{label}_pct"]=round((float(frame.iloc[-1].close)/float(frame.iloc[-1-bars].close)-1)*100,4)
                except Exception as e:
                    regimes[sym][tf]={"state":"unknown","error":str(e)}
                    errors.append({"symbol":sym,"timeframe":tf,"error":str(e)})

        rotation_state_path = ROOT / "config" / "radar_schedule_state.json"
        try:
            rotation_state = json.loads(rotation_state_path.read_text(encoding="utf-8"))
        except Exception:
            rotation_state = {}
        archived_history = rotation_state.get("symbol_price_history", {})
        eligible_rows=[]
        for row in rows:
            source=row.get("exchange_source") or active_exchange_id
            symbol=row.get("symbol")
            if source not in exchanges or symbol not in markets_by_source[source] or symbol not in tickers_by_source[source]:
                continue
            if symbol in ("BTC/USDT","ETH/USDT"):
                continue
            if is_non_crypto_wrapped_symbol(symbol, markets_by_source[source].get(symbol)) or is_leveraged_product(symbol, markets_by_source[source].get(symbol)):
                continue
            ticker = tickers_by_source[source].get(symbol, {})
            history_key = f"{source}:{symbol}"
            symbol_history = archived_history.get(history_key, []) if isinstance(archived_history, dict) else []
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            last_price = ticker.get("last")
            change_7d = rolling_change_pct(last_price, symbol_history, now_ms)
            peak_7d = rolling_peak_from_trough_pct(symbol_history, now_ms)
            quote_volume = float(row.get("quote_volume_24h_usdt") or 0)
            change_24h = float(row.get("change_24h_pct") or 0)
            rebound_24h = float(row.get("rebound_from_24h_low_pct") or 0)
            # The dedicated research slice now seeks quiet bases, not coins that
            # have already printed a large 24h/7d move. Strong active movers remain
            # covered by the separate priority lane.
            discovery_min_volume = float(RULES.get("discovery_base_min_quote_volume_usdt", 100000))
            max_abs_24h = float(RULES.get("discovery_base_max_abs_change_24h_pct", 8.0))
            max_abs_7d = float(RULES.get("discovery_base_max_abs_change_7d_pct", 22.0))
            quiet_24h = abs(change_24h) <= max_abs_24h
            quiet_7d = change_7d is None or abs(float(change_7d)) <= max_abs_7d
            not_already_extended = peak_7d is None or float(peak_7d) < float(RULES.get("discovery_base_max_peak_from_trough_7d_pct", 28.0))
            discovery_scan = bool(
                quote_volume >= discovery_min_volume
                and quiet_24h and quiet_7d and not_already_extended
            )
            # Liquidity is a minimum quality filter; among qualifying names,
            # flatter recent price action receives priority for OHLCV base analysis.
            liquidity_component = min(max(quote_volume, 0.0) / max(discovery_min_volume, 1.0), 10.0)
            quietness_component = max(0.0, 10.0 - abs(change_24h))
            weekly_component = max(0.0, 10.0 - abs(float(change_7d))) if change_7d is not None else 5.0
            row["change_7d_pct"] = change_7d
            row["peak_from_trough_7d_pct"] = peak_7d
            row["discovery_scan"] = discovery_scan
            row["discovery_score"] = round(
                liquidity_component * 2.0 + quietness_component + weekly_component,
                3
            ) if discovery_scan else None
            eligible_rows.append(row)

        scan_rotation_slot = int(rotation_state.get("scan_rotation_counter", 0))
        scan_batch_cursor = int(rotation_state.get("scan_batch_cursor", 0))
        selected, scan_batch = select_universe_batch(
            eligible_rows,
            batch_size=int(RULES.get("scan_batch_size", 600)),
            cursor=scan_batch_cursor,
        )
        previous_fingerprint = rotation_state.get("scan_universe_fingerprint")
        if previous_fingerprint != scan_batch["universe_fingerprint"]:
            scan_batch_cursor = 0
            selected, scan_batch = select_universe_batch(
                eligible_rows,
                batch_size=int(RULES.get("scan_batch_size", 600)),
                cursor=0,
            )
            print("SCAN_BATCH_CURSOR_RESET=universe_membership_changed")
        universe_audit_rows = build_scan_universe_audit(
            eligible_rows, selected, scan_rotation_slot,
            priority_limit=0, discovery_limit=0,
        )
        for audit_row in universe_audit_rows:
            audit_row["scan_batch_index"] = scan_batch["batch_index"]
            audit_row["scan_batch_count"] = scan_batch["batch_count"]
            audit_row["scan_status"] = (
                "SELECTED_IN_CURRENT_BATCH" if audit_row.get("selected_for_ohlcv")
                else "QUEUED_FOR_NEXT_BATCH"
            )
            audit_row["selection_bucket"] = (
                "current_batch" if audit_row.get("selected_for_ohlcv")
                else "queued_for_next_batch"
            )
        selected_keys = {(row.get("exchange_source") or active_exchange_id, row.get("symbol")) for row in selected}
        # Audit notable movers from already-fetched ticker metadata; no extra OHLCV calls.
        for market_row in eligible_rows:
            source = market_row.get("exchange_source") or active_exchange_id
            symbol = market_row.get("symbol")
            change = float(market_row.get("change_24h_pct") or 0)
            rebound = float(market_row.get("rebound_from_24h_low_pct") or 0)
            change_7d = market_row.get("change_7d_pct")
            peak_7d = market_row.get("peak_from_trough_7d_pct")
            if change < 10.0 and rebound < 8.0 and (change_7d is None or float(change_7d) < 20.0) and (peak_7d is None or float(peak_7d) < 30.0):
                continue
            selected_now = (source, symbol) in selected_keys
            mover_audit_rows.append({
                "symbol": symbol, "exchange_source": source,
                "change_24h_pct": change, "change_7d_pct": change_7d,
                "peak_from_trough_7d_pct": peak_7d, "rebound_from_24h_low_pct": rebound,
                "quote_volume_24h_usdt": market_row.get("quote_volume_24h_usdt"),
                "priority_scan": market_row.get("priority_scan"), "priority_score": market_row.get("priority_score"),
                "discovery_scan": market_row.get("discovery_scan"), "discovery_score": market_row.get("discovery_score"),
                "scan_status": "SELECTED_IN_CURRENT_BATCH" if selected_now else "QUEUED_FOR_NEXT_BATCH",
                "scan_reason": ("selected_by_stable_universe_batch_cursor" if selected_now else
                                "will_be_scanned_in_a_later_batch"),
            })
        mover_audit_rows.sort(key=lambda row: (
            max(float(row.get("change_24h_pct") or 0),
                float(row.get("change_7d_pct") or 0),
                float(row.get("peak_from_trough_7d_pct") or 0)),
            float(row.get("rebound_from_24h_low_pct") or 0),
            float(row.get("quote_volume_24h_usdt") or 0),
        ), reverse=True)
        mover_audit_rows = mover_audit_rows[:200]
        source_counts={}
        for row in selected: source_counts[row.get("exchange_source") or active_exchange_id]=source_counts.get(row.get("exchange_source") or active_exchange_id,0)+1
        print(f"CRYPTO_ELIGIBLE_UNIVERSE={len(eligible_rows)}")
        print(f"SCAN_SOURCE_COUNTS={json.dumps(source_counts,sort_keys=True)}")
        print(f"SCAN_ROTATION_SLOT={scan_rotation_slot}")
        print(f"SCAN_BATCH_INDEX={scan_batch['batch_index']}/{scan_batch['batch_count']}")
        print(f"SCAN_BATCH_CURSOR={scan_batch['cursor']}")
        print(f"SCAN_BATCH_SIZE={scan_batch['batch_size']}")
        print(f"SCAN_BATCH_NEXT_CURSOR={scan_batch['next_cursor']}")
        print("SCAN_UNIVERSE_POLICY=all_eligible_symbols_across_successive_batches")

        for i,row in enumerate(selected,1):
            sym=row["symbol"]; source=row.get("exchange_source") or active_exchange_id
            ex=exchanges[source]
            try:
                fs={tf:candles(ex,sym,tf,RULES["ohlcv_limit"]) for tf in TFS}
                for candle in fs["1d"].itertuples(index=False):
                    price_history_samples.append({
                        "symbol": sym, "exchange_source": source, "timestamp_ms": int(candle.ts),
                        "close": float(candle.close), "high": float(candle.high), "low": float(candle.low),
                    })
                if snapshot_due:
                    snapshot_rows.extend(build_ohlcv_snapshot_rows(sym, source, fs, snapshot_slot_utc))
                minimums=RULES["minimum_closed_candles"]
                if len(fs["1h"])<minimums["1h"] or len(fs["4h"])<minimums["4h"]:
                    skipped_insufficient_history.append({"symbol":sym,"exchange_source":source,"timeframe":"all","reason":"insufficient_history_minimums",
                      "closed_candles":{tf:len(fs[tf]) for tf in TFS}})
                    continue
                result=analyse(sym,fs,tickers_by_source[source][sym],row.get("quality_class","unknown"),regimes)
                result["exchange_source"]=source
                result["ticker_change_24h_pct"]=row.get("change_24h_pct")
                result["ticker_rebound_from_24h_low_pct"]=row.get("rebound_from_24h_low_pct")
                results.append(result)
            except Exception as e:
                errors.append({"symbol":sym,"exchange_source":source,"timeframe":"all","error":f"{type(e).__name__}: {e}"})
            if i%10==0 or i==len(selected): print(f"SCAN_PROGRESS={i}/{len(selected)}")
    except Exception as e:
        errors.append({"symbol":"*","timeframe":"*","error":f"{type(e).__name__}: {e}"})
        print(f"FATAL: {e}",file=sys.stderr)
    finally:
        for ex in exchanges.values():
            try: ex.close()
            except Exception: pass

    results.sort(key=lambda r:(r["status"]=="watch_candidate",r["score"]),reverse=True)
    # A ranked research watchlist remains useful even when no setup clears the stricter candidate gates.
    watchlist=results[:int(RULES.get("research_watchlist_size",20))]
    early_watchlist=sorted(
        [r for r in results if r.get("early_watch_candidate") or r.get("early_discovery_watch")],
        key=lambda r:(r.get("early_watch_score",0),r.get("potential_score_excluding_market_regime",0)),
        reverse=True
    )
    # Multi-family equal-weight percentile ranking; this is relative rank, not a probability.
    rank_features = {
        "compression": lambda r: int(bool(r.get("range_compression_watch"))),
        "obv_flow": lambda r: float(r.get("obv_flow_ratio_20h") or 0),
        "multiweek_rs": lambda r: sum(1 for v in (r.get("relative_strength_vs_btc_pct_points") or {}).values() if isinstance(v, (int, float)) and v > 0),
        "volume_change": lambda r: min(float(r.get("volume_anomaly_ratio_vs_prior_20h") or 0), 5.0),
        "breakout_readiness": lambda r: int(r.get("breakout_state") in {"approaching", "confirmed", "retest_watch"}),
        "distance_to_high": lambda r: -min(float(r.get("distance_to_30d_high_pct") or 100), float(r.get("distance_to_90d_high_pct") or 100)),
        "market_structure": lambda r: (
            3 * int(bool(r.get("rising_lows_4h"))) + 3 * int(bool(r.get("rising_highs_4h")))
            + 2 * int(bool(r.get("rising_lows_1d"))) + 2 * int(bool(r.get("rising_highs_1d")))
            + int(bool(r.get("rising_lows"))) + int(bool(r.get("rising_highs")))
            + 2 * int(r.get("trend_4h") == "bullish") + 2 * int(r.get("trend_1d") == "bullish")
        ),
        "weekly_context": lambda r: int(r.get("trend_1w") == "bullish") - int(r.get("trend_1w") == "bearish"),
    }
    for name, feature in rank_features.items():
        vals = sorted(feature(row) for row in results)
        for row in results:
            value = feature(row)
            below = sum(v < value for v in vals)
            equal = sum(v == value for v in vals)
            row.setdefault("component_percentiles", {})[name] = round(100 * (below + (equal - 1) / 2) / max(1, len(vals) - 1), 1) if len(vals) > 1 else 50.0
    for row in results:
        ranks = list(row.get("component_percentiles", {}).values())
        row["research_rank_percentile"] = round(sum(ranks) / len(ranks), 1) if ranks else 0.0
        row["rank_basis"] = "equal-weight mean of technical component percentiles; ranking only, not probability"
    top10=sorted(results, key=lambda r:(r.get("research_rank_percentile",0),r.get("score",0)), reverse=True)[:10]
    for rank, row in enumerate(top10, 1):
        row["top10_rank"] = rank
    REPORTS.mkdir(parents=True,exist_ok=True)
    scanned_by_key = {(row.get("exchange_source"), row.get("symbol")): row for row in results}
    for audit_row in mover_audit_rows:
        scanned_row = scanned_by_key.get((audit_row["exchange_source"], audit_row["symbol"]))
        if scanned_row:
            audit_row.update({
                "scan_status": "SCANNED_BUT_NOT_CONFIRMED" if scanned_row.get("alert_phase") not in {"CONFIRMED_BREAKOUT", "TRIGGER_NEAR", "EARLY_ENTRY_READY"} else "SCANNED_ACTIONABLE_PHASE",
                "alert_phase": scanned_row.get("alert_phase"), "breakout_state": scanned_row.get("breakout_state"),
                "trend_4h": scanned_row.get("trend_4h"), "trend_1d": scanned_row.get("trend_1d"),
                "spread_pct": scanned_row.get("spread_pct"), "structural_risk_pct": scanned_row.get("structural_risk_pct"),
                "resistance_room_pct": scanned_row.get("resistance_room_pct"), "risk_flags": scanned_row.get("risk_flags"),
            })
    with (REPORTS/"early_radar_universe_audit.csv").open("w",newline="",encoding="utf-8") as handle:
        audit_fields = list(universe_audit_rows[0].keys()) if universe_audit_rows else [
            "symbol","exchange_source","universe_rank_by_quote_volume","scan_rotation_slot",
            "selected_for_ohlcv","selection_bucket"
        ]
        writer=csv.DictWriter(handle,fieldnames=audit_fields,extrasaction="ignore")
        writer.writeheader(); writer.writerows(universe_audit_rows)
    mover_fields = ["symbol","exchange_source","change_24h_pct","change_7d_pct","peak_from_trough_7d_pct","rebound_from_24h_low_pct","quote_volume_24h_usdt","priority_scan","priority_score","discovery_scan","discovery_score","scan_status","scan_reason","alert_phase","breakout_state","trend_4h","trend_1d","spread_pct","structural_risk_pct","resistance_room_pct","risk_flags"]
    with (REPORTS/"early_radar_mover_audit.csv").open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=mover_fields,extrasaction="ignore"); writer.writeheader(); writer.writerows(mover_audit_rows)
    print(f"MOVER_AUDIT_ROWS={len(mover_audit_rows)}")
    report={"project":SETTINGS["project_name"],"generated_at_utc":datetime.now(timezone.utc).isoformat(),"exchange":active_exchange_id,"primary_exchange":primary_exchange_id,"fallback_exchange":fallback_exchange_id,"active_exchange_sources":list(exchanges.keys()),
      "mode":"read_only_research_no_trading","symbols_scanned":len(results),"candidate_count":sum(r["status"]=="watch_candidate" for r in results),
      "research_watchlist_count":len(watchlist),"research_watchlist":[{k:v for k,v in row.items()} for row in watchlist],
      "early_watchlist_count":len(early_watchlist),"early_watchlist":[{k:v for k,v in row.items()} for row in early_watchlist],"top10_potential_count":len(top10),"top10_potential":[{k:v for k,v in row.items()} for row in top10],
      "regimes":regimes,"errors_count":len(errors),"errors":errors,
      "skipped_insufficient_history_count":len(skipped_insufficient_history),
      "skipped_insufficient_history":skipped_insufficient_history,
      "trading_enabled":False,
      "telegram_enabled":bool(SETTINGS.get("telegram_enabled",False)),
      "telegram_status_note":"Enabled by settings; GitHub Actions secrets and actual delivery are checked by scripts/telegram_notify.py.",
"scoring_note":"Live alerts are stage-based, not score-gated. Early preparation uses independent 1h structure clues (compression, rising lows/highs and OBV-style flow); confirmed breakout uses closed 1h resistance, relative volume and 4h strength versus BTC. 4h and daily trends provide context. Scores and pattern labels are diagnostic only, not calibrated probabilities. Verified news, fundamentals, tokenomics/unlocks and holder concentration are not integrated. TP levels are conditional structural scenarios, not promises.",
      "spot_bottoming_candidate_count":sum(bool(r.get("spot_bottoming_candidate")) for r in results),
      "spot_bottoming_candidates":sorted(
          [r for r in results if r.get("spot_bottoming_candidate")],
          key=lambda r:(int(r.get("spot_bottoming_evidence_count") or 0), float(r.get("potential_score_excluding_market_regime") or 0)),
          reverse=True
      ),
      "candidates":[r for r in results if r["status"]=="watch_candidate"],"all_results":results}
    (REPORTS/"early_radar_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    eligible_results=[r for r in results if r["status"]=="watch_candidate"]
    fields=list(results[0].keys()) if results else ["symbol","score","status","risk_flags"]
    with (REPORTS/"early_radar_candidates.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(eligible_results)
    spot_bottoming_candidates = sorted(
        [r for r in results if r.get("spot_bottoming_candidate")],
        key=lambda r:(int(r.get("spot_bottoming_evidence_count") or 0), float(r.get("potential_score_excluding_market_regime") or 0)),
        reverse=True
    )
    with (REPORTS/"early_radar_spot_bottoming_candidates.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(spot_bottoming_candidates)
    with (REPORTS/"early_radar_all_results.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(results)
    with (REPORTS/"early_radar_watchlist.csv").open("w",newline="",encoding="utf-8") as f:
        watch_fields=list(watchlist[0].keys()) if watchlist else ["symbol","score","status","risk_flags"]
        w=csv.DictWriter(f,fieldnames=watch_fields,extrasaction="ignore"); w.writeheader(); w.writerows(watchlist)
    with (REPORTS/"early_radar_early_watchlist.csv").open("w",newline="",encoding="utf-8") as f:
        watch_fields=list(early_watchlist[0].keys()) if early_watchlist else ["symbol","early_watch_score","early_watch_candidate","early_watch_reasons"]
        w=csv.DictWriter(f,fieldnames=watch_fields,extrasaction="ignore"); w.writeheader(); w.writerows(early_watchlist)
    with (REPORTS/"early_radar_top10_potential.csv").open("w",newline="",encoding="utf-8") as f:
        top_fields=list(top10[0].keys()) if top10 else ["symbol","score","potential_score_excluding_market_regime","alert_phase"]
        w=csv.DictWriter(f,fieldnames=top_fields,extrasaction="ignore"); w.writeheader(); w.writerows(top10)
    # Persist scheduling state only after a sufficiently complete market scan.
    # A handful of symbols may be skipped for short history, but a widespread
    # source/API failure must not masquerade as a successful 3-hour cycle.
    attempted_count = len(selected)
    completed_count = len(results) + len(skipped_insufficient_history)
    completion_ratio = (completed_count / attempted_count) if attempted_count else 0.0
    source_coverage_complete = all(exchange_id in exchanges for exchange_id in exchange_ids)
    scan_healthy = bool(
        results and attempted_count and completion_ratio >= 0.90
        and source_coverage_complete
    )
    print(f"SCAN_SOURCE_COVERAGE_COMPLETE={str(source_coverage_complete).lower()}")
    print(f"SCAN_COMPLETION_RATIO={completion_ratio:.4f}")
    print(f"SCAN_HEALTHY={str(scan_healthy).lower()}")
    if snapshot_due and scan_healthy and snapshot_rows:
        snapshot_path = REPORTS / "early_radar_ohlcv_snapshot.csv"
        snapshot_fields = ["snapshot_slot_utc","symbol","exchange_source","timeframe","ts","open","high","low","close","volume"]
        with snapshot_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=snapshot_fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(snapshot_rows)
        print(f"OHLCV_SNAPSHOT_ROWS={len(snapshot_rows)}")
    else:
        print("OHLCV_SNAPSHOT_SKIPPED=not_daily_slot_or_unhealthy_scan")
    if scan_healthy:
        schedule_state_path = ROOT / "config" / "radar_schedule_state.json"
        try:
            approved_slot = int(os.environ.get("SCHEDULE_SLOT_UTC", "").strip())
        except ValueError:
            approved_slot = int(datetime.now(timezone.utc).timestamp() // (3 * 60 * 60))
        schedule_state_path.write_text(
            json.dumps({
                "last_successful_scan_at_utc": datetime.now(timezone.utc).isoformat(),
                "last_successful_scan_slot": approved_slot,
                "scan_rotation_counter": int(scan_rotation_slot) + 1,
                "scan_batch_cursor": int(scan_batch["next_cursor"]),
                "scan_batch_size": int(scan_batch["batch_size"]),
                "scan_universe_size": int(scan_batch["universe_size"]),
                "scan_universe_fingerprint": scan_batch["universe_fingerprint"],
                "scan_batches_required": int(scan_batch["batch_count"]),
                "symbols_scanned": len(results),
                "symbols_attempted": attempted_count,
                "symbols_completed_or_history_skipped": completed_count,
                "completion_ratio": round(completion_ratio, 4),
                "exchange": active_exchange_id, "active_exchange_sources": list(exchanges.keys()),
                "symbol_price_history": update_symbol_price_history(
                    archived_history, price_history_samples,
                    int(datetime.now(timezone.utc).timestamp() * 1000),
                ),
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print("SCHEDULE_STATE_UPDATED=radar_schedule_state.json")
    else:
        print("SCHEDULE_STATE_NOT_UPDATED=scan_incomplete_or_unhealthy", file=sys.stderr)
    print(f"SYMBOLS_SCANNED={len(results)}"); print(f"WATCH_CANDIDATES={report['candidate_count']}")
    print(f"ERROR_COUNT={len(errors)}"); print(f"SKIPPED_INSUFFICIENT_HISTORY={len(skipped_insufficient_history)}")
    print(f"RESEARCH_WATCHLIST={len(watchlist)}")
    print("TRADING_ENABLED=false")
    print(f"TELEGRAM_ENABLED_IN_SETTINGS={str(bool(SETTINGS.get('telegram_enabled', False))).lower()}")
    print("TELEGRAM_CREDENTIALS_CHECKED_BY=scripts/telegram_notify.py")
    print("REPORTS=reports/early_radar_report.json,reports/early_radar_candidates.csv,reports/early_radar_universe_audit.csv")
    return 0 if scan_healthy else 1
if __name__=="__main__": raise SystemExit(main())
