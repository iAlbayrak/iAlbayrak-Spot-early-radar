import importlib.util
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("early_radar_backtest", ROOT / "scripts" / "early_radar_backtest.py")
BT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BT)


def frame(n=260):
    close = 100 + np.arange(n) * 0.15 + np.sin(np.arange(n) / 4) * 0.2
    return pd.DataFrame({
        "ts": np.arange(n) * 3_600_000,
        "open": close - 0.05,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "volume": 1000 + (np.arange(n) % 5) * 20,
    })


def test_backtest_features_exclude_current_bar_from_prior_high():
    d = BT.add_features(frame())
    assert "prior_high" in d
    assert np.isnan(d.loc[19, "prior_high"])
    assert d.loc[20, "prior_high"] == pytest.approx(d.loc[0:19, "high"].max())


def test_next_open_entry_and_costs_are_applied():
    d = frame()
    d = BT.add_features(d)
    # Create a deterministic signal row and a rising next candle.
    i = 80
    d.loc[i, "atr"] = 1.0
    d.loc[i + 1, ["open", "high", "low", "close"]] = [100.0, 101.0, 99.5, 100.5]
    d.loc[i + 2, ["open", "high", "low", "close"]] = [100.5, 103.0, 100.0, 102.0]
    result = BT.evaluate_signal(d, i, {"6h": 6}, 0.1, 0.1)
    assert result[0]["entry_price_next_open"] == pytest.approx(100.0)
    assert result[0]["estimated_net_close_return_pct"] < result[0]["raw_close_return_pct"]


def test_summary_handles_empty_sample():
    assert BT.summarize([]) == {"n": 0, "complete_horizon_n": 0}


import pytest


def test_backtest_volume_baseline_excludes_current_spike():
    d = frame(50)
    d.loc[49, "volume"] = 100_000
    result = BT.add_features(d)
    assert result.loc[49, "vol_avg"] == pytest.approx(d.volume.iloc[29:49].mean())
    assert result.loc[49, "rel_volume"] > 50
