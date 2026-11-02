"""Read-only technical screening for spot early-move research; never places orders."""
from __future__ import annotations
import csv, json, math, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import ccxt
import pandas as pd
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from early_radar_shared import early_setup_points as shared_early_setup_points, obv_flow_metrics
from market_universe import is_non_crypto_wrapped_symbol, select_rotating_scan_universe


def is_equity_linked_symbol(symbol):
    """Compatibility alias for tests/reports; includes MEXC's ON share wrappers."""
    return is_non_crypto_wrapped_symbol(symbol)


def is_commodity_linked_symbol(symbol):
    base = str(symbol or "").split("/")[0].upper()
    return any(token in base for token in ("XAUT", "PAXG", "GOLD"))


ROOT=Path(__file__).resolve().parents[1]
SETTINGS=json.loads((ROOT/"config/settings.json").read_text(encoding="utf-8"))
RULES=json.loads((ROOT/"config/early_radar_rules.json").read_text(encoding="utf-8"))
REPORTS=ROOT/"reports"
TFS=["15m","1h","4h","1d"]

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
    for n in [20,50,200]: d[f"ema{n}"]=c.ewm(span=n,adjust=False).mean()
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
    for bars, label in [(30, "ret_30d"), (60, "ret_60d"), (90, "ret_90d")]:
        d[label]=(c/c.shift(bars)-1)*100
    d["upperwick"]=(d.high-pd.concat([d.open,c],axis=1).max(axis=1))/d.open.replace(0,float("nan"))*100
    return d

def calculate_score(structure, volume, entry, regime_score):
    """Normalize bounded setup points; bearish benchmark context may subtract points."""
    # Direct inputs top out at 14 structure + 12 volume/price + 5 entry + 10 regime = 41.
    return round(max(0, min(100, (structure + volume + entry + regime_score) / 41 * 100)), 1)


def technical_pattern_assessment(frame):
    """Conservative point-in-time pattern hints: Fibonacci, Parabolic SAR, candles and H&S pivots."""
    if frame is None or len(frame) < 60:
        return {"points": 0, "fibonacci_near": None, "parabolic_sar": None,
                "sar_state": "unknown", "candlestick_patterns": [],
                "head_shoulders_state": "unknown", "inverse_head_shoulders_state": "unknown",
                "reasons": ["technical_pattern_history_insufficient"]}
    d = frame.tail(120).reset_index(drop=True).copy()
    close = d.close.astype(float).to_list()
    high = d.high.astype(float).to_list()
    low = d.low.astype(float).to_list()
    opn = d.open.astype(float).to_list()
    n = len(d)
    price = close[-1]
    swing_high, swing_low = max(high[-96:]), min(low[-96:])
    span = swing_high - swing_low
    fib_levels = {str(r): swing_high - span*r for r in (0.382, 0.5, 0.618)} if span > 0 else {}
    fibonacci_near = min(fib_levels, key=lambda key: abs(price-fib_levels[key])/price) if fib_levels else None
    fib_distance_pct = abs(price-fib_levels[fibonacci_near])/price*100 if fibonacci_near else None
    fib_support = bool(fib_distance_pct is not None and fib_distance_pct <= 1.5 and price >= opn[-1])

    # Classic Parabolic SAR recurrence with acceleration-factor limits and prior-bar clamps.
    bull = close[1] >= close[0]
    sar = low[0] if bull else high[0]
    ep = high[0] if bull else low[0]
    af, max_af = 0.02, 0.20
    for i in range(1, n):
        candidate = sar + af*(ep-sar)
        if bull:
            candidate = min(candidate, low[i-1], low[i-2] if i >= 2 else low[i-1])
            if low[i] < candidate:
                bull, candidate, ep, af = False, ep, low[i], 0.02
            elif high[i] > ep:
                ep, af = high[i], min(max_af, af+0.02)
        else:
            candidate = max(candidate, high[i-1], high[i-2] if i >= 2 else high[i-1])
            if high[i] > candidate:
                bull, candidate, ep, af = True, ep, high[i], 0.02
            elif low[i] < ep:
                ep, af = low[i], min(max_af, af+0.02)
        sar = candidate

    body = abs(close[-1]-opn[-1])
    lower_wick = min(opn[-1], close[-1])-low[-1]
    upper_wick = high[-1]-max(opn[-1], close[-1])
    patterns = []
    if close[-2] < opn[-2] and close[-1] > opn[-1] and opn[-1] <= close[-2] and close[-1] >= opn[-2]:
        patterns.append("bullish_engulfing")
    if body > 0 and lower_wick >= 2*body and upper_wick <= 1.2*body and close[-1] >= opn[-1]:
        patterns.append("hammer")
    if body == 0 and lower_wick > 0 and upper_wick == 0:
        patterns.append("doji_lower_rejection")

    # Pivot-pattern hints are intentionally strict and descriptive, not trade triggers.
    peaks = [i for i in range(2, n-2) if high[i] > max(high[i-2:i]) and high[i] >= max(high[i+1:i+3])]
    troughs = [i for i in range(2, n-2) if low[i] < min(low[i-2:i]) and low[i] <= min(low[i+1:i+3])]
    hs_state, ihs_state = "not_detected", "not_detected"
    if len(peaks) >= 3:
        p1, p2, p3 = peaks[-3:]
        shoulders_close = abs(high[p1]-high[p3])/max(high[p1], high[p3]) <= 0.04
        head_higher = high[p2] >= max(high[p1], high[p3])*1.02
        between = [low[i] for i in troughs if p1 < i < p3]
        neckline = sum(between)/len(between) if len(between) >= 2 else None
        if shoulders_close and head_higher:
            hs_state = "breakdown_confirmed" if neckline is not None and price < neckline else "forming"
    if len(troughs) >= 3:
        p1, p2, p3 = troughs[-3:]
        shoulders_close = abs(low[p1]-low[p3])/max(abs(low[p1]), abs(low[p3]), 1e-12) <= 0.04
        head_lower = low[p2] <= min(low[p1], low[p3])*0.98
        between = [high[i] for i in peaks if p1 < i < p3]
        neckline = sum(between)/len(between) if len(between) >= 2 else None
        if shoulders_close and head_lower:
            ihs_state = "breakout_confirmed" if neckline is not None and price > neckline else "forming"

    sar_state = "bullish" if price > sar else "bearish"
    points = int(fib_support) + int(sar_state == "bullish") + int(bool(patterns)) + (2 if ihs_state == "breakout_confirmed" else 0)
    reasons = []
    if fib_support: reasons.append("price_reacting_at_fibonacci_retracement")
    if sar_state == "bullish": reasons.append("parabolic_sar_bullish")
    if patterns: reasons.append("bullish_candlestick:" + ",".join(patterns))
    if ihs_state == "breakout_confirmed": reasons.append("inverse_head_shoulders_neckline_breakout")
    if hs_state == "breakdown_confirmed": reasons.append("head_shoulders_neckline_breakdown_risk")
    return {"points": points, "fibonacci_near": fibonacci_near,
            "fibonacci_levels": {k: round(v, 12) for k, v in fib_levels.items()},
            "fibonacci_distance_pct": round(fib_distance_pct, 2) if fib_distance_pct is not None else None,
            "parabolic_sar": round(sar, 12), "sar_state": sar_state,
            "candlestick_patterns": patterns, "head_shoulders_state": hs_state,
            "inverse_head_shoulders_state": ihs_state, "reasons": reasons}


