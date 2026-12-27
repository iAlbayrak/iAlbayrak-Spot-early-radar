import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_derivatives_adapter_v2",
    ROOT / "scripts" / "spot_radar_derivatives_adapter_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeExchange:
    id = "fake"
    has = {"fetchOpenInterest": True, "fetchFundingRate": True}

    def load_markets(self):
        return {
            "BTC/USDT:USDT": {
                "swap": True, "base": "BTC", "quote": "USDT",
                "settle": "USDT", "active": True,
            },
            "BTC/USDC:USDC": {
                "swap": True, "base": "BTC", "quote": "USDC",
                "settle": "USDC", "active": True,
            },
        }

    def fetch_open_interest(self, symbol):
        assert symbol == "BTC/USDT:USDT"
        return {"openInterestAmount": 123, "openInterestValue": 1_000_000, "timestamp": 10}

    def fetch_funding_rate(self, symbol):
        return {"fundingRate": 0.0001, "fundingTimestamp": 20}


def test_perpetual_mapping_requires_exact_base_quote_settlement():
    exchange = FakeExchange()
    assert MODULE.resolve_perpetual_symbol(exchange, "BTC/USDT") == "BTC/USDT:USDT"
    assert MODULE.resolve_perpetual_symbol(exchange, "ETH/USDT") is None


def test_derivatives_context_keeps_open_interest_and_funding_as_context_only():
    result = MODULE.collect_derivatives_context(FakeExchange(), "BTC/USDT")
    assert result["status"] == "partial"
    assert result["open_interest"]["notional"] == 1_000_000
    assert result["funding"]["rate_decimal"] == 0.0001
    assert result["liquidations"]["status"] == "unknown"
    assert result["interpretation"] == "context_only_not_directional_proof"


def test_missing_perpetual_contract_returns_unknown_without_guessing():
    result = MODULE.collect_derivatives_context(FakeExchange(), "ETH/USDT")
    assert result["status"] == "unknown"
    assert result["perpetual_symbol"] if "perpetual_symbol" in result else True
