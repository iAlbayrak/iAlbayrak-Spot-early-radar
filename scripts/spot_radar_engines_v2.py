"""Independent Spot Radar v2 discovery engines (research-only).

Each engine can emit a candidate independently. This module deliberately does not
produce a probability, send alerts, or place orders. Thresholds are experiment
parameters and must be calibrated/ablated before they affect production ranking.
"""
from __future__ import annotations

from typing import Any


DEFAULT_EXPERIMENT_THRESHOLDS = {
    "rvol_min": 1.5,
    "volume_z_min": 2.0,
    "price_absorption_max_abs_return_pct": 3.0,
    "bbw_squeeze_percentile_max": 0.20,
    "breakout_rvol_min": 1.5,
    "momentum_rvol_min": 2.5,
    "momentum_max_extension_pct": 8.0,
    "time_of_day_rvol_min": 1.5,
    "trade_count_z_min": 2.0,
    "taker_buy_sell_ratio_min": 1.05,
    "base_range_width_48_pct_max": 8.0,
    "base_duration_min_bars": 12,
    "support_test_count_min": 2,
}


def _number(value):
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _result(state: str, reasons: list[str], evidence_families: list[str]) -> dict[str, Any]:
    return {
        "state": state,
        "candidate": state == "candidate",
        "reasons": reasons,
        "evidence_families": sorted(set(evidence_families)),
        "probability": None,
    }