def libra_pattern_assessment(frame, atr=None):
    """Heuristic Libra-like reversal/continuation structure using closed OHLC candles only.

    Bullish: inverse head-and-shoulders, close above neckline after prior close at/below it.
    Bearish: head-and-shoulders, close below neckline after prior close at/above it.
    Targets follow the user's stated rules: breakout-candle close, then 1.272/1.618
    extensions of the head-to-neckline impulse. Entry references 78.6% retracement
    and first shoulder; stop sits just beyond the head. This is not a canonical
    exchange standard and remains a heuristic pending chart-labelled validation.
    """
    base = {"libra_state": "unknown", "libra_direction": None, "libra_points": 0,
            "libra_entry_786": None, "libra_first_shoulder": None, "libra_stop": None,
            "libra_tp1_break_candle_close": None, "libra_tp2_extension_1272": None,
            "libra_tp3_extension_1618": None, "libra_neckline": None,
            "libra_head": None, "libra_breakout_candle_time": None,
            "libra_reasons": ["libra_history_insufficient"]}
    if frame is None or len(frame) < 30:
        return base
    d = frame.tail(120).reset_index(drop=True).copy()
    high = d.high.astype(float).to_list()
    low = d.low.astype(float).to_list()
    close = d.close.astype(float).to_list()
    n = len(d)
    peaks = [i for i in range(2,n-2) if high[i] > max(high[i-2:i]) and high[i] >= max(high[i+1:i+3])]
    troughs = [i for i in range(2,n-2) if low[i] < min(low[i-2:i]) and low[i] <= min(low[i+1:i+3])]
    state, direction, pts, reason = "not_detected", None, 0, []
    fields = {}
    if len(troughs) >= 3:
        l,h,r = troughs[-3:]
        shoulders = abs(low[l]-low[r])/max(abs(low[l]),abs(low[r]),1e-12) <= 0.06
        head = low[h] <= min(low[l],low[r])*0.985
        neck_l = [high[i] for i in peaks if l < i < h]
        neck_r = [high[i] for i in peaks if h < i < r]
        if shoulders and head and neck_l and neck_r:
            neckline = (sum(neck_l)/len(neck_l)+sum(neck_r)/len(neck_r))/2
            amp = neckline-low[h]
            if amp > 0:
                confirmed = close[-2] <= neckline and close[-1] > neckline
                forming = close[-1] <= neckline and close[-1] >= low[r]
                state, direction = ("confirmed" if confirmed else "forming" if forming else "invalidated"), "bullish"
                fields = {"libra_neckline": neckline, "libra_head": low[h],
                          "libra_first_shoulder": low[l],
                          "libra_entry_786": low[h]+amp*(1-0.786),
                          "libra_stop": low[h]-(float(atr) if ok(atr) and float(atr)>0 else amp*0.03),
                          "libra_tp1_break_candle_close": close[-1] if confirmed else None,
                          "libra_tp2_extension_1272": neckline+amp*1.272 if confirmed else None,
                          "libra_tp3_extension_1618": neckline+amp*1.618 if confirmed else None}
                if confirmed: pts, reason = 5, ["bullish_libra_inverse_head_shoulders_neckline_close_break"]
                elif forming: pts, reason = 2, ["bullish_libra_inverse_head_shoulders_forming"]
                else: reason = ["bullish_libra_structure_invalidated"]
    if direction is None and len(peaks) >= 3:
        l,h,r = peaks[-3:]
        shoulders = abs(high[l]-high[r])/max(abs(high[l]),abs(high[r]),1e-12) <= 0.06
        head = high[h] >= max(high[l],high[r])*1.015
        neck_l = [low[i] for i in troughs if l < i < h]
        neck_r = [low[i] for i in troughs if h < i < r]
        if shoulders and head and neck_l and neck_r:
            neckline = (sum(neck_l)/len(neck_l)+sum(neck_r)/len(neck_r))/2
            amp = high[h]-neckline
            if amp > 0:
                confirmed = close[-2] >= neckline and close[-1] < neckline
                forming = close[-1] >= neckline and close[-1] <= high[r]
                state, direction = ("confirmed" if confirmed else "forming" if forming else "invalidated"), "bearish"
                fields = {"libra_neckline": neckline, "libra_head": high[h],
                          "libra_first_shoulder": high[l],
                          "libra_entry_786": high[h]-amp*(1-0.786),
                          "libra_stop": high[h]+(float(atr) if ok(atr) and float(atr)>0 else amp*0.03),
                          "libra_tp1_break_candle_close": close[-1] if confirmed else None,
                          "libra_tp2_extension_1272": neckline-amp*1.272 if confirmed else None,
                          "libra_tp3_extension_1618": neckline-amp*1.618 if confirmed else None}
                if confirmed: pts, reason = 5, ["bearish_libra_head_shoulders_neckline_close_break"]
                elif forming: pts, reason = 2, ["bearish_libra_head_shoulders_forming"]
                else: reason = ["bearish_libra_structure_invalidated"]
    ts = d.iloc[-1].get("ts")
    base.update(fields)
    base.update({"libra_state": state, "libra_direction": direction, "libra_points": pts,
                 "libra_reasons": reason or ["libra_pattern_not_detected"],
                 "libra_breakout_candle_time": datetime.fromtimestamp(int(ts)/1000,tz=timezone.utc).isoformat() if ok(ts) else None})
    for key in ("libra_entry_786","libra_first_shoulder","libra_stop","libra_tp1_break_candle_close",
                "libra_tp2_extension_1272","libra_tp3_extension_1618","libra_neckline","libra_head"):
        if ok(base.get(key)): base[key] = round(float(base[key]), 12)
    return base


