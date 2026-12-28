"""Evidence-based dynamic upside target scenarios for Spot Radar v2.

Targets are scenario levels, not probabilities or guarantees. The planner never
caps upside at +20/+30: it can describe +50%, +100% and larger extensions when
the measured structure/volatility supports them. Missing evidence stays unknown.
"""
from __future__ import annotations

import math


ATR_EXTENSIONS = (1.5, 2.5, 4.0, 6.0, 8.0)


def _positive(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError):
        return None


def _pct(entry, target):
    return (target / entry - 1.0) * 100.0


def _upside_band(pct):
    if pct < 20:
        return "below_20"
    if pct < 30:
        return "20_to_30"
    if pct < 50:
        return "30_to_50"
    if pct < 100:
        return "50_to_100"
    return "100_plus"


def build_dynamic_target_plan(
    features: dict,
    *,
    entry_price: float | None = None,
    resistance_levels: list[float] | None = None,
    breakout_confirmed: bool | None = None,
    liquidity_status: str = "unknown",
    engine_input: dict | None = None,
    market_context: dict | None = None,
    context_evidence: dict | None = None,
    horizon_bars: int = 168,
) -> dict:
    """Create structural, measured-move and ATR-extension scenarios.

    The first objective is the nearest overhead structural level when present.
    Further objectives use a confirmed base-height projection and ATR extensions.
    A high upside band is shown only when the price arithmetic supports it.
    """
    entry = _positive(entry_price if entry_price is not None else features.get("close"))
    atr = _positive(features.get("atr14"))
    if entry is None or atr is None:
        return {
            "status": "unavailable",
            "reason": "positive_entry_and_decision_atr_required",
            "scenarios": [],
            "probability": None,
            "upside_is_capped": False,
        }
    if int(horizon_bars) < 1:
        raise ValueError("horizon_bars must be positive")

    levels = list(resistance_levels or [])
    for key in ("prior_high_20", "prior_high_48", "prior_high_96", "prior_ath"):
        levels.append(features.get(key))
    valid_levels = sorted({
        round(level, 12) for raw in levels
        if (level := _positive(raw)) is not None and level > entry * 1.002
    })
    candidates = []

    for level in valid_levels:
        pct = _pct(entry, level)
        candidates.append({
            "kind": "structural_resistance",
            "target_price": level,
            "upside_pct": pct,
            "upside_band": _upside_band(pct),
            "evidence": ["prior_overhead_price_level"],
            "interpretation": "nearest overhead supply/price-memory level; not guaranteed resistance",
        })

    confirmed_breakout = breakout_confirmed is True
    base_width_pct = _positive(features.get("prior_base_range_width_48_pct"))
    breakout_level = _positive(features.get("prior_high_20"))
    if confirmed_breakout and base_width_pct is not None and breakout_level is not None:
        measured = breakout_level * (1.0 + base_width_pct / 100.0)
        if measured > entry * 1.002:
            pct = _pct(entry, measured)
            candidates.append({
                "kind": "base_height_measured_move",
                "target_price": measured,
                "upside_pct": pct,
                "upside_band": _upside_band(pct),
                "evidence": ["confirmed_breakout", "48_bar_base_height_projection"],
                "interpretation": "measured-move scenario; invalid if breakout fails back into base",
            })

    for multiple in ATR_EXTENSIONS:
        target = entry + multiple * atr
        pct = _pct(entry, target)
        candidates.append({
            "kind": "atr_extension",
            "atr_multiple": multiple,
            "target_price": target,
            "upside_pct": pct,
            "upside_band": _upside_band(pct),
            "evidence": ["decision_time_atr14"],
            "interpretation": (
                "volatility extension scenario; farther extensions require stronger "
                "demand, market breadth and liquidity than this ATR calculation alone proves"
            ),
        })

    # Merge prices that are effectively the same while preserving the richer evidence.
    merged = {}
    for candidate in candidates:
        key = round(candidate["target_price"] / entry, 4)
        if key not in merged:
            merged[key] = candidate
        else:
            merged[key]["evidence"] = sorted(set(
                merged[key]["evidence"] + candidate["evidence"]
            ))
            merged[key]["kind"] = "confluence"
            merged[key]["interpretation"] = (
                "multiple structural/volatility methods converge near this scenario level"
            )
    scenarios = sorted(merged.values(), key=lambda item: item["target_price"])

    engine_input = dict(engine_input or {})
    market_context = dict(market_context or {})
    context_evidence = dict(context_evidence or {})
    btc_regime = market_context.get("btc_regime") or {}
    flow_value = _positive(engine_input.get("spot_cvd_change"))
    taker_ratio = _positive(engine_input.get("taker_buy_sell_ratio"))
    rvol = _positive(engine_input.get("rvol"))
    tod_rvol = _positive(engine_input.get("time_of_day_rvol"))
    volume_z = engine_input.get("volume_z")
    try:
        volume_z = float(volume_z) if volume_z is not None and math.isfinite(float(volume_z)) else None
    except (TypeError, ValueError):
        volume_z = None
    relative_strength = engine_input.get("relative_strength_pct")
    try:
        relative_strength = float(relative_strength) if relative_strength is not None and math.isfinite(float(relative_strength)) else None
    except (TypeError, ValueError):
        relative_strength = None
    adx = _positive(engine_input.get("adx14"))
    plus_di = _positive(engine_input.get("plus_di14"))
    minus_di = _positive(engine_input.get("minus_di14"))
    vwap = _positive(engine_input.get("vwap"))
    volume_confirmed = bool(
        (rvol is not None and rvol >= 1.5)
        or (tod_rvol is not None and tod_rvol >= 1.5)
        or (volume_z is not None and volume_z >= 2.0)
    )
    flow_confirmed = bool(
        (flow_value is not None and flow_value > 0)
        or (taker_ratio is not None and taker_ratio >= 1.05)
    )
    trend_confirmed = bool(
        adx is not None and adx >= 20 and plus_di is not None
        and minus_di is not None and plus_di > minus_di
    )
    relative_strength_confirmed = relative_strength is not None and relative_strength > 0
    above_vwap = vwap is not None and entry >= vwap
    btc_regime_supportive = (
        btc_regime.get("status") == "available"
        and btc_regime.get("close_above_ema50") is True
    )
    liquidity_verified = liquidity_status in {"verified", "acceptable", "good"}
    support_evidence = [
        name for name, ok in (
            ("volume_expansion", volume_confirmed),
            ("positive_spot_flow", flow_confirmed),
            ("positive_relative_strength_vs_btc", relative_strength_confirmed),
            ("adx_di_trend_confirmation", trend_confirmed),
            ("price_above_vwap", above_vwap),
            ("btc_regime_above_ema50", btc_regime_supportive),
            ("liquidity_acceptable_or_verified", liquidity_verified),
            ("breakout_confirmation", confirmed_breakout),
        ) if ok
    ]
    missing_support = [
        name for name, ok in (
            ("volume_expansion", volume_confirmed),
            ("positive_spot_flow", flow_confirmed),
            ("positive_relative_strength_vs_btc", relative_strength_confirmed),
            ("adx_di_trend_confirmation", trend_confirmed),
            ("price_above_vwap", above_vwap),
            ("btc_regime_above_ema50", btc_regime_supportive),
            ("liquidity_acceptable_or_verified", liquidity_verified),
            ("breakout_confirmation", confirmed_breakout),
        ) if not ok
    ]
    risk_flags = []
    if not liquidity_verified:
        risk_flags.append("liquidity_or_exit_capacity_not_verified")
    if not flow_confirmed:
        risk_flags.append("spot_buying_flow_not_confirmed")
    if not relative_strength_confirmed:
        risk_flags.append("positive_relative_strength_not_confirmed")
    if not btc_regime_supportive:
        risk_flags.append("btc_regime_not_confirmed_supportive")
    if not confirmed_breakout:
        risk_flags.append("breakout_not_confirmed")
    for source_name in ("tokenomics", "unlock_assessment", "contract_risk"):
        source = context_evidence.get(source_name) or {}
        if source.get("status") in {None, "unknown", "not_pit_eligible", "rejected_future_data"}:
            risk_flags.append(f"{source_name}_evidence_unavailable")
        elif source.get("status") in {"high_risk", "flags_available"}:
            risk_flags.append(f"{source_name}_requires_manual_risk_review")

    for scenario in scenarios:
        pct = scenario["upside_pct"]
        required = (
            ["volume_expansion", "positive_spot_flow", "positive_relative_strength_vs_btc",
             "liquidity_acceptable_or_verified", "breakout_confirmation"]
            if pct >= 50 else
            ["volume_expansion", "positive_spot_flow", "liquidity_acceptable_or_verified"]
        )
        scenario["support_evidence"] = support_evidence
        scenario["missing_confirmation"] = [item for item in required if item in missing_support]
        scenario["scenario_class"] = (
            "extreme_stretch" if pct >= 100 else
            "stretch" if pct >= 50 else
            "structural_or_base_case" if scenario["kind"] in {
                "structural_resistance", "base_height_measured_move", "confluence"
            } else "volatility_objective"
        )
        scenario["reachability_assessment"] = (
            "evidence_supported_but_not_calibrated"
            if not scenario["missing_confirmation"] else "confirmation_missing"
        )

    if not scenarios:
        return {
            "status": "unavailable", "reason": "no_valid_target_scenarios",
            "scenarios": [], "probability": None, "upside_is_capped": False,
        }

    # Sub-20% overhead levels are checkpoints/barriers, not the primary upside
    # objective. The main base case must meet the user's minimum +20% ambition.
    checkpoints = [item for item in scenarios if item["upside_pct"] < 20.0]
    upside_objectives = [item for item in scenarios if item["upside_pct"] >= 20.0]
    first_structural = next(
        (item for item in upside_objectives
         if "prior_overhead_price_level" in item["evidence"]),
        None,
    )
    base_case = first_structural or next(
        (item for item in upside_objectives
         if "48_bar_base_height_projection" in item["evidence"]),
        None,
    ) or next(
        (item for item in upside_objectives if item.get("atr_multiple") == 2.5),
        None,
    ) or (upside_objectives[0] if upside_objectives else None)
    if base_case is None:
        risk_flags.append("no_evidence_based_objective_at_or_above_20pct")

    cautions = [
        "Target prices are scenarios, not calibrated probabilities or guarantees.",
        "ATR extensions do not establish demand, liquidity or available exit depth.",
        "Historical resistance can be invalidated by price discovery and new information.",
        "The 168-bar horizon is a measurement window, not a promise that a target will be reached.",
    ]
    if liquidity_status != "verified":
        cautions.append("Liquidity/exit capacity is not verified; large target scenarios may not be executable.")
    if not confirmed_breakout:
        cautions.append("No confirmed breakout supplied; measured-move projection is withheld.")
    return {
        "status": "scenario_plan" if base_case is not None else "below_minimum_upside_objective",
        "entry_reference_price": entry,
        "decision_atr14": atr,
        "atr_pct": atr / entry * 100.0,
        "horizon_bars": int(horizon_bars),
        "base_case": base_case,
        "checkpoints_below_20pct": checkpoints,
        "upside_objectives_20pct_and_above": upside_objectives,
        "scenarios": scenarios,
        "highest_scenario_upside_pct": max(item["upside_pct"] for item in scenarios),
        "upside_is_capped": False,
        "upside_band_definitions": {
            "below_20": "less than 20%",
            "20_to_30": "20% to less than 30%",
            "30_to_50": "30% to less than 50%",
            "50_to_100": "50% to less than 100%",
            "100_plus": "100% or more",
        },
        "liquidity_status": liquidity_status,
        "support_evidence": support_evidence,
        "risk_flags": sorted(set(risk_flags)),
        "cautions": cautions,
        "probability": None,
        "mode": "research_only_no_order_execution",
    }
