"""Combined DEX pool and public contract-risk context collector.

DEX discovery remains a separate universe from centralized-exchange spot.
Provider failures are isolated: pool data can be available while security flags
remain unknown, and vice versa.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spot_radar_dex_adapter_v2 import fetch_token_pairs, summarize_token_pools
from spot_radar_contract_risk_adapter_v2 import fetch_contract_security


def collect_dex_research_context(chain_id: str, token_address: str) -> dict:
    result = {
        "universe": "dex_separate_from_cex_spot",
        "chain_id": chain_id,
        "token_address": token_address,
        "pool_context": {"status": "unknown", "reason": "not_collected"},
        "contract_security": {"status": "unknown", "reason": "not_collected"},
    }
    try:
        pairs = fetch_token_pairs(chain_id, token_address)
        result["pool_context"] = summarize_token_pools(chain_id, token_address, pairs)
    except Exception as exc:
        result["pool_context"] = {
            "status": "unknown", "reason": "pool_provider_error",
            "error_type": type(exc).__name__,
        }
    try:
        result["contract_security"] = fetch_contract_security(chain_id, token_address)
    except Exception as exc:
        result["contract_security"] = {
            "status": "unknown", "reason": "security_provider_error",
            "error_type": type(exc).__name__,
        }
    return result