def is_price_extended(return_1h, return_4h, breakout_state="not_ready"):
    """Detect price extension from price movement/structure, never from high volume alone."""
    return bool(
        breakout_state == "confirmed_extended"
        or (ok(return_1h) and abs(float(return_1h)) > 7.0)
        or (ok(return_4h) and float(return_4h) >= 15.0)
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


def rising_lows_assessment(lows, min_rises=3, tolerance_pct=0.35):
    """Detect a sequence of progressively higher swing lows without hindsight labels."""
    values = [float(v) for v in (lows or []) if ok(v) and float(v) > 0]
    if len(values) < min_rises + 2:
        return {"rising_lows": False, "rising_lows_count": 0, "rising_lows_strength_pct": None}
    # Divide the recent closed-candle window into four chronological blocks and
    # compare each block's low; this avoids treating every noisy candle as a swing.
    blocks = [values[i::4] for i in range(4)]
    block_lows = [min(b) for b in blocks if b]
    rises = sum(block_lows[i] > block_lows[i-1] * (1 + tolerance_pct / 100)
                for i in range(1, len(block_lows)))
    strength = (block_lows[-1] / block_lows[0] - 1) * 100 if block_lows[0] else None
    return {"rising_lows": bool(rises >= min_rises and strength is not None and strength > 0),
            "rising_lows_count": rises,
            "rising_lows_strength_pct": round(strength, 3) if strength is not None else None}


def rising_highs_assessment(highs, min_rises=2, tolerance_pct=0.35):
    """Detect progressively higher swing highs across recent closed 1h candles."""
    values = [float(v) for v in (highs or []) if ok(v) and float(v) > 0]
    if len(values) < min_rises + 2:
        return {"rising_highs": False, "rising_highs_count": 0, "rising_highs_strength_pct": None}
    blocks = [values[i::4] for i in range(4)]
    block_highs = [max(block) for block in blocks if block]
    rises = sum(block_highs[i] > block_highs[i-1] * (1 + tolerance_pct / 100)
                for i in range(1, len(block_highs)))
    strength = (block_highs[-1] / block_highs[0] - 1) * 100 if block_highs[0] else None
    return {"rising_highs": bool(rises >= min_rises and strength is not None and strength > 0),
            "rising_highs_count": rises,
            "rising_highs_strength_pct": round(strength, 3) if strength is not None else None}


def early_watch_assessment(*, compression, obv_watch, relative_4h, relative_30d, relative_60d, relative_90d, volume_ratio, return_1h, return_4h, rsi, close, ema20, rising_lows=False, rising_highs=False):
    """Rank quiet pre-move clues separately from confirmed/eligible setups."""
    score = 0
    reasons = []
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
    min_score = int(RULES.get("early_watch_min_score", 30))
    return {"early_watch_score": score, "early_watch_candidate": score >= min_score,
            "early_watch_reasons": reasons,
            "early_watch_note": "Selective pre-move research ranking; raw points, not probability or guaranteed return."}


def momentum_ignition_assessment(*, return_15m, volume_ratio_15m, close_15m, prior_high_15m, relative_15m, return_1h, volume_ratio_1h, compression, resistance_room_pct=None, breakout_state="not_ready"):
    """Require a real 15m range breakout with strong volume; points are not a return forecast."""
    score = 0
    reasons = []
    if not all(ok(v) for v in (return_15m, volume_ratio_15m, close_15m)):
        return {"momentum_ignition_score": 0, "momentum_ignition_candidate": False,
                "momentum_ignition_reasons": ["15m_data_incomplete"]}
    r15, v15, price = float(return_15m), float(volume_ratio_15m), float(close_15m)
    prior_high_valid = ok(prior_high_15m) and float(prior_high_15m) > 0
    broke_prior_high = bool(prior_high_valid and price > float(prior_high_15m))
    if v15 >= 2.0:
        score += 2; reasons.append("15m_volume_at_least_2x")
    elif v15 >= 1.5:
        score += 1; reasons.append("15m_volume_expansion")
    if 0.35 <= r15 <= 3.5:
        score += 2; reasons.append("15m_positive_price_impulse_not_overextended")
    elif 0.1 <= r15 < 0.35:
        score += 1; reasons.append("15m_positive_price_progress")
    if broke_prior_high and r15 > 0:
        score += 2; reasons.append("15m_close_above_prior_20_bar_high")
    if ok(relative_15m) and float(relative_15m) >= 0.75:
        score += 1; reasons.append("15m_relative_strength_vs_btc")
    if ok(return_1h) and -0.75 <= float(return_1h) <= 4.0:
        score += 1; reasons.append("1h_context_not_severely_weak_or_extended")
    if ok(volume_ratio_1h) and float(volume_ratio_1h) >= 1.2 and ok(return_1h) and float(return_1h) > 0:
        score += 1; reasons.append("1h_volume_confirms_15m_move")
    if compression:
        score += 1; reasons.append("range_compression_before_trigger")
    min_room = float(RULES.get("early_alert_min_resistance_room_pct", 5.0))
    resistance_room_ok = not (
        ok(resistance_room_pct) and 0 < float(resistance_room_pct) < min_room
        and breakout_state != "confirmed"
    )
    if not resistance_room_ok:
        reasons.append("nearby_48h_resistance_room_below_alert_floor")
    # Explicit candle/volume/structure conditions; the diagnostic score is
    # not a signal threshold.
    candidate = bool(
        0.35 <= r15 <= 3.5
        and v15 >= float(RULES.get("momentum_ignition_min_volume_ratio", 2.0))
        and broke_prior_high and resistance_room_ok
        and ok(return_1h) and -0.75 <= float(return_1h) <= 4.0
    )
    return {"momentum_ignition_score": score,
            "momentum_ignition_candidate": candidate,
            "momentum_ignition_reasons": reasons}


def early_watch_is_eligible(*, score, min_score, blocked, spread_pct, structural_risk_pct, quality_class):
    """Early research watch is discovery, not an execution approval gate."""
    if blocked or float(score) < int(min_score):
        return False
    if quality_class in {"high_execution_risk", "needs_data_review", "unknown"}:
        return False
    if ok(spread_pct) and float(spread_pct) > 1.0:
        return False
    if ok(structural_risk_pct) and float(structural_risk_pct) > 12.0:
        return False
    return True

def build_tp_plan(price, atr, risk, resistance_1h, resistance_4h, resistance_1d, trend_4h, flags, breakout_state="not_ready", support_1h=None):
    """Build targets from observed resistance and a confirmed breakout measured move.

    TP1 must have a structural target at least 20% above price. The 20% level is
    an eligibility floor, never the target price itself. TP2/TP3 are subsequent
    observed structural levels; they are omitted when the chart does not support them.
    """
    if not ok(price) or float(price) <= 0:
        return {
            "minimum_upside_target_pct": 20,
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
    minimum_target = price * 1.20
    qualified_targets = [item for item in structural_targets if item["target"] >= minimum_target]
    extended_move = "extended_move" in flags
    trend_supportive = trend_4h in {"bullish", "mixed"}
    setup_ready = breakout_state in {"confirmed", "approaching", "retest_watch"}
    target_eligible = bool(qualified_targets) and not extended_move and trend_supportive and setup_ready

    # Never force a TP1 at exactly +20%. Use the first actual structural target
    # at/above the minimum. If there is no such level, publish no TP1.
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
        tp1_status = "TREND_NOT_SUPPORTIVE_FOR_PLUS_20"
    elif not setup_ready:
        tp1_status = "BREAKOUT_CONFIRMATION_REQUIRED"
    elif not qualified_targets:
        tp1_status = "NO_STRUCTURAL_TARGET_AT_OR_ABOVE_MINIMUM"
    elif intermediate:
        tp1_status = "STRUCTURE_TARGET_WITH_INTERMEDIATE_RESISTANCE"
    else:
        tp1_status = "STRUCTURE_TARGET_CONFIRMED"

    def status_for(item, level_no):
        if item is None:
            return "NO_STRUCTURAL_EXTENSION"
        return "MEASURED_MOVE_TARGET" if item["source"] == "MEASURED_MOVE_1H_BREAKOUT" else f"STRUCTURE_TARGET_{level_no}"

    evidence_source = " + ".join(tp1["timeframes"]) if tp1 else "no qualifying structural level"
    return {
        "minimum_upside_target_pct": 20,
        "tp1_reference": round(tp1["target"], 12) if tp1 else None,
        "tp1_upside_pct": target_pct(tp1),
        "tp1_r_multiple_gross": target_r(tp1),
        "tp1_status": tp1_status,
        "tp1_source": tp1["source"] if tp1 else None,
        "tp1_evidence": (
            f"TP1 derives from {evidence_source}; targets are placed before resistance. "
            f"{len(intermediate)} intermediate resistance level(s) are shown separately."
            if tp1 else "No structurally supported target at or above +20%; TP1 intentionally omitted."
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
        "target_20_potential_eligible": bool(target_eligible),
        "overhead_resistance_levels": overhead,
        "intermediate_resistance_levels": intermediate,
        "management_guidance": {
            "tp1": "TP1 is the first supported structural target at or above +20%, not a fixed +20% price. No TP1 is issued if the market structure does not support that room.",
            "after_tp1": "TP2/TP3 are later structural levels, not fixed percentage extensions; retain them only while breakout/support structure holds.",
            "invalidation": "If price closes below structural invalidation/support, the original setup is invalidated; do not keep targets unchanged.",
        },
        "confidence_note": "Targets are structural price scenarios, not calibrated probabilities. Historical point-in-time testing must establish hit rates and maximum adverse excursion before score bands can be interpreted probabilistically."
    }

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
    """Derive closed weekly/monthly structure from closed daily candles; never uses future data."""
    unknown = {"weekly_state": "unknown", "monthly_state": "unknown", "quarterly_state": "unknown", "yearly_state": "unknown",
               "daily_history_days": int(len(daily)),
               "weekly_bars": 0, "monthly_bars": 0, "quarterly_bars": 0,
               "weekly_return_pct": None, "monthly_return_pct": None, "quarterly_return_pct": None, "year_return_365d_pct": None,
               "distance_to_365d_high_pct": None, "distance_to_365d_low_pct": None}
    if daily is None or len(daily) < 30:
        return unknown
    d = daily.copy()
    d["dt"] = pd.to_datetime(d["ts"], unit="ms", utc=True)
    d = d.set_index("dt").sort_index()
    # Resample only already-closed daily candles. The daily fetcher removes the live candle.
    weekly = d.resample("W-SUN", label="right", closed="right").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna(subset=["close"])
    monthly = d.resample("MS").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna(subset=["close"])
    quarterly = d.resample("QS").agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna(subset=["close"])
    out = dict(unknown)
    out.update({"weekly_bars": int(len(weekly)), "monthly_bars": int(len(monthly)), "quarterly_bars": int(len(quarterly))})
    if len(weekly) >= 20:
        wc = weekly["close"]
        e20 = wc.ewm(span=20, adjust=False).mean()
        out["weekly_state"] = "bullish" if wc.iloc[-1] > e20.iloc[-1] and e20.iloc[-1] >= e20.iloc[-5] else ("bearish" if wc.iloc[-1] < e20.iloc[-1] and e20.iloc[-1] <= e20.iloc[-5] else "mixed")
        if len(wc) >= 5 and wc.iloc[-5] > 0:
            out["weekly_return_pct"] = round((wc.iloc[-1] / wc.iloc[-5] - 1) * 100, 2)
    if len(monthly) >= 6:
        mc = monthly["close"]
        e3 = mc.ewm(span=3, adjust=False).mean()
        e6 = mc.ewm(span=6, adjust=False).mean()
        out["monthly_state"] = "bullish" if mc.iloc[-1] > e3.iloc[-1] >= e6.iloc[-1] else ("bearish" if mc.iloc[-1] < e3.iloc[-1] <= e6.iloc[-1] else "mixed")
        if len(mc) >= 3 and mc.iloc[-3] > 0:
            out["monthly_return_pct"] = round((mc.iloc[-1] / mc.iloc[-3] - 1) * 100, 2)
    if len(quarterly) >= 4:
        qc = quarterly["close"]
        qema = qc.ewm(span=4, adjust=False).mean()
        out["quarterly_state"] = "bullish" if qc.iloc[-1] > qema.iloc[-1] and qema.iloc[-1] >= qema.iloc[-2] else ("bearish" if qc.iloc[-1] < qema.iloc[-1] and qema.iloc[-1] <= qema.iloc[-2] else "mixed")
        if len(qc) >= 2 and qc.iloc[-2] > 0:
            out["quarterly_return_pct"] = round((qc.iloc[-1] / qc.iloc[-2] - 1) * 100, 2)
    last_price = float(daily["close"].iloc[-1])
    if len(d) >= 366 and float(d["close"].iloc[-366]) > 0:
        out["year_return_365d_pct"] = round((last_price / float(d["close"].iloc[-366]) - 1) * 100, 2)
        yr = out["year_return_365d_pct"]
        ema200 = float(d["close"].ewm(span=200, adjust=False).mean().iloc[-1])
        out["yearly_state"] = "bullish" if yr > 0 and last_price >= ema200 else ("bearish" if yr < 0 and last_price < ema200 else "mixed")
    high365 = float(d["high"].tail(365).max())
    low365 = float(d["low"].tail(365).min())
    if last_price > 0:
        out["distance_to_365d_high_pct"] = round((high365 / last_price - 1) * 100, 2)
        out["distance_to_365d_low_pct"] = round((last_price / low365 - 1) * 100, 2) if low365 > 0 else None
    out["daily_history_days"] = int(len(daily))
    return out

def analyse(symbol,fs,ticker,qclass,regimes):
    h15=features(fs["15m"]); h=features(fs["1h"]); f=features(fs["4h"]); day=features(fs["1d"]); higher=higher_timeframe_context(fs["1d"])
    x,y=h.iloc[-1],f.iloc[-1]; z=day.iloc[-1] if len(day) else None; price=float(x.close)
    atr=float(x.atr) if ok(x.atr) and x.atr>0 else price*.03
    if price<=0: raise ValueError("invalid close")
    prior_h=h.iloc[:-1]
    support=float(prior_h.low.tail(48).min()) if len(prior_h) else float(h.low.min())
    resistance=float(prior_h.high.tail(48).max()) if len(prior_h) else float(h.high.max())
    resistance_4h=float(f.high.tail(30).max()) if len(f) else None
    resistance_1d=float(day.high.tail(30).max()) if len(day)>=20 else None
    rsi=float(x.rsi) if ok(x.rsi) else 50; vr=float(x.vr) if ok(x.vr) else 0
    price15=float(h15.iloc[-1].close) if len(h15) else price
    ret15=(price15/float(h15.iloc[-2].close)-1)*100 if len(h15)>1 and float(h15.iloc[-2].close)>0 else None
    vr15=float(h15.iloc[-1].vr) if len(h15) and ok(h15.iloc[-1].vr) else None
    prior_high15=float(h15.iloc[-1].priorhigh) if len(h15) and ok(h15.iloc[-1].priorhigh) else None
    ret1=(price/float(h.iloc[-2].close)-1)*100
    ret4=(price/float(h.iloc[-5].close)-1)*100 if len(h)>5 else 0
    room=(resistance/price-1)*100 if resistance>price else 0
    above=(price/support-1)*100 if support>0 else 999
    breakout_confirmed=bool(price>resistance and ok(x.vr) and float(x.vr)>=1.5 and ret1>0)
    breakout=assess_breakout(price, resistance, float(x.priorhigh) if ok(x.priorhigh) else None, vr, ret1, ret4, atr, float(x.upperwick) if ok(x.upperwick) else None)
    breakout_state=breakout["state"]
    patterns=technical_pattern_assessment(h)
    libra=libra_pattern_assessment(h, atr)
    spread=None
    if ok(ticker.get("bid")) and ok(ticker.get("ask")) and ticker["bid"]>0 and ticker["ask"]>=ticker["bid"]:
        spread=(ticker["ask"]-ticker["bid"])/((ticker["ask"]+ticker["bid"])/2)*100
    structure=0; reasons=[]; flags_daily_unknown=False
    if x.close>x.ema20>x.ema50: reasons.append("1h EMA20>EMA50 (context only)")
    if higher["weekly_state"] == "bullish": reasons.append("weekly structure supportive (derived from closed daily candles)")
    elif higher["weekly_state"] == "bearish": reasons.append("weekly structure bearish; long-term overhead risk")
    if higher["monthly_state"] == "bullish": reasons.append("monthly structure supportive (limited recent history)")
    elif higher["monthly_state"] == "bearish": reasons.append("monthly structure bearish; avoid treating short-term bounce as full trend reversal")
    if y.close>y.ema20>y.ema50: structure+=9; reasons.append("4h trend bullish")
    if z is not None and len(day)>=55 and z.close>z.ema20: structure+=5; reasons.append("daily close above EMA20")
    elif z is None or len(day)<55: flags_daily_unknown=True
    else: flags_daily_unknown=False
    if rsi>75: reasons.append("RSI overbought veto/context")
    if ok(x.priorhigh) and price>=x.priorhigh*.985 and price<=x.priorhigh*1.025: reasons.append("near prior 20-bar breakout level (context only)")
    if breakout_confirmed:
        reasons.append("confirmed close above prior 48h high with relative-volume expansion")
    if breakout_state == "approaching": reasons.append("breakout approaching: price within 2% of 48h resistance with supportive volume")
    elif breakout_state == "retest_watch": reasons.append("breakout-level retest watch: price holding near prior resistance")
    reasons.extend(breakout.get("reasons", []))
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
    regime_score=0; btc=regimes.get("BTC/USDT",{}); eth=regimes.get("ETH/USDT",{})
    if btc.get("1h",{}).get("state")=="bullish": regime_score+=3
    if btc.get("4h",{}).get("state")=="bullish": regime_score+=5
    if eth.get("4h",{}).get("state")=="bullish": regime_score+=3
    if btc.get("4h",{}).get("state")=="bearish": regime_score-=5; flags.append("btc_4h_bearish")
    if btc.get("1d",{}).get("state")=="bearish": regime_score-=3; flags.append("btc_daily_bearish")
    regime_score=max(-8,min(10,regime_score))
    # Relative strength is measured against BTC using matched closed-candle horizons.
    rel={}
    for tf,df,benchmark_key in [("15m",h15,"15m"),("1h",h,"1h"),("4h",f,"4h"),("1d",day,"1d")]:
        if len(df)>1:
            coin_ret=(float(df.iloc[-1].close)/float(df.iloc[-2].close)-1)*100
            btc_ret=regimes.get("BTC/USDT",{}).get(benchmark_key,{}).get("return_pct")
            rel[tf]=round(coin_ret-float(btc_ret),3) if ok(btc_ret) else None
        else: rel[tf]=None
    if rel.get("4h") is not None and rel["4h"]>2:
        reasons.append("4h relative strength vs BTC")
    elif rel.get("4h") is not None and rel["4h"] < -3:
        flags.append("underperforming_btc_4h")
    # Range contraction can be an early watch clue, never a standalone bullish signal.
    compression=False
    if ok(x.range_pct) and ok(x.range_pct_prev) and x.range_pct_prev>0:
        compression=float(x.range_pct)<=float(x.range_pct_prev)*0.75
    for label in ("30d","60d","90d"):
        coin_col=f"ret_{label}"
        coin_value=float(day.iloc[-1][coin_col]) if len(day) and ok(day.iloc[-1].get(coin_col)) else None
        btc_value=regimes.get("BTC/USDT",{}).get("1d",{}).get(f"return_{label}_pct")
        rel[label]=round(coin_value-float(btc_value),3) if ok(coin_value) and ok(btc_value) else None
    early_setup_points, early_reasons=shared_early_setup_points(
        rel.get("4h"), compression, breakout_confirmed,
        rel.get("30d"), rel.get("60d"), rel.get("90d")
    )
    reasons.extend(early_reasons)
    # Keep compression, OBV, breakout readiness and chart patterns out of legacy additive score; they are ranked once in independent families.
    early_setup_points = 0
    if patterns.get("head_shoulders_state") == "breakdown_confirmed":
        entry=max(0, entry-3)
        flags.append("head_shoulders_breakdown_risk")
    reasons.extend(patterns.get("reasons", []))
    score=calculate_score(structure,volume,entry+early_setup_points,regime_score)
    # Separate raw setup potential from benchmark context so a strong coin setup
    # is not confused with a favourable overall market regime.
    potential_score=calculate_score(structure,volume,entry+early_setup_points,0)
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
      "daily_trend_unknown_short_history":5,"structural_stop_too_wide":25,"invalid_structural_risk":50}
    risk_score=max(0,min(100,quality_risk+sum(flag_risk.get(flag,0) for flag in set(flags))))
    severe_quality=qclass in set(RULES.get("severe_quality_veto_classes",["high_execution_risk","needs_data_review"]))
    blocking_flags=set(RULES["blocking_flags"])
    # Nearby resistance is expected in an imminent-breakout/retest setup; it is not
    # an automatic veto when the breakout classifier explicitly identifies that setup.
    if breakout_state in {"approaching","confirmed","retest_watch"}:
        blocking_flags.discard("limited_resistance_room")
    # Wide stop remains visible as risk context; do not silently veto a potential mover.
    blocked=any(a in flags for a in blocking_flags) or severe_quality or "invalid_structural_risk" in flags
    tp_flags=list(flags)
    if is_price_extended(ret1, ret4, breakout_state):
        if "extended_move" not in tp_flags: tp_flags.append("extended_move")
    tp_plan=build_tp_plan(price,atr,risk,resistance,resistance_4h,resistance_1d,regime(fs["4h"])["state"],tp_flags,breakout_state,support_1h=support)
    # A confirmed structural breakout is not vetoed merely because a +20%
    # target is absent. Targets remain optional evidence on the Telegram card.
    confirmed_structure = bool(
        breakout_state == "confirmed"
        and ok(vr) and float(vr) >= float(RULES.get("breakout_min_volume_ratio_1h", 1.5))
        and ok(ret1) and float(ret1) > 0
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
    )
    eligible = bool(not blocked and confirmed_structure and not is_price_extended(ret1, ret4, breakout_state))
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
    lows_1h = list(fs["1h"].low.tail(int(RULES.get("rising_lows_lookback_1h", 24))).astype(float))
    rising_lows = rising_lows_assessment(lows_1h)
    highs_1h = list(fs["1h"].high.tail(int(RULES.get("rising_lows_lookback_1h", 24))).astype(float))
    rising_highs = rising_highs_assessment(highs_1h)
    early_watch = early_watch_assessment(
        compression=compression, obv_watch=obv_accumulation_watch,
        rising_lows=rising_lows["rising_lows"],
        relative_4h=rel.get("4h"), relative_30d=rel.get("30d"),
        relative_60d=rel.get("60d"), relative_90d=rel.get("90d"),
        volume_ratio=vr, return_1h=ret1, return_4h=ret4, rsi=rsi,
        close=price, ema20=float(x.ema20) if ok(x.ema20) else None,
        rising_highs=rising_highs["rising_highs"]
    )
    overhead_rooms = [
        float(level["distance_pct"])
        for level in (tp_plan.get("overhead_resistance_levels") or [])
        if ok(level.get("distance_pct")) and float(level["distance_pct"]) > 0
    ]
    nearest_overhead_room = min(overhead_rooms) if overhead_rooms else None
    momentum_ignition = momentum_ignition_assessment(
        return_15m=ret15, volume_ratio_15m=vr15, close_15m=price15,
        prior_high_15m=prior_high15, relative_15m=rel.get("15m"),
        return_1h=ret1, volume_ratio_1h=vr, compression=compression,
        resistance_room_pct=nearest_overhead_room, breakout_state=breakout_state
    )
    # Three explicit stages: preparation, breakout confirmation, and trade evaluation.
    # A setup is never promoted to trade-candidate solely by an early-watch score.
    preparation_evidence_count = sum((
        bool(compression),
        bool(rising_lows["rising_lows"]),
        bool(rising_highs["rising_highs"]),
        bool(obv_accumulation_watch),
    ))
    preparation_ready = bool(
        preparation_evidence_count >= 2
        and ok(nearest_overhead_room)
        and 0 < nearest_overhead_room <= float(RULES.get("preparation_max_resistance_distance_pct", 8.0))
        and (not ok(ret4) or float(ret4) > -8.0)
    )
    breakout_confirmed = bool(
        breakout_state == "confirmed"
        and ok(vr) and float(vr) >= float(RULES.get("breakout_min_volume_ratio_1h", 1.5))
        and ok(ret1) and float(ret1) > 0
        and ok(rel.get("4h")) and float(rel.get("4h")) > 0
    )
    # Stage-based eligibility replaces the old raw-score threshold. A setup
    # needs at least two independent accumulation clues, or a nearby trigger /
    # confirmed breakout. Execution quality and structural invalidation remain.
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
    extended_move = ("extended_move" in flags or is_price_extended(ret1, ret4, breakout_state))
    if extended_move:
        alert_phase = "ALREADY_MOVING_WAIT_FOR_RETEST"
    elif momentum_ignition["momentum_ignition_candidate"]:
        alert_phase = "MOMENTUM_IGNITION"
    elif breakout_state == "confirmed":
        alert_phase = "CONFIRMED_BREAKOUT"
    elif breakout_state in {"approaching", "retest_watch"}:
        alert_phase = "TRIGGER_NEAR"
    elif early_watch["early_watch_candidate"] and not extended_move:
        alert_phase = "ACCUMULATION_COMPRESSION_WATCH"
    else:
        alert_phase = "MONITOR"
    analysis_comment_tr=build_support_resistance_comment(price,support,resistance,regime(fs["1h"])["state"],regime(fs["4h"])["state"],room,flags)
    # Removed legacy 70-100 score: floor and near-constant TP bonuses were misleading.
    return {"symbol":symbol,"price_last_closed_1h":price,"price_last_closed_15m":price15,"return_15m_pct":round(ret15,2) if ok(ret15) else None,"relative_volume_15m":round(vr15,2) if ok(vr15) else None,"score":score,
      "potential_score_excluding_market_regime":potential_score,"risk_score_heuristic_0_100":risk_score,"alert_phase":alert_phase,
      "take_profit_plan":tp_plan,
      "rising_lows":rising_lows["rising_lows"],"rising_lows_count":rising_lows["rising_lows_count"],"rising_lows_strength_pct":rising_lows["rising_lows_strength_pct"],"rising_highs":rising_highs["rising_highs"],"rising_highs_count":rising_highs["rising_highs_count"],"rising_highs_strength_pct":rising_highs["rising_highs_strength_pct"],"preparation_stage_ready":preparation_ready,"breakout_stage_confirmed":breakout_confirmed,
      "setup_tier":tier,"status":"watch_candidate" if eligible else "monitor_or_reject",
      "score_components":{"structure":structure,"volume_price":volume,"entry_room":entry,"early_setup":early_setup_points,"btc_eth_regime":regime_score},
      "score_model_audit":{
        "direct_score_inputs":{"structure":structure,"volume_price":volume,"entry_room":entry,"btc_eth_regime":regime_score},
        "normalization_denominator":41,
        "technical_pattern_points_reported_only":patterns.get("points",0),
        "libra_points_reported_only":libra.get("libra_points",0),
        "direct_score_excludes":["Fibonacci proximity","Parabolic SAR state","candlestick patterns","head-and-shoulders pattern points","Libra pattern points","OBV flow points","range compression points","breakout readiness points"],
        "note":"The main score and equal-weight research percentile rank are separate models. Do not add reported-only pattern points to the main score without independent historical validation."
      },
      "analysis_evidence_groups":{
        "structure_and_patterns":{
          "fibonacci_near":patterns.get("fibonacci_near"),
          "fibonacci_distance_pct":patterns.get("fibonacci_distance_pct"),
          "parabolic_sar_state":patterns.get("sar_state"),
          "candlestick_patterns":patterns.get("candlestick_patterns",[]),
          "head_shoulders_state":patterns.get("head_shoulders_state"),
          "inverse_head_shoulders_state":patterns.get("inverse_head_shoulders_state"),
          "libra_state":libra.get("libra_state"),
          "libra_direction":libra.get("libra_direction"),
          "libra_points":libra.get("libra_points",0),
          "libra_reasons":libra.get("libra_reasons",[])
        },
        "price_volume_and_early_flow":{
          "momentum_ignition":momentum_ignition,
          "relative_volume_15m":round(vr15,4) if ok(vr15) else None,
          "return_15m_pct":round(ret15,3) if ok(ret15) else None,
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
      "technical_pattern_points":patterns.get("points",0),"fibonacci_near":patterns.get("fibonacci_near"),
      "fibonacci_levels":patterns.get("fibonacci_levels",{}),"fibonacci_distance_pct":patterns.get("fibonacci_distance_pct"),
      "parabolic_sar":patterns.get("parabolic_sar"),"parabolic_sar_state":patterns.get("sar_state"),
      "candlestick_patterns":"; ".join(patterns.get("candlestick_patterns",[])),
      "head_shoulders_state":patterns.get("head_shoulders_state"),
      "inverse_head_shoulders_state":patterns.get("inverse_head_shoulders_state"),
      **libra,
      "momentum_ignition_score":momentum_ignition["momentum_ignition_score"],"momentum_ignition_candidate":momentum_ignition["momentum_ignition_candidate"],"momentum_ignition_reasons":"; ".join(momentum_ignition["momentum_ignition_reasons"]),
      "early_watch_score":early_watch["early_watch_score"],
      "early_watch_candidate":early_watch["early_watch_candidate"],
      "early_watch_reasons":"; ".join(early_watch["early_watch_reasons"]),
      "early_watch_note":early_watch["early_watch_note"],
      "fundamentals_status":"unknown_not_integrated" if "fundamentals_unknown" in flags else "integrated",
      "relative_strength_vs_btc_pct_points":rel,"range_compression_watch":compression,"base_duration_hours":int(min(20,len(h))),"base_depth_pct":round(float(x.range_pct),2) if ok(x.range_pct) else None,"listing_age_status":"unknown_not_integrated","unlock_status":"unknown_not_integrated","multi_exchange_confirmation_status":"not_integrated","distance_to_30d_high_pct":round(distance_high30,2) if high30 is not None else None,"distance_to_90d_high_pct":round(distance_high90,2) if high90 is not None else None,
      "obv_flow_ratio_20h":obv_metrics["obv_flow_ratio"],"obv_price_return_20h_pct":obv_metrics["obv_price_return_pct"],"obv_accumulation_watch":obv_accumulation_watch,
      "structural_risk_pct":round(risk_pct,2) if risk_pct is not None else None,"tradability_label":("NOT_ACTIONABLE_SPREAD" if spread is not None and spread>1.0 else "NOT_ACTIONABLE_STOP" if risk_pct is not None and risk_pct>12 else "QUALITY_UNKNOWN" if qclass in {"unknown","needs_data_review"} else "RESEARCH_LIQUIDITY_OK" if qclass=="liquidity_ok_for_research" else "CAUTION"),
      "stop_model":"48h structural support minus 4h ATR buffer; R targets use this exact distance",
      "trend_1h":regime(fs["1h"])["state"],"trend_4h":regime(fs["4h"])["state"],"trend_1d":regime(fs["1d"])["state"],
      "higher_timeframe_context":higher,"trend_1w":higher["weekly_state"],"trend_1M":higher["monthly_state"],
      "trend_3M":higher["quarterly_state"],"trend_1y":higher["yearly_state"],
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
    ex=getattr(ccxt,SETTINGS["exchange"])({"enableRateLimit":True,"timeout":8000,"options":{"defaultType":"spot"}})
    errors=[]; results=[]; regimes={}; skipped_insufficient_history=[]
    try:
        markets=ex.load_markets(); tickers=ex.fetch_tickers()
        path=ROOT/"reports/spot_quality_universe.csv"
        if not path.exists():
            print("Missing reports/spot_quality_universe.csv; run quality screen first.",file=sys.stderr); return 2
        rows=list(csv.DictReader(path.open(encoding="utf-8")))
        rows.sort(key=lambda r:float(r.get("quote_volume_24h_usdt") or 0),reverse=True)
        for s in ["BTC/USDT","ETH/USDT"]:
            regimes[s]={}
            for tf in TFS:
                try:
                    frame=candles(ex,s,tf,RULES["ohlcv_limit"])
                    regimes[s][tf]=regime(frame)
                    if len(frame)>1:
                        regimes[s][tf]["return_pct"]=round((float(frame.iloc[-1].close)/float(frame.iloc[-2].close)-1)*100,4)
                    if tf=="1d":
                        for bars,label in [(30,"30d"),(60,"60d"),(90,"90d")]:
                            if len(frame)>bars:
                                regimes[s][tf][f"return_{label}_pct"]=round((float(frame.iloc[-1].close)/float(frame.iloc[-1-bars].close)-1)*100,4)
                except Exception as e: regimes[s][tf]={"state":"unknown","error":str(e)}; errors.append({"symbol":s,"timeframe":tf,"error":str(e)})
        eligible_rows = [r for r in rows if r.get("symbol") in markets and r.get("symbol") in tickers
                        and r.get("symbol") not in ("BTC/USDT", "ETH/USDT")
                        and not is_non_crypto_wrapped_symbol(r.get("symbol"), markets.get(r.get("symbol")))]
        rotation_hours = max(1, int(RULES.get("scan_rotation_interval_hours", 3)))
        scan_rotation_slot = int(datetime.now(timezone.utc).timestamp() // (rotation_hours * 3600))
        selected = select_rotating_scan_universe(
            eligible_rows,
            max_symbols=int(RULES["max_symbols"]),
            core_symbols=int(RULES.get("scan_core_symbols", 150)),
            slot=scan_rotation_slot,
        )
        print(f"CRYPTO_ELIGIBLE_UNIVERSE={len(eligible_rows)}")
        print(f"SCAN_ROTATION_SLOT={scan_rotation_slot}")
        print(f"SCAN_CORE_SYMBOLS={min(int(RULES.get('scan_core_symbols', 150)), len(selected))}")
        print(f"SCAN_ROTATING_SYMBOLS={max(0, len(selected)-int(RULES.get('scan_core_symbols', 150)))}")
        for i,row in enumerate(selected,1):
            s=row["symbol"]
            try:
                fs={tf:candles(ex,s,tf,RULES["ohlcv_limit"]) for tf in TFS}
                minimums=RULES["minimum_closed_candles"]
                # Do not discard every newer listing just because daily history is short.
                # 1h/4h must support structure analysis; daily trend is marked unknown if short.
                if len(fs["15m"])<int(minimums.get("15m", 40)) or len(fs["1h"])<minimums["1h"] or len(fs["4h"])<minimums["4h"]:
                    skipped_insufficient_history.append({"symbol":s,"timeframe":"all","reason":"insufficient_history_minimums",
                      "closed_candles":{tf:len(fs[tf]) for tf in TFS}})
                    continue
                results.append(analyse(s,fs,tickers[s],row.get("quality_class","unknown"),regimes))
            except Exception as e: errors.append({"symbol":s,"timeframe":"all","error":f"{type(e).__name__}: {e}"})
            if i%10==0 or i==len(selected): print(f"SCAN_PROGRESS={i}/{len(selected)}")
    except Exception as e:
        errors.append({"symbol":"*","timeframe":"*","error":f"{type(e).__name__}: {e}"}); print(f"FATAL: {e}",file=sys.stderr)
    finally:
        try: ex.close()
        except Exception: pass
    results.sort(key=lambda r:(r["status"]=="watch_candidate",r["score"]),reverse=True)
    # A ranked research watchlist remains useful even when no setup clears the stricter candidate gates.
    watchlist=results[:int(RULES.get("research_watchlist_size",20))]
    early_watchlist=sorted([r for r in results if r.get("early_watch_candidate")], key=lambda r:(r.get("early_watch_score",0),r.get("potential_score_excluding_market_regime",0)), reverse=True)
    momentum_watchlist=sorted([r for r in results if r.get("momentum_ignition_candidate")], key=lambda r:(r.get("momentum_ignition_score",0),r.get("relative_volume_15m") or 0), reverse=True)[:50]
    # Seven-family equal-weight percentile ranking; this is relative rank, not a probability.
    rank_features = {
        "compression": lambda r: int(bool(r.get("range_compression_watch"))),
        "obv_flow": lambda r: float(r.get("obv_flow_ratio_20h") or 0),
        "multiweek_rs": lambda r: sum(1 for v in (r.get("relative_strength_vs_btc_pct_points") or {}).values() if isinstance(v, (int, float)) and v > 0),
        "volume_change": lambda r: min(float(r.get("volume_anomaly_ratio_vs_prior_20h") or 0), 5.0),
        "breakout_readiness": lambda r: int(r.get("breakout_state") in {"approaching", "confirmed", "retest_watch"}),
        "distance_to_high": lambda r: -min(float(r.get("distance_to_30d_high_pct") or 100), float(r.get("distance_to_90d_high_pct") or 100)),
        "higher_timeframe_alignment": lambda r: (int(r.get("trend_1w") == "bullish") - int(r.get("trend_1w") == "bearish") + int(r.get("trend_1M") == "bullish") - int(r.get("trend_1M") == "bearish") + int(r.get("trend_3M") == "bullish") - int(r.get("trend_3M") == "bearish") + int(r.get("trend_1y") == "bullish") - int(r.get("trend_1y") == "bearish")),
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
        row["rank_basis"] = "equal-weight mean of seven within-scan component percentiles; ranking only, not probability"
    top10=sorted(results, key=lambda r:(r.get("research_rank_percentile",0),r.get("score",0)), reverse=True)[:10]
    for rank, row in enumerate(top10, 1):
        row["top10_rank"] = rank
    REPORTS.mkdir(parents=True,exist_ok=True)
    report={"project":SETTINGS["project_name"],"generated_at_utc":datetime.now(timezone.utc).isoformat(),"exchange":SETTINGS["exchange"],
      "mode":"read_only_research_no_trading","symbols_scanned":len(results),"candidate_count":sum(r["status"]=="watch_candidate" for r in results),
      "research_watchlist_count":len(watchlist),"research_watchlist":[{k:v for k,v in row.items()} for row in watchlist],
      "early_watchlist_count":len(early_watchlist),"early_watchlist":[{k:v for k,v in row.items()} for row in early_watchlist],"momentum_ignition_watchlist_count":len(momentum_watchlist),"momentum_ignition_watchlist":[{k:v for k,v in row.items()} for row in momentum_watchlist],"top10_potential_count":len(top10),"top10_potential":[{k:v for k,v in row.items()} for row in top10],
      "regimes":regimes,"errors_count":len(errors),"errors":errors,
      "skipped_insufficient_history_count":len(skipped_insufficient_history),
      "skipped_insufficient_history":skipped_insufficient_history,
      "trading_enabled":False,
      "telegram_enabled":bool(SETTINGS.get("telegram_enabled",False)),
      "telegram_status_note":"Enabled by settings; GitHub Actions secrets and actual delivery are checked by scripts/telegram_notify.py.",
      "scoring_note":"Spot-only research score, not a calibrated probability. The main score normalizes its direct inputs against 41 maximum points and is diagnostic, not a hard live-alert gate. Live confirmed alerts use breakout, in-range entry, +20% scenario, structural-stop and tradability checks; early-watch alerts use a separate 0–44 score and risk gates. Score includes BTC/ETH context; potential_score_excluding_market_regime isolates setup points; risk_score_heuristic_0_100 is a penalty index where higher means more risk. Market-cap rank has no direct score bonus or penalty. Technical layer includes closed 15m momentum ignition, 1h/4h/daily trend/EMA/RSI/ATR, volume and relative strength, OBV-style flow proxy, compression, breakout/retest, Fibonacci, Parabolic SAR, basic candles and heuristic head-and-shoulders patterns. Verified news, fundamentals, tokenomics/unlocks, holder concentration and news/fundamentals remain unintegrated; Libra-like pattern detection is heuristic and requires chart-labelled validation. TP1 +20%, TP2 +30%, TP3 +50% are conditional scenarios, not promises. Historical point-in-time calibration of this exact combined score is still required before interpreting score bands as hit-rate differences.",
      "candidates":[r for r in results if r["status"]=="watch_candidate"],"all_results":results}
    (REPORTS/"early_radar_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    eligible_results=[r for r in results if r["status"]=="watch_candidate"]
    fields=list(results[0].keys()) if results else ["symbol","score","status","risk_flags"]
    with (REPORTS/"early_radar_candidates.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(eligible_results)
    with (REPORTS/"early_radar_all_results.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(results)
    with (REPORTS/"early_radar_watchlist.csv").open("w",newline="",encoding="utf-8") as f:
        watch_fields=list(watchlist[0].keys()) if watchlist else ["symbol","score","status","risk_flags"]
        w=csv.DictWriter(f,fieldnames=watch_fields,extrasaction="ignore"); w.writeheader(); w.writerows(watchlist)
    with (REPORTS/"early_radar_early_watchlist.csv").open("w",newline="",encoding="utf-8") as f:
        watch_fields=list(early_watchlist[0].keys()) if early_watchlist else ["symbol","early_watch_score","early_watch_candidate","early_watch_reasons"]
        w=csv.DictWriter(f,fieldnames=watch_fields,extrasaction="ignore"); w.writeheader(); w.writerows(early_watchlist)
    with (REPORTS/"early_radar_momentum_ignition.csv").open("w",newline="",encoding="utf-8") as f:
        momentum_fields=list(momentum_watchlist[0].keys()) if momentum_watchlist else ["symbol","momentum_ignition_score","momentum_ignition_candidate","return_15m_pct","relative_volume_15m","momentum_ignition_reasons"]
        w=csv.DictWriter(f,fieldnames=momentum_fields,extrasaction="ignore"); w.writeheader(); w.writerows(momentum_watchlist)
    with (REPORTS/"early_radar_top10_potential.csv").open("w",newline="",encoding="utf-8") as f:
        top_fields=list(top10[0].keys()) if top10 else ["symbol","score","potential_score_excluding_market_regime","alert_phase"]
        w=csv.DictWriter(f,fieldnames=top_fields,extrasaction="ignore"); w.writeheader(); w.writerows(top10)
    print(f"SYMBOLS_SCANNED={len(results)}"); print(f"WATCH_CANDIDATES={report['candidate_count']}")
    print(f"ERROR_COUNT={len(errors)}"); print(f"SKIPPED_INSUFFICIENT_HISTORY={len(skipped_insufficient_history)}")
    print(f"RESEARCH_WATCHLIST={len(watchlist)}")
    print(f"MOMENTUM_IGNITION_CANDIDATES={len(momentum_watchlist)}")
    print("TRADING_ENABLED=false")
    print(f"TELEGRAM_ENABLED_IN_SETTINGS={str(bool(SETTINGS.get('telegram_enabled', False))).lower()}")
    print("TELEGRAM_CREDENTIALS_CHECKED_BY=scripts/telegram_notify.py")
    print("REPORTS=reports/early_radar_report.json,reports/early_radar_candidates.csv")
    return 0 if results else 1
if __name__=="__main__": raise SystemExit(main())
