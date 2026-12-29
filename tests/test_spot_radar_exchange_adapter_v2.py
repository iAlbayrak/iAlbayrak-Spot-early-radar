import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_exchange_adapter_v2",
    ROOT / "scripts" / "spot_radar_exchange_adapter_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_closed_ohlcv_excludes_current_open_candle():
    rows = [
        [0, 10, 11, 9, 10, 100],
        [60_000, 10, 11, 9, 10, 100],
        [120_000, 10, 11, 9, 10, 100],
    ]
    frame = MODULE._closed_ohlcv(rows, timeframe_ms=60_000, now_ms=180_000)
    assert frame["timestamp"].tolist() == [0, 60_000, 120_000]


def test_binance_trade_side_uses_buyer_maker_flag_not_unverified_generic_side():
    buy = {"side": "sell", "info": {"m": False}, "timestamp": 1, "price": 10, "amount": 2}
    sell = {"side": "buy", "info": {"m": True}, "timestamp": 2, "price": 10, "amount": 3}
    unknown = {"side": "buy", "info": {}, "timestamp": 3, "price": 10, "amount": 1}
    assert MODULE._aggressor_side(buy, "binance") == "buy"
    assert MODULE._aggressor_side(sell, "binance") == "sell"
    assert MODULE._aggressor_side(unknown, "binance") is None


def test_trade_normalizer_omits_unverified_trade_sides():
    trades = MODULE.normalize_trades([
        {"timestamp": 1, "price": 10, "amount": 1, "side": "buy", "info": {}},
        {"timestamp": 2, "price": 11, "amount": 1, "info": {"m": False}},
    ], "binance")
    assert trades is not None
    assert len(trades) == 1
    assert trades.iloc[0]["side"] == "buy"


def test_orderbook_metrics_calculates_spread_and_depth_bands():
    metrics = MODULE.orderbook_metrics({
        "bids": [[99, 10], [98, 20], [97, 30]],
        "asks": [[101, 5], [102, 10], [103, 15]],
    }, mid_price=100)
    assert metrics["spread_bps"] == pytest.approx(200)
    assert metrics["bid_depth_1pct_quote"] == pytest.approx(990)
    assert metrics["ask_depth_1pct_quote"] == pytest.approx(505)
    assert metrics["bid_depth_2pct_quote"] == pytest.approx(990 + 1960)
    assert metrics["ask_depth_2pct_quote"] == pytest.approx(505 + 1020)


def test_orderbook_empty_or_crossed_book_fails_closed():
    assert MODULE.orderbook_metrics({"bids": [], "asks": []})["status"] == "unknown"
    assert MODULE.orderbook_metrics({
        "bids": [[101, 1]], "asks": [[100, 1]]
    })["status"] == "invalid"


def test_trade_flow_is_clipped_at_last_closed_candle_decision_time():
    import pandas as pd
    closed = pd.DataFrame({"timestamp": [300_000]})
    trades = pd.DataFrame({
        "timestamp": [299_999, 300_000, 359_999, 360_000, 360_001],
        "price": [10, 10, 10, 10, 10], "amount": [1, 1, 1, 1, 1], "side": ["buy"] * 5,
    })
    clipped = MODULE.clip_trades_to_closed_bar(trades, closed, 60_000)
    assert clipped["timestamp"].tolist() == [300_000, 359_999]


def test_market_context_compares_asset_with_btc_and_reports_btc_regime():
    import pandas as pd
    closes = [100 + i for i in range(220)]
    asset = pd.DataFrame({"timestamp": range(220), "close": closes})
    btc = pd.DataFrame({"timestamp": range(220), "close": [100 + i * 0.5 for i in range(220)]})
    eth = pd.DataFrame({"timestamp": range(220), "close": [100 + i * 0.7 for i in range(220)]})
    context = MODULE.build_market_context(asset, "1h", {
        "1h": {"BTC/USDT": btc, "ETH/USDT": eth}
    })
    assert context["relative_strength_vs_btc_pct"] > 0
    assert context["btc_regime"]["status"] == "available"
    assert context["btc_regime"]["close_above_ema50"] is True
    assert context["sector_breadth"]["status"] == "unknown"
