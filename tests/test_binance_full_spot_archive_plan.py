import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from spot_radar_current_universe_archive_plan_v2 import (
    select_current_all_spot_universe,
)


def test_all_spot_archive_universe_includes_all_quotes_and_no_volume_cutoff():
    exchange_info = {"symbols": [
        {"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
         "status": "TRADING", "isSpotTradingAllowed": True, "onboardDate": 1},
        {"symbol": "XRPBTC", "baseAsset": "XRP", "quoteAsset": "BTC",
         "status": "TRADING", "permissions": ["SPOT"]},
        {"symbol": "DOGEUSDC", "baseAsset": "DOGE", "quoteAsset": "USDC",
         "status": "TRADING", "permissionSets": [["SPOT"]]},
        {"symbol": "OLDUSDT", "baseAsset": "OLD", "quoteAsset": "USDT",
         "status": "BREAK", "isSpotTradingAllowed": True},
        {"symbol": "FUTURE", "baseAsset": "FUT", "quoteAsset": "USDT",
         "status": "TRADING", "isSpotTradingAllowed": False},
    ]}
    tickers = [
        {"symbol": "BTCUSDT", "quoteVolume": "1000000"},
        {"symbol": "XRPBTC", "quoteVolume": "0.0001"},
    ]
    result = select_current_all_spot_universe(exchange_info, tickers, 123)
    assert result["selected_symbol_count"] == 3
    assert result["distinct_base_asset_count"] == 3
    assert result["quote_assets"] == ["BTC", "USDC", "USDT"]
    doge = next(row for row in result["symbols"] if row["symbol"] == "DOGEUSDC")
    assert doge["quote_volume_24h_native"] is None
    assert doge["ticker_available"] is False


def test_all_spot_universe_is_not_top_or_quote_volume_ranked():
    import inspect
    from spot_radar_current_universe_archive_plan_v2 import build_current_all_spot_archive_plan
    source = inspect.getsource(build_current_all_spot_archive_plan)
    assert "top_n" not in source
    assert "min_quote_volume" not in source
