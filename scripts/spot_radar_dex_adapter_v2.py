"""Public DexScreener token-pool adapter for the separate DEX discovery universe.

No API key or paid service is used. Pool data is market activity, not proof of
organic users, holder distribution, safe contract code or deployer integrity.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.request import Request, urlopen


BASE_URL = "https://api.dexscreener.com/token-pairs/v1"


def _valid_chain_id(chain_id: str) -> bool:
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]{2,40}", str(chain_id or "")))


def _valid_address(address: str) -> bool:
    # EVM hex address or Solana base58-like address. Exact chain validation
    # remains the caller's responsibility.
    value = str(address or "")
    return bool(re.fullmatch(r"0x[a-fA-F0-9]{40}", value) or
                re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", value))


def fetch_token_pairs(chain_id: str, token_address: str, timeout: int = 15) -> list[dict]:
    if not _valid_chain_id(chain_id) or not _valid_address(token_address):
        raise ValueError("valid chain_id and token contract address are required")
    url = f"{BASE_URL}/{chain_id}/{token_address}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "SpotRadarResearch/2.0"})
    with urlopen(request, timeout=timeout) as response:
        if int(getattr(response, "status", 200)) != 200:
            raise RuntimeError(f"DexScreener HTTP status {response.status}")
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, list):
        raise ValueError("unexpected DexScreener token-pairs response")
    return payload


def _number(value):
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None


def summarize_token_pools(chain_id: str, token_address: str, pairs: list[dict]) -> dict:
    normalized = []
    target = token_address.lower()
    for pair in pairs or []:
        if str(pair.get("chainId", "")).lower() != chain_id.lower():
            continue
        base = pair.get("baseToken") or {}
        quote = pair.get("quoteToken") or {}
        if target not in {str(base.get("address", "")).lower(),
                          str(quote.get("address", "")).lower()}:
            continue
        liquidity = _number((pair.get("liquidity") or {}).get("usd"))
        volume_24h = _number((pair.get("volume") or {}).get("h24"))
        txns = (pair.get("txns") or {}).get("h24") or {}
        buys = _number(txns.get("buys"))
        sells = _number(txns.get("sells"))
        created = _number(pair.get("pairCreatedAt"))
        age_hours = None
        if created is not None:
            # DexScreener pairCreatedAt is Unix milliseconds.
            age_hours = max(0.0, (datetime.now(timezone.utc).timestamp() * 1000 - created) / 3_600_000)
        normalized.append({
            "pair_address": pair.get("pairAddress"),
            "dex_id": pair.get("dexId"),
            "url": pair.get("url"),
            "base_symbol": base.get("symbol"),
            "quote_symbol": quote.get("symbol"),
            "price_usd": _number(pair.get("priceUsd")),
            "liquidity_usd": liquidity,
            "volume_24h_usd": volume_24h,
            "buys_24h": buys,
            "sells_24h": sells,
            "age_hours": age_hours,
            "fdv_usd": _number(pair.get("fdv")),
            "market_cap_usd": _number(pair.get("marketCap")),
        })
    normalized.sort(key=lambda item: item["liquidity_usd"] or 0, reverse=True)
    total_liquidity = sum(item["liquidity_usd"] or 0 for item in normalized)
    total_volume = sum(item["volume_24h_usd"] or 0 for item in normalized)
    total_buys = sum(item["buys_24h"] or 0 for item in normalized)
    total_sells = sum(item["sells_24h"] or 0 for item in normalized)
    top_liquidity = normalized[0]["liquidity_usd"] if normalized else None
    return {
        "status": "available" if normalized else "unknown",
        "universe": "dex_separate_from_cex_spot",
        "chain_id": chain_id,
        "token_address": token_address,
        "pool_count": len(normalized),
        "total_pool_liquidity_usd": total_liquidity if normalized else None,
        "total_volume_24h_usd": total_volume if normalized else None,
        "buys_24h": total_buys if normalized else None,
        "sells_24h": total_sells if normalized else None,
        "buy_sell_txn_ratio_24h": total_buys / total_sells if total_sells > 0 else None,
        "top_pool_liquidity_share": (
            top_liquidity / total_liquidity if total_liquidity > 0 else None
        ),
        "youngest_pool_age_hours": min(
            (item["age_hours"] for item in normalized if item["age_hours"] is not None),
            default=None,
        ),
        "pools": normalized,
        "holder_distribution": {"status": "unknown", "reason": "not_provided_by_dexscreener_pair_endpoint"},
        "contract_and_deployer_risk": {"status": "unknown", "reason": "requires_independent_chain_security_source"},
        "organic_activity_assessment": {"status": "unknown", "reason": "pool_trades_alone_do_not_prove_organic_users"},
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "interpretation": "pool_liquidity_and_activity_context_only",
    }


def collect_dex_token_context(chain_id: str, token_address: str) -> dict:
    pairs = fetch_token_pairs(chain_id, token_address)
    return summarize_token_pools(chain_id, token_address, pairs)
