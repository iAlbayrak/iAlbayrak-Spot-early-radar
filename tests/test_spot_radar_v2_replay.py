import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_v2_replay", ROOT / "scripts" / "spot_radar_v2_replay.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def sample_candles(n=310):
    close = 100 + np.arange(n) * 0.02 + np.sin(np.arange(n) / 8)
    volume = np.full(n, 1000.0)
    if n > 280:
        volume[280] = 6000.0
    return pd.DataFrame({
        "timestamp": np.arange(n, dtype=np.int64) * 3_600_000,
        "open": close - 0.05, "high": close + 0.7, "low": close - 0.7,
        "close": close, "volume": volume,
    })


def test_replay_uses_next_bar_open_and_never_reports_probability():
    result = MODULE.run_symbol_replay(
        sample_candles(), "TEST/USDT", "1h",
        minimum_history=260, lookahead_bars=10, stop_atr_multiple=2.0,
    )
    assert result["status"] == "measured"
    assert result["decisions"] > 0
    assert result["mode"] == "research_only_no_order_execution"
    for event in result["candidate_events"]:
        assert event["entry_timestamp"] > event["decision_timestamp"]
        assert event["entry_price_next_bar_open"] > 0
        assert set(event["dynamic_atr_trailing_comparisons"]) == {"1.5", "2.0", "2.5", "3.0"}
        assert "structural_stop_comparison" in event
        assert event["probability"] is None


def test_replay_does_not_use_future_candles_as_decision_features():
    data = sample_candles()
    original = MODULE.run_symbol_replay(
        data, "TEST/USDT", "1h", minimum_history=260, lookahead_bars=10
    )
    altered = data.copy()
    altered.loc[290:, ["open", "high", "low", "close", "volume"]] *= 5
    changed = MODULE.run_symbol_replay(
        altered, "TEST/USDT", "1h", minimum_history=260, lookahead_bars=10
    )
    original_events = {e["decision_timestamp"]: e for e in original["candidate_events"]}
    changed_events = {e["decision_timestamp"]: e for e in changed["candidate_events"]}
    cutoff = 290 * 3_600_000
    for ts in original_events.keys() & changed_events.keys():
        if ts < cutoff:
            assert original_events[ts]["candidate_engines"] == changed_events[ts]["candidate_engines"]


def test_replay_returns_unmeasured_for_insufficient_history():
    result = MODULE.run_symbol_replay(
        sample_candles(200), "TEST/USDT", "1h", minimum_history=260
    )
    assert result["status"] == "unmeasured"
    assert result["candidate_events"] == []
