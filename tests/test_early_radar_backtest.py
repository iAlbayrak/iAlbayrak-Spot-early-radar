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


def test_large_upside_targets_are_measured_from_entry_and_report_mae():
    d = frame(280)
    d = BT.add_features(d)
    i = 80
    d.loc[i, "atr"] = 1.0
    d.loc[i + 1, ["open", "high", "low", "close"]] = [100.0, 101.0, 99.0, 100.5]
    # +20% target reached on the second candle; +30% and +50% are not reached.
    d.loc[i + 2, ["open", "high", "low", "close"]] = [100.5, 121.0, 98.0, 120.0]
    result = BT.evaluate_signal(d, i, {"6h": 6}, 0.1, 0.1)[0]
    assert result["target_20pct_hit"] is True
    assert result["target_20pct_bars_to_hit"] == 2
    assert result["target_20pct_mae_before_hit_pct"] == pytest.approx(-2.0)
    assert result["target_30pct_hit"] is False
    assert result["target_30pct_bars_to_hit"] is None
    assert result["target_30pct_mae_before_hit_pct"] is None


def test_summary_reports_large_upside_hit_rates_only_for_complete_horizons():
    rows = [
        {"complete_horizon": True, "raw_close_return_pct": 1.4, "estimated_net_close_return_pct": 1.0, "mfe_pct": 25.0,
         "mae_pct": -3.0, "target_stop_outcome": "neither",
         "target_20pct_hit": True, "target_20pct_bars_to_hit": 5, "target_20pct_mae_before_hit_pct": -2.0,
         "target_30pct_hit": False, "target_30pct_bars_to_hit": None, "target_30pct_mae_before_hit_pct": None,
         "target_50pct_hit": False, "target_50pct_bars_to_hit": None, "target_50pct_mae_before_hit_pct": None},
        {"complete_horizon": False, "raw_close_return_pct": 9.4, "estimated_net_close_return_pct": 9.0, "mfe_pct": 50.0,
         "mae_pct": -1.0, "target_stop_outcome": "target",
         "target_20pct_hit": True, "target_20pct_bars_to_hit": 2, "target_20pct_mae_before_hit_pct": -1.0,
         "target_30pct_hit": True, "target_30pct_bars_to_hit": 3, "target_30pct_mae_before_hit_pct": -1.0,
         "target_50pct_hit": True, "target_50pct_bars_to_hit": 4, "target_50pct_mae_before_hit_pct": -1.0},
    ]
    result = BT.summarize(rows)
    assert result["large_upside_targets"]["+20%"]["hit_count"] == 1
    assert result["large_upside_targets"]["+20%"]["hit_rate_pct"] == 100.0
    assert result["large_upside_targets"]["+20%"]["median_bars_to_hit_when_hit"] == 5.0
    assert result["large_upside_targets"]["+30%"]["hit_count"] == 0


def test_shared_baseline_signal_predicate_is_deterministic():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from early_radar_shared import base_momentum_signal
    assert base_momentum_signal(110, 108, 105, 55, 2.0, 109, 108)
    assert not base_momentum_signal(110, 108, 105, 55, 1.0, 109, 108)


def test_backtest_reports_rolling_out_of_sample_and_obv_fields_in_source():
    source = (ROOT / "scripts" / "early_radar_backtest.py").read_text(encoding="utf-8")
    assert "rolling_out_of_sample_fixed_signal_metrics" in source
    assert "obv_accumulation_research" in source
    d = BT.add_features(frame(80))
    assert "obv_flow_ratio" in d
    assert "obv_accumulation_watch" in d



def test_summary_cost_sensitivity_tolerates_legacy_rows_without_raw_close_return():
    rows = [{
        "complete_horizon": True,
        "estimated_net_close_return_pct": 1.0,
        "mfe_pct": 2.0,
        "mae_pct": -1.0,
        "target_stop_outcome": "neither",
        "target_20pct_hit": False, "target_20pct_bars_to_hit": None,
        "target_20pct_mae_before_hit_pct": None,
        "target_30pct_hit": False, "target_30pct_bars_to_hit": None,
        "target_30pct_mae_before_hit_pct": None,
        "target_50pct_hit": False, "target_50pct_bars_to_hit": None,
        "target_50pct_mae_before_hit_pct": None,
    }]
    result = BT.summarize(rows)
    assert "round_trip_cost_0.40pct" in result["cost_sensitivity"]
    assert result["cost_sensitivity"]["round_trip_cost_0.40pct"]["mean_net_close_return_pct"] == pytest.approx(1.0)


def test_random_baseline_matches_declustered_signal_count_in_source():
    source = (ROOT / "scripts" / "early_radar_backtest.py").read_text(encoding="utf-8")
    assert source.index("kept, last_i = [], -min_gap") < source.index("if len(random_kept) >= len(kept)")
    assert "if len(random_kept) >= len(indices)" not in source
