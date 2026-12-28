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
    base_width_pct = _positive(features.get("base_range_width_48_pct"))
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

    if not scenarios:
        return {
            "status": "unavailable", "reason": "no_valid_target_scenarios",
            "scenarios": [], "probability": None, "upside_is_capped": False,
        }

    first_structural = next(
        (item for item in scenarios if "prior_overhead_price_level" in item["evidence"]),
        None,
    )
    base_case = first_structural or next(
        (item for item in scenarios if item["kind"] == "base_height_measured_move"),
        None,
    ) or next(item for item in scenarios if item.get("atr_multiple") == 2.5)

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
        "status": "scenario_plan",
        "entry_reference_price": entry,
        "decision_atr14": atr,
        "atr_pct": atr / entry * 100.0,
        "horizon_bars": int(horizon_bars),
        "base_case": base_case,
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
        "cautions": cautions,
        "probability": None,
        "mode": "research_only_no_order_execution",
    }
