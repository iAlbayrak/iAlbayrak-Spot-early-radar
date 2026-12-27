"""Contextual risk and confirmation analysis for Spot Radar v2.

Consumes normalized, timestamp-guarded source envelopes from the shared pipeline.
Thresholds are experimental cautions, not calibrated probabilities or automatic
entry gates. Missing source data remains unknown.
"""
from __future__ import annotations

from typing import Any


DEFAULT_CONTEXT_THRESHOLDS = {
    "spread_caution_bps": 50.0,
    "depth_imbalance_caution_abs": 0.70,
    "funding_caution_abs_decimal": 0.0005,
    "unlock_caution_pct_float": 5.0,
    "holder_top10_caution_share": 0.80,
    "social_top_author_caution_share": 0.30,
    "social_repeated_text_caution_share": 0.20,
    "dex_top_pool_caution_share": 0.80,
}

HARD_CONTRACT_RISK_FLAGS = (
    "is_honeypot",
    "is_blacklisted",
    "hidden_owner",
    "can_take_back_ownership",
    "selfdestruct",
    "owner_change_balance",
)


def _number(value: Any) -> float | None:
    try:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return number
    except (TypeError, ValueError):
        return None


def _source_data(evidence: dict, key: str) -> dict | None:
    item = evidence.get(key) or {}
    if item.get("status") not in {"available", "partial", "flags_available", "measured"}:
        return None
    data = item.get("data")
    return data if isinstance(data, dict) else None


