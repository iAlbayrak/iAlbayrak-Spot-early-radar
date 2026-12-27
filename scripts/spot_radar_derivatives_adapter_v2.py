"""Optional public perpetual-market context adapter for Spot Radar v2.

This module reads public derivatives market data only. It contains no private
account methods, trading methods, order placement or liquidation execution.
All fields are contextual and must not be interpreted as directional proof.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import ccxt


def make_derivatives_exchange(exchange_id: str = "binanceusdm"):
    exchange_class = getattr(ccxt, exchange_id, None)
    if exchange_class is None:
        raise ValueError(f"unsupported CCXT derivatives exchange: {exchange_id}")
    return exchange_class({
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {"defaultType": "swap"},
    })


def resolve_perpetual_symbol(exchange, spot_symbol: str) -> str | None:
    """Resolve exact base/quote perpetual contract; never guess by ticker text."""
    markets = exchange.load_markets()
    spot = spot_symbol.split(":")[0]
    parts = spot.split("/")
    if len(parts) != 2:
        return None
    base, quote = parts
    candidates = [
        (symbol, market) for symbol, market in markets.items()
        if market.get("swap") and market.get("base") == base
        and market.get("quote") == quote and market.get("settle") == quote
        and market.get("active", True)
    ]
    if len(candidates) != 1:
        return None
    return candidates[0][0]


def _safe_call(exchange, method_name: str, *args):
    method = getattr(exchange, method_name, None)
    capability = getattr(exchange, "has", {}).get(method_name.replace("fetch_", "fetch").replace("_", ""), None)
    if not callable(method) or capability is False:
        return {"status": "unknown", "reason": "endpoint_not_supported"}
    try:
        value = method(*args)
        if value is None:
            return {"status": "unknown", "reason": "empty_response"}
        return {"status": "available", "data": value}
    except Exception as exc:
        return {
            "status": "unknown",
            "reason": "public_endpoint_error",
            "error_type": type(exc).__name__,
        }


def collect_derivatives_context(exchange, spot_symbol: str) -> dict[str, Any]:
    perp_symbol = resolve_perpetual_symbol(exchange, spot_symbol)
    if perp_symbol is None:
        return {
            "spot_symbol": spot_symbol,
            "status": "unknown",
            "reason": "no_unique_matching_perpetual_contract",
            "source": getattr(exchange, "id", "unknown"),
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
        }

    oi = _safe_call(exchange, "fetch_open_interest", perp_symbol)
    funding = _safe_call(exchange, "fetch_funding_rate", perp_symbol)
    oi_data = oi.get("data") if oi["status"] == "available" else {}
    funding_data = funding.get("data") if funding["status"] == "available" else {}

    long_short = {"status": "unknown", "reason": "endpoint_not_supported"}
    if callable(getattr(exchange, "fetch_long_short_ratio", None)):
        long_short = _safe_call(exchange, "fetch_long_short_ratio", perp_symbol, "1h")

    oi_history = {"status": "unknown", "reason": "endpoint_not_supported"}
    if callable(getattr(exchange, "fetch_open_interest_history", None)):
        oi_history = _safe_call(exchange, "fetch_open_interest_history", perp_symbol, "1h", None, 2)

    oi_history_data = oi_history.get("data") if oi_history["status"] == "available" else []
    oi_change_pct = None
    if isinstance(oi_history_data, list) and len(oi_history_data) >= 2:
        old = oi_history_data[-2].get("openInterestValue") or oi_history_data[-2].get("openInterestAmount")
        new = oi_history_data[-1].get("openInterestValue") or oi_history_data[-1].get("openInterestAmount")
        try:
            if float(old) > 0:
                oi_change_pct = (float(new) / float(old) - 1.0) * 100.0
        except (TypeError, ValueError):
            oi_change_pct = None

    return {
        "spot_symbol": spot_symbol,
        "perpetual_symbol": perp_symbol,
        "status": "partial" if oi["status"] == "available" or funding["status"] == "available" else "unknown",
        "open_interest": {
            "status": oi["status"],
            "amount": oi_data.get("openInterestAmount"),
            "notional": oi_data.get("openInterestValue"),
            "timestamp": oi_data.get("timestamp"),
        },
        "open_interest_change_1h_pct": oi_change_pct,
        "funding": {
            "status": funding["status"],
            "rate_decimal": funding_data.get("fundingRate"),
            "next_funding_timestamp": funding_data.get("fundingTimestamp"),
        },
        "long_short_ratio": long_short,
        "open_interest_history": oi_history,
        "liquidations": {
            "status": "unknown",
            "reason": "not_implemented_by_this_adapter",
        },
        "source": getattr(exchange, "id", "unknown"),
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "interpretation": "context_only_not_directional_proof",
    }
