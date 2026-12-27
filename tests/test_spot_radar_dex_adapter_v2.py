import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_dex_adapter_v2", ROOT / "scripts" / "spot_radar_dex_adapter_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

ADDRESS = "0x" + "a" * 40


def test_dex_pool_summary_aggregates_liquidity_volume_and_activity():
    pairs = [{
        "chainId": "ethereum", "pairAddress": "0xpair",
        "dexId": "uniswap", "url": "https://example.invalid/pair",
        "baseToken": {"address": ADDRESS, "symbol": "ABC"},
        "quoteToken": {"address": "0x" + "b" * 40, "symbol": "WETH"},
        "priceUsd": "1.25", "liquidity": {"usd": 100_000},
        "volume": {"h24": 50_000}, "txns": {"h24": {"buys": 120, "sells": 80}},
        "pairCreatedAt": 1,
    }, {
        "chainId": "ethereum", "pairAddress": "0xpair2",
        "baseToken": {"address": ADDRESS, "symbol": "ABC"},
        "quoteToken": {"address": "0x" + "c" * 40, "symbol": "USDC"},
        "priceUsd": "1.2", "liquidity": {"usd": 50_000},
        "volume": {"h24": 20_000}, "txns": {"h24": {"buys": 30, "sells": 20}},
    }]
    result = MODULE.summarize_token_pools("ethereum", ADDRESS, pairs)
    assert result["status"] == "available"
    assert result["pool_count"] == 2
    assert result["total_pool_liquidity_usd"] == 150_000
    assert result["total_volume_24h_usd"] == 70_000
    assert result["buy_sell_txn_ratio_24h"] == pytest.approx(1.5)
    assert result["holder_distribution"]["status"] == "unknown"
    assert result["contract_and_deployer_risk"]["status"] == "unknown"


def test_dex_summary_filters_other_chains_and_unrelated_tokens():
    result = MODULE.summarize_token_pools("ethereum", ADDRESS, [{
        "chainId": "solana", "baseToken": {"address": ADDRESS},
        "quoteToken": {"address": "x"}, "liquidity": {"usd": 1_000},
    }])
    assert result["status"] == "unknown"
    assert result["pool_count"] == 0


def test_dex_adapter_rejects_missing_or_malformed_contract_identity():
    with pytest.raises(ValueError):
        MODULE.fetch_token_pairs("ethereum", "not-an-address")