def evaluate_discovery_engines(snapshot: dict, thresholds: dict | None = None) -> dict:
    """Evaluate five independent engines from a point-in-time feature snapshot.

    Input must represent one symbol and one decision timestamp, with all candle
    features computed from closed bars only.
    """
    t = {**DEFAULT_EXPERIMENT_THRESHOLDS, **(thresholds or {})}
    rvol = _number(snapshot.get("rvol"))
    time_of_day_rvol = _number(snapshot.get("time_of_day_rvol"))
    volume_z = _number(snapshot.get("volume_z"))
    trade_count_z = _number(snapshot.get("trade_count_z"))
    price_return = _number(snapshot.get("price_return_pct"))
    cvd_change = _number(snapshot.get("spot_cvd_change"))
    close = _number(snapshot.get("close"))
    vwap = _number(snapshot.get("vwap"))
    support_defended = snapshot.get("support_defended")
    higher_lows = snapshot.get("higher_lows")
    spring_reclaim = snapshot.get("spring_reclaim")
    bbw_pct = _number(snapshot.get("bbw_percentile"))
    near_resistance = snapshot.get("near_resistance")
    breakout = snapshot.get("breakout_confirmed")
    relative_strength = _number(snapshot.get("relative_strength_pct"))
    extension = _number(snapshot.get("extension_pct"))
    rsi = _number(snapshot.get("rsi14"))
    macd_histogram = _number(snapshot.get("macd_histogram"))
    taker_ratio = _number(snapshot.get("taker_buy_sell_ratio"))
    base_width = _number(snapshot.get("base_range_width_48_pct"))
    base_duration = _number(snapshot.get("base_duration_48_bars"))
    support_test_count = _number(snapshot.get("support_test_count_48"))
    breakout_retest = snapshot.get("breakout_retest_20")
    ath_discovery = snapshot.get("ath_price_discovery")
    adx = _number(snapshot.get("adx14"))
    plus_di = _number(snapshot.get("plus_di14"))
    minus_di = _number(snapshot.get("minus_di14"))
    adx_trend_min = float(t.get("adx_trend_min", 20.0))
    adx_di_bullish = (
        adx is not None and plus_di is not None and minus_di is not None
        and adx >= adx_trend_min and plus_di > minus_di
    )

    engines = {}

    volume_reasons = []
    if rvol is not None and rvol >= t["rvol_min"]:
        volume_reasons.append("relative_volume_anomaly")
    if time_of_day_rvol is not None and time_of_day_rvol >= t["time_of_day_rvol_min"]:
        volume_reasons.append("time_of_day_normalized_volume_anomaly")
    if volume_z is not None and volume_z >= t["volume_z_min"]:
        volume_reasons.append("quote_volume_zscore_anomaly")
    if trade_count_z is not None and trade_count_z >= t["trade_count_z_min"]:
        volume_reasons.append("trade_count_anomaly")
    if volume_reasons:
        engines["volume_anomaly"] = _result("candidate", volume_reasons, ["volume"])
    elif all(v is None for v in (rvol, time_of_day_rvol, volume_z, trade_count_z)):
        engines["volume_anomaly"] = _result("unknown", ["volume_baseline_unavailable"], [])
    else:
        engines["volume_anomaly"] = _result("not_candidate", ["volume_anomaly_threshold_not_met"], [])

    if any(v is None for v in (cvd_change, price_return, close, vwap)) or support_defended is None:
        engines["early_accumulation"] = _result(
            "unknown", ["executed_spot_flow_or_support_evidence_missing"], []
        )
    elif (cvd_change > 0 and abs(price_return) <= t["price_absorption_max_abs_return_pct"]
          and close >= vwap and support_defended is True):
        reasons = ["positive_spot_cvd_with_defended_support_and_limited_price_progress"]
        families = ["spot_flow", "price_response", "support"]
        if taker_ratio is not None and taker_ratio >= t["taker_buy_sell_ratio_min"]:
            reasons.append("taker_buy_notional_confirms_spot_demand")
            families.append("taker_flow")
        if (base_duration is not None and base_duration >= t["base_duration_min_bars"]
            and support_test_count is not None
            and support_test_count >= t["support_test_count_min"]):
            reasons.append("sustained_compressed_base_with_repeated_support_tests")
            families.append("accumulation_structure")
        engines["early_accumulation"] = _result("candidate", reasons, families)
    else:
        engines["early_accumulation"] = _result(
            "not_candidate", ["absorption_conditions_not_confirmed"], []
        )

    if higher_lows is None and spring_reclaim is None:
        engines["structural_reversal"] = _result("unknown", ["confirmed_structure_unavailable"], [])
    elif higher_lows is True or spring_reclaim is True:
        reasons = []
        if higher_lows is True:
            reasons.append("confirmed_higher_lows")
        if spring_reclaim is True:
            reasons.append("support_sweep_reclaim")
        engines["structural_reversal"] = _result("candidate", reasons, ["price_structure"])
    else:
        engines["structural_reversal"] = _result("not_candidate", ["reversal_structure_not_confirmed"], [])

    if ((bbw_pct is None and base_width is None)
        or (near_resistance is None and breakout_retest is None)):
        engines["breakout_preparation"] = _result(
            "unknown", ["compression_or_resistance_data_unavailable"], []
        )
    elif ((bbw_pct is not None and bbw_pct <= t["bbw_squeeze_percentile_max"]
           or (base_width is not None and base_width <= t["base_range_width_48_pct_max"]))
          and (near_resistance is True or breakout_retest is True)):
        reasons = ["compression_and_resistance_context"]
        if breakout_retest is True:
            reasons.append("breakout_retest_held")
        engines["breakout_preparation"] = _result(
            "candidate", reasons, ["volatility_compression", "price_structure"]
        )
    else:
        engines["breakout_preparation"] = _result(
            "not_candidate", ["breakout_preparation_conditions_not_met"], []
        )

    if any(v is None for v in (rvol, relative_strength, extension)) or breakout is None:
        engines["momentum_ignition"] = _result(
            "unknown", ["breakout_or_relative_strength_data_unavailable"], []
        )
    elif (breakout is True and rvol >= t["momentum_rvol_min"]
          and relative_strength > 0 and extension <= t["momentum_max_extension_pct"]):
        momentum_reasons = [
            "confirmed_breakout_with_volume_relative_strength_and_extension_control"
        ]
        momentum_families = ["price_structure", "volume", "relative_strength"]
        if adx_di_bullish:
            momentum_reasons.append("optional_adx_di_trend_confirmation")
            momentum_families.append("trend_strength")
        if macd_histogram is not None and macd_histogram > 0:
            momentum_reasons.append("positive_macd_histogram_confirmation")
            momentum_families.append("momentum")
        if rsi is not None and 50 <= rsi <= 75:
            momentum_reasons.append("rsi_positive_without_extreme_extension")
            momentum_families.append("momentum")
        if ath_discovery is True:
            momentum_reasons.append("all_time_high_price_discovery_context")
            momentum_families.append("price_discovery")
        engines["momentum_ignition"] = _result(
            "candidate", momentum_reasons, momentum_families
        )
    else:
        engines["momentum_ignition"] = _result(
            "not_candidate", ["momentum_ignition_conditions_not_met"], []
        )

    candidates = [name for name, result in engines.items() if result["candidate"]]
    return {
        "engines": engines,
        "candidate_engines": candidates,
        "has_research_candidate": bool(candidates),
        "candidate_policy": "any_independent_engine_may_generate_candidate",
        "probability": None,
    }


def apply_shared_qualification(engine_result: dict, quality: dict) -> dict:
    """Apply shared execution/data-quality qualification without erasing discovery."""
    liquidity = quality.get("liquidity_status", "unknown")
    data_quality = quality.get("data_quality_status", "unknown")
    manipulation = quality.get("manipulation_status", "unknown")
    veto_reasons = []
    if liquidity == "high_risk":
        veto_reasons.append("high_execution_risk")
    if data_quality == "invalid":
        veto_reasons.append("invalid_data_quality")
    if manipulation == "high_risk":
        veto_reasons.append("high_manipulation_risk")
    unknowns = [
        key for key, value in (("liquidity", liquidity), ("data_quality", data_quality),
                               ("manipulation", manipulation))
        if value == "unknown"
    ]
    eligible = bool(engine_result.get("has_research_candidate")) and not veto_reasons and not unknowns
    status = "vetoed" if veto_reasons else ("unknown" if unknowns else "qualified")
    return {
        **engine_result,
        "qualification": {
            "eligible_for_research_watch": eligible,
            "status": status,
            "veto_reasons": veto_reasons,
            "unknowns": unknowns,
        },
    }
