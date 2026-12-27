import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_v2_batch_replay",
    ROOT / "scripts" / "spot_radar_v2_batch_replay.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def sample_candles(n=300, offset=0):
    x = np.arange(n)
    close = 100 + x * 0.025 + np.sin(x / 7) * 0.4
    volume = np.full(n, 1200.0)
    volume[275:278] = 5000.0
    return pd.DataFrame({
        "timestamp": (x + offset) * 3_600_000,
        "open": close - 0.04,
        "high": close + 0.55,
        "low": close - 0.55,
        "close": close,
        "volume": volume,
    })


def test_clean_audit_reports_duplicates_invalid_rows_and_gaps():
    frame = sample_candles(280)
    frame = pd.concat([frame, frame.iloc[[10]]], ignore_index=True)
    frame.loc[20, "high"] = frame.loc[20, "low"] - 1
    clean, audit = MODULE._clean_and_audit(frame, "1h")
    assert audit["duplicate_timestamps_removed"] == 1
    assert audit["invalid_ohlc_rows_removed"] == 1
    assert len(clean) == 279


def test_batch_replay_measures_baseline_and_flags_correlated_windows(tmp_path):
    sample_candles(300).to_csv(tmp_path / "AAAUSDT.csv", index=False)
    sample_candles(300, offset=10_000).to_csv(tmp_path / "BBBUSDT.csv", index=False)

    result = MODULE.run_batch_replay(
        tmp_path, timeframe="1h", minimum_history=260, lookahead_bars=5,
    )
    assert result["status"] == "measured"
    assert result["symbols_processed"] == 2
    assert result["total_decision_bars"] > 0
    assert result["baseline_measured_decisions"] > 0
    assert set(result["baseline"]) == {"10", "20", "30"}
    assert set(result["comparison"]) == {"10", "20", "30"}
    assert result["overlapping_windows"] is True
    assert "correlated" in result["independence_warning"]
    assert result["mode"] == "research_only_no_order_execution"


def test_batch_skips_bad_file_without_losing_good_symbol(tmp_path):
    sample_candles(300).to_csv(tmp_path / "GOOD.csv", index=False)
    pd.DataFrame({"close": [1, 2]}).to_csv(tmp_path / "BAD.csv", index=False)
    result = MODULE.run_batch_replay(
        tmp_path, timeframe="1h", minimum_history=260, lookahead_bars=5,
    )
    assert result["symbols_processed"] == 1
    assert len(result["symbols_skipped"]) == 1
