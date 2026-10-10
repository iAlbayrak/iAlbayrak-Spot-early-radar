import importlib.util
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("early_radar_scan", ROOT / "scripts" / "early_radar_scan.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def sample_frame(n=260, slope=0.25):
    close = 100 + np.arange(n) * slope + np.sin(np.arange(n) / 5) * 0.5
    return pd.DataFrame({
        "ts": np.arange(n) * 3_600_000,
        "open": close - 0.1,
        "high": close + 0.6,
        "low": close - 0.6,
        "close": close,
        "volume": 1000 + (np.arange(n) % 7) * 25,
    })


def test_features_create_expected_columns():
    d = MODULE.features(sample_frame())
    for name in ["atr", "ema20", "ema50", "ema200", "rsi", "vr", "volavg", "priorhigh", "range_pct"]:
        assert name in d.columns
    assert np.isfinite(d.iloc[-1]["ema50"])


def test_regime_has_valid_state():
    result = MODULE.regime(sample_frame())
    assert result["state"] in {"bullish", "bearish", "mixed"}
    assert "last_closed_utc" in result


def test_short_history_is_explicitly_unknown():
    result = MODULE.regime(sample_frame(30))
    assert result["state"] == "unknown"


def test_bearish_regime_reduces_setup_score():
    neutral = MODULE.calculate_score(25, 7, 6, 0)
    bearish = MODULE.calculate_score(25, 7, 6, -8)
    bullish = MODULE.calculate_score(25, 7, 6, 10)
    assert bearish < neutral < bullish


def test_volume_ratio_uses_previous_candles_not_current_volume():
    d = sample_frame(40)
    d.loc[39, "volume"] = 100_000
    result = MODULE.features(d)
    assert result.iloc[-1]["volavg"] == np.mean(d.volume.iloc[19:39])
    assert result.iloc[-1]["vr"] > 50


def test_short_daily_history_is_not_a_hard_scan_requirement():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert 'len(fs["1h"])<minimums["1h"] or len(fs["4h"])<minimums["4h"]:' in source
    assert 'or len(fs["1d"])<minimums["1d"]' not in source


def test_setup_potential_is_separate_from_market_regime_and_high_risk_quality_is_blocked():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"potential_score_excluding_market_regime":potential_score' in source
    assert 'severe_quality=qclass in {"high_execution_risk","needs_data_review"}' in source
    assert '"risk_score_heuristic_0_100":risk_score' in source
