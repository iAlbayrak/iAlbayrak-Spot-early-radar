"""Shared point-in-time Spot Radar v2 research pipeline.

The same entry point can be called by a future live adapter and historical replay.
It is intentionally isolated from the legacy scanner/notifier until validation gates pass.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from spot_radar_features_v2 import (
    build_ohlcv_features,
    build_trade_flow_features,
    feature_availability,
)
from spot_radar_engines_v2 import evaluate_discovery_engines, apply_shared_qualification
from spot_radar_context_analysis_v2 import evaluate_contextual_evidence
from spot_radar_target_planner_v2 import build_dynamic_target_plan


_CONTEXT_SOURCE_KEYS = (
    "market_context", "orderbook", "derivatives", "onchain", "holders",
    "tokenomics", "unlock_assessment", "catalysts", "social",
    "contract_risk", "dex",
)


def _fuse_context_evidence(context: dict, decision_time_ms: int) -> dict:
    """Preserve optional source evidence while enforcing as-of and PIT guards."""
    source_meta = context.get("source") or {}
    shared_observed = source_meta.get("observed_at_ms", source_meta.get("as_of_ms"))
    fused = {}
    for key in _CONTEXT_SOURCE_KEYS:
        payload = context.get(key)
        if payload is None:
            fused[key] = {"status": "unknown", "reason": "source_not_attached", "data": None}
            continue
        if not isinstance(payload, dict):
            fused[key] = {"status": "unknown", "reason": "invalid_source_payload", "data": None}
            continue
        status = payload.get("status", "available")
        observed = payload.get("observed_at_ms", payload.get("as_of_ms", shared_observed))
        if observed is None and payload.get("as_of_utc"):
            parsed = pd.to_datetime(payload["as_of_utc"], utc=True, errors="coerce")
            observed = int(parsed.timestamp() * 1000) if pd.notna(parsed) else None
        if observed is None:
            fused[key] = {"status": "unknown", "reason": "observation_time_missing", "data": payload}
            continue
        observed = int(observed)
        if observed > int(decision_time_ms):
            fused[key] = {"status": "rejected_future_data", "observed_at_ms": observed, "data": None}
            continue
        if payload.get("historical_pit_eligible") is False:
            fused[key] = {"status": "not_pit_eligible", "observed_at_ms": observed, "data": None}
            continue
        fused[key] = {"status": status, "observed_at_ms": observed, "data": payload}
    return fused


def build_research_snapshot(
    candles: pd.DataFrame,
    trades: Optional[pd.DataFrame] = None,
    context: Optional[dict] = None,
    thresholds: Optional[dict] = None,
    precomputed_features: Optional[pd.DataFrame] = None,
) -> dict:
    """Build one symbol/decision-time snapshot from closed OHLCV and optional trades.

    The caller is responsible for removing the currently open candle and for
    aligning candles, trades and context to the same as-of timestamp.
    """
    context = dict(context or {})
    features = precomputed_features if precomputed_features is not None else build_ohlcv_features(candles)
    if features.empty:
        raise ValueError("no valid closed candles supplied")
    if "timestamp" not in features.columns or "timestamp" not in candles.columns:
        raise ValueError("features and candles must include timestamps")
    feature_ts = pd.to_numeric(pd.Series([features.iloc[-1]["timestamp"]]), errors="coerce").iloc[0]
    candle_ts = pd.to_numeric(candles["timestamp"], errors="coerce").max()
    if pd.notna(feature_ts) and pd.notna(candle_ts):
        timestamp_matches = float(feature_ts) == float(candle_ts)
    else:
        feature_dt = pd.to_datetime(features.iloc[-1]["timestamp"], utc=True, errors="coerce")
        candle_dt = pd.to_datetime(candles["timestamp"], utc=True, errors="coerce").max()
        timestamp_matches = pd.notna(feature_dt) and pd.notna(candle_dt) and feature_dt == candle_dt
    if not timestamp_matches:
        raise ValueError("precomputed features must end at the latest supplied decision candle")
    latest = features.iloc[-1]
    decision_time_raw = latest["timestamp"]
    if pd.api.types.is_numeric_dtype(features["timestamp"]):
        decision_time_ms = int(float(decision_time_raw))
    else:
        decision_dt = pd.to_datetime(decision_time_raw, utc=True, errors="coerce")
        decision_time_ms = int(decision_dt.timestamp() * 1000) if pd.notna(decision_dt) else 0
    # Live callers may provide a decision timestamp later than the candle's
    # open timestamp (e.g. scan time after the bar has closed). Historical
    # replay leaves this unset and remains anchored to its historical bar.
    supplied_decision_time = context.get("decision_time_ms")
    if supplied_decision_time is not None:
        decision_time_ms = int(supplied_decision_time)
    context_evidence = _fuse_context_evidence(context, decision_time_ms)
    flow = build_trade_flow_features(trades) if trades is not None and not trades.empty else None

    def value(name):
        raw = latest.get(name)
        return None if pd.isna(raw) else float(raw)

    cvd_change = None
    taker_buy_sell_ratio = None
    if flow is not None and len(flow) >= 2:
        raw = flow.iloc[-1].get("cvd_change_100")
        cvd_change = None if pd.isna(raw) else float(raw)
        ratio_raw = flow.iloc[-1].get("taker_buy_sell_ratio_100")
        taker_buy_sell_ratio = None if pd.isna(ratio_raw) else float(ratio_raw)
    prior_high = value("prior_high_20")
    close = value("close")
    extension = (
        (close / prior_high - 1.0) * 100.0
        if close is not None and prior_high is not None and prior_high > 0 else None
    )
    near_resistance = context.get("near_resistance")
    if near_resistance is None and extension is not None:
        near_resistance = -2.0 <= extension <= 2.0
    support_defended = context.get("support_defended")
    if support_defended is None:
        raw = latest.get("support_defended_20")
        support_defended = bool(raw) if not pd.isna(raw) else None
    higher_lows = context.get("higher_lows")
    if higher_lows is None:
        raw = latest.get("higher_lows_confirmed")
        higher_lows = bool(raw) if not pd.isna(raw) else None
    spring_reclaim = context.get("spring_reclaim")
    if spring_reclaim is None:
        raw = latest.get("spring_reclaim_20")
        spring_reclaim = bool(raw) if not pd.isna(raw) else None
    breakout_confirmed = context.get("breakout_confirmed")
    if breakout_confirmed is None and prior_high is not None and close is not None:
        breakout_confirmed = bool(
            close > prior_high
            and (value("rvol20") or 0) >= float((thresholds or {}).get("breakout_rvol_min", 1.5))
            and (value("return_1bar_pct") or 0) > 0
        )

    engine_input = {
        "rvol": value("rvol20"),
        "time_of_day_rvol": value("time_of_day_rvol"),
        "volume_z": value("quote_volume_z50"),
        "trade_count_z": value("trade_count_z50"),
        "price_return_pct": value("return_1bar_pct"),
        "rsi14": value("rsi14"),
        "macd_histogram": value("macd_histogram"),
        "base_range_width_48_pct": value("base_range_width_48_pct"),
        "base_range_percentile100": value("base_range_percentile100"),
        "base_duration_48_bars": value("base_duration_48_bars"),
        "support_test_count_48": value("support_test_count_48"),
        "breakout_retest_20": bool(latest.get("breakout_retest_20")) if not pd.isna(latest.get("breakout_retest_20")) else None,
        "ath_price_discovery": bool(latest.get("ath_price_discovery")) if not pd.isna(latest.get("ath_price_discovery")) else None,
        "taker_buy_sell_ratio": taker_buy_sell_ratio,
        "spot_cvd_change": cvd_change,
        "close": close,
        "vwap": value("vwap24"),
        "support_defended": support_defended,
        "higher_lows": higher_lows,
        "spring_reclaim": spring_reclaim,
        "adx14": value("adx14"),
        "plus_di14": value("plus_di14"),
        "minus_di14": value("minus_di14"),
        "adx_di_bullish": bool(latest.get("adx_di_bullish")) if not pd.isna(latest.get("adx_di_bullish")) else None,
        "bbw_percentile": value("bbw_percentile100"),
        "near_resistance": near_resistance,
        "breakout_confirmed": breakout_confirmed,
        "relative_strength_pct": context.get("relative_strength_pct"),
        "extension_pct": extension if extension is not None else context.get("extension_pct"),
    }
    engines = evaluate_discovery_engines(engine_input, thresholds)
    context_analysis = evaluate_contextual_evidence(context_evidence, context.get("context_thresholds"))
    quality = dict(context.get("quality") or {})
    if context_analysis.get("veto_reasons"):
        quality["manipulation_status"] = "high_risk"
    qualification = apply_shared_qualification(engines, quality)
    availability = feature_availability(features, flow)
    feature_row = {}
    for key, raw in latest.items():
        if pd.isna(raw):
            feature_row[key] = None
        elif hasattr(raw, "item"):
            feature_row[key] = raw.item()
        else:
            feature_row[key] = raw
    target_plan = build_dynamic_target_plan(
        feature_row,
        entry_price=close,
        breakout_confirmed=breakout_confirmed,
        liquidity_status=quality.get("liquidity_status", "unknown"),
        engine_input=engine_input,
        market_context=context.get("market_context"),
        context_evidence=context_evidence,
    )
    return {
        "as_of": str(latest["timestamp"]),
        "features": feature_row,
        "feature_availability": availability,
        "engine_input": engine_input,
        "context_evidence": context_evidence,
        "context_evidence_availability": {key: value["status"] for key, value in context_evidence.items()},
        "context_analysis": context_analysis,
        "target_plan": target_plan,
        "discovery": qualification,
        "mode": "research_only_no_order_execution",
        "probability": None,
    }
