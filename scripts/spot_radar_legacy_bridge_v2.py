"""Read-only compatibility bridge from legacy scanner candle frames to v2.

This prepares an auditable integration seam without changing the legacy scanner,
its notifier, scheduled workflows, or any live behavior.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from spot_radar_v2_pipeline import build_research_snapshot  # noqa: E402


def build_v2_snapshot_from_legacy_frame(frame: pd.DataFrame, timeframe: str,
                                        as_of_ms: int | None = None,
                                        context: dict | None = None) -> dict:
    if frame is None or frame.empty:
        raise ValueError("legacy candle frame is empty")
    data = frame.copy()
    rename = {"ts": "timestamp"}
    data = data.rename(columns={k: v for k, v in rename.items() if k in data.columns and v not in data.columns})
    required = ["timestamp", "open", "high", "low", "close", "volume"]
    missing = sorted(set(required) - set(data.columns))
    if missing:
        raise ValueError(f"legacy frame missing columns: {missing}")
    data = data[required].copy()
    for col in required:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna(subset=required).sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    if as_of_ms is not None and (data["timestamp"] > int(as_of_ms)).any():
        raise ValueError("legacy frame contains candles after requested as-of time")
    if len(data) < 220:
        raise ValueError("insufficient closed-candle history for v2 feature pipeline")
    snapshot = build_research_snapshot(data, context=context or {})
    snapshot["integration_bridge"] = {
        "status": "research_bridge_only",
        "source": "legacy_scanner_closed_ohlcv",
        "timeframe": timeframe,
        "rows_supplied": int(len(data)),
        "as_of_ms": int(data.iloc[-1]["timestamp"]),
        "live_scanner_modified": False,
        "telegram_modified": False,
    }
    return snapshot
