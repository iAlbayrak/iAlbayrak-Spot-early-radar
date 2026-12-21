import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "alert_outcome_tracker", ROOT / "scripts" / "alert_outcome_tracker.py"
)
TRACKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TRACKER)


def test_tracker_skips_alerts_before_first_horizon_and_when_all_horizons_are_done(tmp_path, monkeypatch):
    path = tmp_path / "outcomes.json"
    now = datetime.now(timezone.utc)
    path.write_text(json.dumps({"alerts": [
        {
            "symbol": "BTC/USDT", "exchange_source": "mexc", "entry_reference_price": 100,
            "alerted_at_utc": (now - timedelta(hours=4)).isoformat(),
            "outcomes": {},
        },
        {
            "symbol": "ETH/USDT", "entry_reference_price": 100,
            "alerted_at_utc": (now - timedelta(days=40)).isoformat(),
            "outcomes": {key: {"first_level_event": "no_level_hit"} for key in TRACKER.HORIZONS},
        },
    ]}), encoding="utf-8")
    monkeypatch.setattr(TRACKER, "PATH", path)

    def unexpected_exchange(_config):
        raise AssertionError("No OHLCV request should be made when no horizon is due")

    monkeypatch.setattr(TRACKER.ccxt, "mexc", unexpected_exchange)
    assert TRACKER.main() == 0


def test_tracker_fetches_once_per_symbol_and_uses_only_full_post_alert_candles(tmp_path, monkeypatch):
    path = tmp_path / "outcomes.json"
    stamp = datetime.now(timezone.utc) - timedelta(hours=25)
    alerts = [
        {
            "symbol": "BTC/USDT", "exchange_source": "mexc", "entry_reference_price": 100,
            "alerted_at_utc": stamp.isoformat(),
            "take_profit_plan": {"tp1_reference": 108, "tp1_upside_pct": 8},
            "outcomes": {},
        },
        {
            "symbol": "BTC/USDT", "exchange_source": "mexc", "entry_reference_price": 100,
            "alerted_at_utc": stamp.isoformat(),
            "take_profit_plan": {"tp1_reference": 108, "tp1_upside_pct": 8},
            "outcomes": {},
        },
    ]
    path.write_text(json.dumps({"alerts": alerts}), encoding="utf-8")
    monkeypatch.setattr(TRACKER, "PATH", path)

    stamp_ms = int(stamp.timestamp() * 1000)
    first_full = ((stamp_ms + TRACKER.CANDLE_MS - 1) // TRACKER.CANDLE_MS) * TRACKER.CANDLE_MS
    candles = [
        [first_full + i * TRACKER.CANDLE_MS, 100, 110, 95, 105, 1000]
        for i in range(24)
    ]

    class FakeExchange:
        def __init__(self):
            self.calls = []

        def fetch_ohlcv(self, symbol, timeframe, since, limit):
            self.calls.append((symbol, timeframe, since, limit))
            return candles

        def close(self):
            pass

    fake = FakeExchange()
    monkeypatch.setattr(TRACKER.ccxt, "mexc", lambda _config: fake)
    assert TRACKER.main() == 0
    assert len(fake.calls) == 1
    saved = json.loads(path.read_text(encoding="utf-8"))
    for alert in saved["alerts"]:
        assert alert["outcomes"]["1d"]["observed_bars"] == 24
        assert alert["outcomes"]["1d"]["exchange_source"] == "mexc"
        assert alert["outcomes"]["1d"]["mfe_pct"] == 10.0
        assert alert["outcomes"]["1d"]["structural_tp_hits"]["tp1"]["hit_by_high_within_horizon"] is True

def test_first_level_event_respects_hourly_order_and_marks_same_candle_ambiguous():
    assert TRACKER.first_target_or_stop_event(
        [[0, 100, 109, 99, 105, 1], [1, 105, 111, 104, 110, 1]],
        100, 95, 110, 0.4
    ) == {"event": "tp1_first", "bar_index": 1, "net_return_pct": 9.6}
    assert TRACKER.first_target_or_stop_event(
        [[0, 100, 105, 94, 96, 1]], 100, 95, 110, 0.4
    )["event"] == "stop_first"
    ambiguous = TRACKER.first_target_or_stop_event(
        [[0, 100, 112, 94, 105, 1]], 100, 95, 110, 0.4
    )
    assert ambiguous["event"] == "ambiguous_same_candle"
    assert ambiguous["net_return_pct"] is None


def test_first_level_event_reports_no_hit_without_inventing_win():
    result = TRACKER.first_target_or_stop_event(
        [[0, 100, 105, 98, 102, 1]], 100, 95, 110, 0.4
    )
    assert result["event"] == "no_level_hit"
    assert result["net_return_pct"] is None

def test_missing_legacy_stop_is_not_counted_as_a_resolved_tp1_win():
    result = TRACKER.first_target_or_stop_event(
        [[0, 100, 112, 98, 108, 1]], 100, None, 110, 0.4
    )
    assert result["event"] == "tp1_hit_stop_unknown"
    assert result["net_return_pct"] is None
    no_target = TRACKER.first_target_or_stop_event(
        [[0, 100, 105, 98, 102, 1]], 100, None, 110, 0.4
    )
    assert no_target["event"] == "stop_level_missing_no_target_hit"

def test_first_level_event_sorts_hourly_candles_by_timestamp():
    result = TRACKER.first_target_or_stop_event(
        [[2, 100, 112, 100, 111, 1], [1, 100, 96, 94, 95, 1]],
        100, 95, 110, 0.4
    )
    assert result["event"] == "stop_first"
    assert result["bar_index"] == 0

def test_tracker_backfills_event_order_for_already_measured_horizons(tmp_path, monkeypatch):
    path = tmp_path / "outcomes.json"
    stamp = datetime.now(timezone.utc) - timedelta(hours=25)
    first_full = ((int(stamp.timestamp() * 1000) + TRACKER.CANDLE_MS - 1)
                  // TRACKER.CANDLE_MS) * TRACKER.CANDLE_MS
    candles = [
        [first_full + i * TRACKER.CANDLE_MS, 100, 110 if i == 0 else 105,
         99 if i == 0 else 98, 105, 1000]
        for i in range(24)
    ]
    path.write_text(json.dumps({"alerts": [{
        "symbol": "BTC/USDT", "exchange_source": "mexc", "entry_reference_price": 100,
        "structural_invalidation_reference": 95,
        "alerted_at_utc": stamp.isoformat(),
        "take_profit_plan": {"tp1_reference": 108},
        "outcomes": {"1d": {"end_close_return_pct": 5.0}},
    }]}), encoding="utf-8")
    monkeypatch.setattr(TRACKER, "PATH", path)

    class FakeExchange:
        def fetch_ohlcv(self, symbol, timeframe, since, limit):
            return candles
        def close(self):
            pass

    monkeypatch.setattr(TRACKER.ccxt, "mexc", lambda _config: FakeExchange())
    assert TRACKER.main() == 0
    saved = json.loads(path.read_text(encoding="utf-8"))
    outcome = saved["alerts"][0]["outcomes"]["1d"]
    assert outcome["first_level_event"] == "tp1_first"
    assert outcome["first_level_net_return_pct"] == 7.6
