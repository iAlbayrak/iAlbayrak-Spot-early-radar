import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_legacy_bridge_v2",
    ROOT / "scripts" / "spot_radar_legacy_bridge_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def candles(n=280):
    x = np.arange(n)
    close = 100 + x * 0.02 + np.sin(x / 8) * 0.2
    return pd.DataFrame({
        "ts": x * 3_600_000,
        "open": close - 0.05,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "volume": 1000 + (x % 9) * 30,
    })


def test_legacy_bridge_maps_ts_and_returns_research_snapshot():
    result = MODULE.build_v2_snapshot_from_legacy_frame(
        candles(), "1h", as_of_ms=279 * 3_600_000
    )
    assert result["mode"] == "research_only_no_order_execution"
    assert result["integration_bridge"]["status"] == "research_bridge_only"
    assert result["integration_bridge"]["live_scanner_modified"] is False


def test_legacy_bridge_rejects_future_candles():
    with pytest.raises(ValueError, match="after requested as-of"):
        MODULE.build_v2_snapshot_from_legacy_frame(
            candles(), "1h", as_of_ms=278 * 3_600_000
        )


def test_legacy_bridge_rejects_short_history():
    with pytest.raises(ValueError, match="insufficient"):
        MODULE.build_v2_snapshot_from_legacy_frame(candles(100), "1h")
