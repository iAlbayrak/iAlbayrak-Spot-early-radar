import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_historical_collector_v2",
    ROOT / "scripts" / "spot_radar_historical_collector_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeExchange:
    id = "fake"

    def parse_timeframe(self, timeframe):
        return {"1m": 60, "1h": 3600}[timeframe]

    def load_markets(self):
        return {
            "AAA/USDT": {"spot": True, "active": True, "quote": "USDT", "base": "AAA", "id": "AAAUSDT"},
            "BBB/USDT": {"spot": True, "active": False, "quote": "USDT", "base": "BBB", "id": "BBBUSDT"},
            "CCC/BTC": {"spot": True, "active": True, "quote": "BTC", "base": "CCC", "id": "CCCBTC"},
            "DDD/USDT:USDT": {"spot": False, "active": True, "quote": "USDT", "settle": "USDT"},
            "EEE/USDT": {"spot": True, "quote": "USDT", "base": "EEE", "id": "EEEUSDT"},
        }

    def fetch_tickers(self):
        return {
            "AAA/USDT": {"quoteVolume": 2_000_000, "last": 1.2},
            "BBB/USDT": {"quoteVolume": 9_000_000, "last": 2},
            "CCC/BTC": {"quoteVolume": 9_000_000},
            "EEE/USDT": {"quoteVolume": 9_000_000, "last": 3},
        }

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def fetch_ohlcv(self, symbol, timeframe, since, limit):
        self.calls.append(since)
        return self.pages.get(since, [])


def test_universe_snapshot_is_timestamped_and_only_includes_active_usdt_spot():
    result = MODULE.discover_active_universe(FakeExchange({}), as_of_ms=123456, min_quote_volume=1_000_000)
    assert result["snapshot_as_of_ms"] == 123456
    assert result["symbol_count"] == 1
    assert result["symbols"][0]["symbol"] == "AAA/USDT"
    assert result["universe_semantics"].startswith("markets observed active")


def test_history_paginates_without_duplicate_candles_and_reports_gaps():
    exchange = FakeExchange({
        0: [[0, 1, 2, 0.5, 1.5, 10], [60_000, 1.5, 2, 1, 1.8, 11]],
        120_000: [[180_000, 1.8, 2, 1, 1.9, 12], [180_000, 1.8, 2, 1, 1.9, 12]],
    })
    frame, audit = MODULE.fetch_ohlcv_history(
        exchange, "AAA/USDT", "1m", 0, 240_000, limit=2, now_ms=300_000
    )
    assert frame["timestamp"].tolist() == [0, 60_000, 180_000]
    assert audit["pages_fetched"] == 2
    assert audit["gap_count"] == 1
    assert audit["missing_candle_count"] == 1
    assert audit["duplicate_timestamps_collapsed"] == 1
    assert audit["historical_delisted_coverage"] is False


def test_history_excludes_open_candle_and_future_range():
    exchange = FakeExchange({
        0: [[0, 1, 2, 0.5, 1.5, 10], [60_000, 1, 2, 0.5, 1.5, 10], [120_000, 1, 2, 0.5, 1.5, 10]],
    })
    frame, audit = MODULE.fetch_ohlcv_history(
        exchange, "AAA/USDT", "1m", 0, 300_000, now_ms=150_000
    )
    assert frame["timestamp"].tolist() == [0, 60_000]
    assert audit["effective_end_ms"] == 150_000


def test_history_stops_when_pagination_does_not_advance():
    exchange = FakeExchange({
        0: [[0, 1, 2, 0.5, 1.5, 10]],
        60_000: [[0, 1, 2, 0.5, 1.5, 10]],
    })
    frame, audit = MODULE.fetch_ohlcv_history(
        exchange, "AAA/USDT", "1m", 0, 300_000, now_ms=300_000, max_pages=3
    )
    assert len(frame) == 1
    assert audit["termination"] == "pagination_stalled"


def test_invalid_ranges_and_page_limits_rejected():
    exchange = FakeExchange({})
    with pytest.raises(ValueError):
        MODULE.fetch_ohlcv_history(exchange, "AAA/USDT", "1m", 10, 10)
    with pytest.raises(ValueError):
        MODULE.fetch_ohlcv_history(exchange, "AAA/USDT", "1m", 0, 1000, limit=1001)


def test_utc_parser_accepts_z_and_naive_values_as_utc():
    assert MODULE.parse_utc_ms("1970-01-01T00:00:00Z") == 0
    assert MODULE.parse_utc_ms("1970-01-01T00:00:00") == 0