def evaluate_contextual_evidence(
    evidence: dict,
    thresholds: dict | None = None,
) -> dict:
    """Summarize market, liquidity, derivatives, tokenomics, social and risk context."""
    t = {**DEFAULT_CONTEXT_THRESHOLDS, **(thresholds or {})}
    observations: dict[str, Any] = {}
    cautions: list[str] = []
    vetoes: list[str] = []
    unknown_sources: list[str] = []

    for key in (
        "market_context", "orderbook", "derivatives", "onchain", "holders",
        "tokenomics", "unlock_assessment", "catalysts", "social",
        "contract_risk", "dex",
    ):
        if _source_data(evidence, key) is None:
            unknown_sources.append(key)

    market = _source_data(evidence, "market_context")
    if market is not None:
        btc = market.get("btc_regime") or {}
        observations["market_regime"] = {
            "btc_regime_status": btc.get("status", "unknown"),
            "btc_close_above_ema50": btc.get("close_above_ema50"),
            "btc_close_above_ema200": btc.get("close_above_ema200"),
            "asset_relative_strength_vs_btc_pct": _number(market.get("relative_strength_vs_btc_pct")),
            "eth_relative_strength_vs_btc_pct": _number(market.get("eth_relative_strength_vs_btc_pct")),
            "sector_breadth_status": (market.get("sector_breadth") or {}).get("status", "unknown"),
            "interpretation": "regime_context_not_a_universal_directional_gate",
        }

    book = _source_data(evidence, "orderbook")
    if book is not None:
        spread = _number(book.get("spread_bps"))
        imbalance = _number(book.get("depth_imbalance_1pct"))
        bid_depth = _number(book.get("bid_depth_1pct_quote"))
        ask_depth = _number(book.get("ask_depth_1pct_quote"))
        observations["orderbook"] = {
            "spread_bps": spread,
            "bid_depth_1pct_quote": bid_depth,
            "ask_depth_1pct_quote": ask_depth,
            "depth_imbalance_1pct": imbalance,
            "interpretation": "snapshot_liquidity_context_not_cancel_fill_or_executable_impact",
        }
        if spread is not None and spread > float(t["spread_caution_bps"]):
            cautions.append("wide_orderbook_spread")
        if imbalance is not None and abs(imbalance) > float(t["depth_imbalance_caution_abs"]):
            cautions.append("strong_one_sided_displayed_depth")

    derivatives = _source_data(evidence, "derivatives")
    if derivatives is not None:
        funding = derivatives.get("funding") or {}
        funding_rate = _number(funding.get("rate_decimal"))
        oi_change = _number(derivatives.get("open_interest_change_1h_pct"))
        observations["derivatives"] = {
            "open_interest_change_1h_pct": oi_change,
            "funding_rate_decimal": funding_rate,
            "long_short_ratio_status": (derivatives.get("long_short_ratio") or {}).get("status", "unknown"),
            "liquidations_status": (derivatives.get("liquidations") or {}).get("status", "unknown"),
            "interpretation": "positioning_context_not_spot_demand_or_directional_proof",
        }
        if funding_rate is not None and abs(funding_rate) > float(t["funding_caution_abs_decimal"]):
            cautions.append("extreme_perpetual_funding_context")

    onchain = _source_data(evidence, "onchain")
    if onchain is not None:
        derived = onchain.get("derived") or {}
        availability = onchain.get("availability") or {}
        observations["onchain"] = {
            "mvrv_ratio": _number(derived.get("mvrv_ratio")),
            "mvrv_availability": availability.get("mvrv_ratio", "unknown"),
            "sopr_availability": availability.get("sopr", "unknown"),
            "whale_availability": availability.get("whale_balances", "unknown"),
            "exchange_netflow_availability": availability.get("exchange_netflow", "unknown"),
            "historical_pit_eligible": onchain.get("historical_pit_eligible"),
            "interpretation": "provider_coverage_and_methodology_limited_no_price_proxy",
        }

    holders = _source_data(evidence, "holders")
    if holders is not None:
        concentration = holders.get("concentration") or holders
        top10 = _number(concentration.get("top10_share"))
        observations["holders"] = {
            "holder_count": concentration.get("holder_count"),
            "top1_share": _number(concentration.get("top1_share")),
            "top10_share": top10,
            "hhi": _number(concentration.get("hhi")),
            "labels_status": holders.get("labels_status", "unknown_unlabeled_addresses"),
            "interpretation": "concentration_is_not_whale_identity_or_exchange_attribution",
        }
        if top10 is not None and top10 > float(t["holder_top10_caution_share"]):
            cautions.append("high_top10_holder_concentration")

    unlock = _source_data(evidence, "unlock_assessment") or _source_data(evidence, "tokenomics")
    if unlock is not None:
        assessments = unlock.get("results") if isinstance(unlock.get("results"), list) else []
        values = []
        for row in assessments:
            assessment = row.get("assessment") or {}
            pct = _number(assessment.get("unlock_pct_float"))
            if pct is not None:
                values.append(pct)
        direct_pct = _number(unlock.get("unlock_pct_float"))
        if direct_pct is not None:
            values.append(direct_pct)
        maximum = max(values) if values else None
        observations["tokenomics"] = {
            "max_observed_unlock_pct_float": maximum,
            "assessed_events": len(values),
            "source_verified_events": sum(
                bool((row.get("assessment") or {}).get("source_verified")) for row in assessments
            ),
            "interpretation": "point_in_time_schedule_context_not_a_supply_cutoff",
        }
        if maximum is not None and maximum > float(t["unlock_caution_pct_float"]):
            cautions.append("large_forward_unlock_relative_to_float")

    catalysts = _source_data(evidence, "catalysts")
    if catalysts is not None:
        events = catalysts.get("events") or []
        verified = [event for event in events if event.get("verified") is True]
        observations["catalysts"] = {
            "event_count": len(events),
            "verified_event_count": len(verified),
            "pending_review_count": len(events) - len(verified),
            "interpretation": "unverified_news_is_not_positive_catalyst_evidence",
        }

    social = _source_data(evidence, "social")
    if social is not None:
        attention = social.get("attention") or social
        top_author_share = _number(attention.get("top_author_post_share"))
        repeated_share = _number(attention.get("repeated_text_post_share"))
        observations["social"] = {
            "post_count": attention.get("post_count"),
            "unique_author_count": attention.get("unique_author_count"),
            "top_author_post_share": top_author_share,
            "repeated_text_post_share": repeated_share,
            "bot_filter_status": attention.get("bot_filter_status", "unknown"),
            "interpretation": "platform_limited_attention_not_verified_organic_demand",
        }
        if top_author_share is not None and top_author_share > float(t["social_top_author_caution_share"]):
            cautions.append("social_attention_concentrated_in_few_authors")
        if repeated_share is not None and repeated_share > float(t["social_repeated_text_caution_share"]):
            cautions.append("social_repeated_text_or_coordination_risk")

    contract = _source_data(evidence, "contract_risk")
    if contract is not None:
        flags = contract.get("flags") or {}
        active_flags = [name for name in HARD_CONTRACT_RISK_FLAGS if flags.get(name) is True]
        observations["contract_risk"] = {
            "provider": contract.get("provider"),
            "active_high_risk_flags": active_flags,
            "all_flags": flags,
            "interpretation": "provider_flags_are_risk_indicators_not_a_safety_guarantee",
        }
        vetoes.extend(f"contract_risk_{name}" for name in active_flags)

    dex = _source_data(evidence, "dex")
    if dex is not None:
        top_share = _number(dex.get("top_pool_liquidity_share"))
        observations["dex"] = {
            "pool_count": dex.get("pool_count"),
            "total_pool_liquidity_usd": _number(dex.get("total_pool_liquidity_usd")),
            "total_volume_24h_usd": _number(dex.get("total_volume_24h_usd")),
            "buy_sell_txn_ratio_24h": _number(dex.get("buy_sell_txn_ratio_24h")),
            "top_pool_liquidity_share": top_share,
            "universe": "dex_separate_from_cex_spot",
        }
        if top_share is not None and top_share > float(t["dex_top_pool_caution_share"]):
            cautions.append("dex_liquidity_concentrated_in_one_pool")

    if vetoes:
        risk_status = "high_risk"
    elif cautions:
        risk_status = "caution"
    elif observations:
        risk_status = "observed_no_configured_caution"
    else:
        risk_status = "unknown"

    return {
        "status": "measured" if observations else "unknown",
        "risk_status": risk_status,
        "observations": observations,
        "cautions": sorted(set(cautions)),
        "veto_reasons": sorted(set(vetoes)),
        "unknown_sources": sorted(set(unknown_sources)),
        "thresholds": t,
        "policy": "context thresholds are experimental cautions; only explicit high-risk contract flags veto research-watch qualification; no probabilities are produced",
    }
