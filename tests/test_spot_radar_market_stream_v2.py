import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_market_stream_v2",
    ROOT / "scripts" / "spot_radar_market_stream_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_depth_book_loads_snapshot_and_applies_contiguous_update():
    book = MODULE.BinanceDepthBook()
    book.load_snapshot({
        "lastUpdateId": 100,
        "bids": [["99", "2"], ["98", "3"]],
        "asks": [["101", "4"]],
    })
    assert book.apply_event({"U": 101, "u": 102, "b": [["99", "0"], ["100", "1"]], "a": [["101", "5"]]}) == "applied"
    state = book.best_levels()
    assert state["last_update_id"] == 102
    assert state["best_bid"] == [100.0, 1.0]
    assert state["best_ask"] == [101.0, 5.0]


def test_depth_book_ignores_stale_updates():
    book = MODULE.BinanceDepthBook()
    book.load_snapshot({"lastUpdateId": 100, "bids": [], "asks": []})
    assert book.apply_event({"U": 90, "u": 99, "b": [], "a": []}) == "stale_ignored"


def test_depth_book_rejects_sequence_gaps_and_previous_update_mismatch():
    book = MODULE.BinanceDepthBook()
    book.load_snapshot({"lastUpdateId": 100, "bids": [], "asks": []})
    with pytest.raises(MODULE.SequenceGap):
        book.apply_event({"U": 102, "u": 103, "b": [], "a": []})
    with pytest.raises(MODULE.SequenceGap):
        book.apply_event({"U": 101, "u": 102, "pu": 99, "b": [], "a": []})


def test_depth_event_can_bridge_snapshot_id_when_first_range_contains_next_id():
    book = MODULE.BinanceDepthBook()
    book.load_snapshot({"lastUpdateId": 100, "bids": [], "asks": []})
    assert book.apply_event({"U": 99, "u": 101, "b": [["10", "2"]], "a": []}) == "applied"
    assert book.last_update_id == 101


def test_agg_trade_side_uses_binance_buyer_is_maker_semantics():
    buy = MODULE.normalize_agg_trade({"a": 1, "p": "10", "q": "2", "T": 123, "m": False}, "BTCUSDT", 999)
    sell = MODULE.normalize_agg_trade({"a": 2, "p": "11", "q": "3", "T": 124, "m": True}, "BTCUSDT", 999)
    assert buy["aggressor_side"] == "buy"
    assert sell["aggressor_side"] == "sell"
    assert buy["received_at_ms"] == 999


def test_force_order_normalizer_reports_side_and_notional():
    event = MODULE.normalize_force_order({
        "E": 200,
        "o": {"s": "BTCUSDT", "S": "SELL", "q": "0.5", "ap": "60000", "T": 199, "X": "FILLED"},
    }, 300)
    assert event["position_side"] == "long_liquidated"
    assert event["notional"] == pytest.approx(30000)
    assert event["received_at_ms"] == 300


def test_invalid_force_order_is_unknown_not_zero():
    assert MODULE.normalize_force_order({"E": 1, "o": {"s": "BTCUSDT", "S": "SELL", "q": "0", "ap": "100"}}) is None


def test_snapshot_payload_contains_full_sorted_book_for_deterministic_replay():
    book = MODULE.BinanceDepthBook()
    book.load_snapshot({
        "lastUpdateId": 5,
        "bids": [["9", "1"], ["10", "2"]],
        "asks": [["12", "1"], ["11", "3"]],
    })
    snapshot = book.snapshot_payload()
    assert snapshot["last_update_id"] == 5
    assert snapshot["bids"] == [[10.0, 2.0], [9.0, 1.0]]
    assert snapshot["asks"] == [[11.0, 3.0], [12.0, 1.0]]


def test_book_change_metrics_call_reductions_reductions_not_cancellations():
    before = {"bids": [[100, 5], [99, 2]], "asks": [[101, 3]]}
    after = {"bids": [[100, 3], [98, 4]], "asks": [[101, 5]]}
    result = MODULE.compare_book_levels(before, after)
    assert result["bids"]["added_quantity"] == pytest.approx(4)
    assert result["bids"]["reduced_quantity"] == pytest.approx(4)
    assert result["asks"]["added_quantity"] == pytest.approx(2)
    assert result["interpretation_limit"].startswith("Displayed quantity reductions combine")
    assert "cancellation" not in result["bids"]


def test_agg_trade_side_handles_explicit_string_booleans_and_unknown():
    assert MODULE.normalize_agg_trade({"m": "false"}, "BTCUSDT")["aggressor_side"] == "buy"
    assert MODULE.normalize_agg_trade({"m": "true"}, "BTCUSDT")["aggressor_side"] == "sell"
    assert MODULE.normalize_agg_trade({}, "BTCUSDT")["aggressor_side"] is None
