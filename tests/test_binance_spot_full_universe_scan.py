import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "binance_spot_full_universe_scan",
    ROOT / "scripts" / "binance_spot_full_universe_scan.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeExchange:
    def load_markets(self):
        return {
            "BTC/USDT": {"id": "BTCUSDT", "base": "BTC", "quote": "USDT",
                         "spot": True, "active": True,
                         "info": {"status": "TRADING", "isSpotTradingAllowed": True}},
            "XRP/BTC": {"id": "XRPBTC", "base": "XRP", "quote": "BTC",
                        "spot": True, "active": True, "info": {"status": "TRADING"}},
            "DOGE/USDC": {"id": "DOGEUSDC", "base": "DOGE", "quote": "USDC",
                          "spot": True, "active": True, "info": {"status": "TRADING"}},
            "OLD/USDT": {"id": "OLDUSDT", "base": "OLD", "quote": "USDT",
                         "spot": True, "active": False, "info": {"status": "BREAK"}},
            "BTC/USDT:USDT": {"id": "BTCUSDT", "base": "BTC", "quote": "USDT",
                              "settle": "USDT", "spot": False, "active": True},
        }


def test_universe_includes_all_quote_assets_without_volume_or_top_filter():
    universe = MODULE.discover_all_spot_pairs(FakeExchange(), {
        "BTC/USDT": {"quoteVolume": 1000000, "last": 100},
        "XRP/BTC": {"baseVolume": 50, "last": 0.00001},
        "DOGE/USDC": {"quoteVolume": 0.01, "last": 0.1},
    }, as_of_ms=123)
    assert universe["market_count"] == 3
    assert universe["distinct_base_asset_count"] == 3
    assert universe["quote_assets"] == ["BTC", "USDC", "USDT"]
    assert {row["symbol"] for row in universe["symbols"]} == {
        "BTC/USDT", "XRP/BTC", "DOGE/USDC"
    }
    doge = next(row for row in universe["symbols"] if row["symbol"] == "DOGE/USDC")
    assert doge["quote_volume_24h_native"] == 0.01


def test_active_market_without_ticker_is_not_removed():
    universe = MODULE.discover_all_spot_pairs(FakeExchange(), {}, as_of_ms=456)
    assert universe["market_count"] == 3
    btc = next(row for row in universe["symbols"] if row["symbol"] == "BTC/USDT")
    assert btc["quote_volume_24h_native"] is None


def test_non_spot_and_non_trading_markets_are_excluded():
    assert MODULE.active_spot_market({
        "spot": True, "active": True, "base": "A", "quote": "USDT",
        "info": {"status": "BREAK"},
    }) is False
    assert MODULE.active_spot_market({
        "spot": False, "active": True, "base": "A", "quote": "USDT",
    }) is False
    assert MODULE.active_spot_market({
        "spot": True, "active": True, "base": "A", "quote": "USDT",
        "info": {"isSpotTradingAllowed": False},
    }) is False


def test_universe_is_independent_of_deep_enrichment_cap():
    import inspect
    source = inspect.getsource(MODULE.scan_all_spot)
    assert "markets = universe[\"symbols\"]" in source
    assert "selected = sorted(candidates" in source
    assert "markets = markets[:" not in source



def test_trade_flow_is_attempted_for_every_symbol_on_shortest_timeframe():
    import inspect
    source = inspect.getsource(MODULE.scan_all_spot)
    assert "include_trade_flow=(timeframe == timeframes[0])" in source
    assert "trades_limit, include_trade_flow=" in source
