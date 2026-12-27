"""GoPlus public token-security lookup for DEX research.

Security flags are evidence for manual risk review, never a guarantee that a
contract is safe. Unknown fields remain unknown; no audit certificate is inferred.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _valid_chain_id(chain_id: str) -> bool:
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]{2,40}", str(chain_id or "")))


def _valid_address(address: str) -> bool:
    value = str(address or "")
    return bool(re.fullmatch(r"0x[a-fA-F0-9]{40}", value) or
                re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", value))


GOPLUS_CHAIN_IDS = {
    "ethereum": "1",
    "bsc": "56",
    "polygon": "137",
    "arbitrum": "42161",
    "optimism": "10",
    "base": "8453",
    "avalanche": "43114",
}
BASE_URL = "https://api.gopluslabs.io/api/v1/token_security"


def fetch_contract_security(chain_id: str, token_address: str, timeout: int = 15) -> dict:
    if not _valid_chain_id(chain_id) or not _valid_address(token_address):
        raise ValueError("valid chain_id and token contract address are required")
    numeric_chain = GOPLUS_CHAIN_IDS.get(chain_id.lower())
    if numeric_chain is None:
        return {
            "status": "unknown",
            "reason": "chain_not_supported_by_configured_goplus_mapping",
            "chain_id": chain_id,
            "token_address": token_address,
        }
    url = f"{BASE_URL}/{numeric_chain}?{urlencode({'contract_addresses': token_address})}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "SpotRadarResearch/2.0"})
    with urlopen(request, timeout=timeout) as response:
        if int(getattr(response, "status", 200)) != 200:
            raise RuntimeError(f"GoPlus HTTP status {response.status}")
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or str(payload.get("code")) != "1":
        return {
            "status": "unknown",
            "reason": "security_provider_response_not_successful",
            "provider_message": payload.get("message") if isinstance(payload, dict) else None,
        }
    result = payload.get("result") or {}
    record = None
    for key, value in result.items():
        if str(key).lower() == token_address.lower():
            record = value
            break
    if not isinstance(record, dict):
        return {"status": "unknown", "reason": "contract_not_returned_by_provider"}

    boolean_fields = (
        "is_honeypot", "is_open_source", "is_proxy", "is_mintable",
        "owner_change_balance", "is_blacklisted", "is_whitelisted",
        "can_take_back_ownership", "hidden_owner", "selfdestruct",
        "external_call", "is_anti_whale",
    )
    flags = {}
    for field in boolean_fields:
        raw = record.get(field)
        if raw is None or str(raw) == "":
            flags[field] = None
        elif str(raw).lower() in {"1", "true"}:
            flags[field] = True
        elif str(raw).lower() in {"0", "false"}:
            flags[field] = False
        else:
            flags[field] = None

    return {
        "status": "flags_available",
        "chain_id": chain_id,
        "numeric_chain_id": numeric_chain,
        "token_address": token_address,
        "flags": flags,
        "buy_tax": record.get("buy_tax"),
        "sell_tax": record.get("sell_tax"),
        "holder_count": record.get("holder_count"),
        "provider": "GoPlus",
        "interpretation": "risk_flags_only_not_a_safety_guarantee",
    }
