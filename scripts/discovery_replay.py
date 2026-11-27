"""Point-in-time discovery replay primitives; no exchange or Telegram side effects."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import math
import pandas as pd

TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def build_scan_universe_audit(rows, selected, slot: int, priority_limit: int = 0):
    """Return one auditable row per eligible ticker without changing selection."""
    selected_ids = {id(row) for row in selected}
    ordered = list(rows)
    priority = [r for r in ordered if str(r.get("priority_scan", "")).lower() in {"1", "true", "yes"}]
    priority.sort(key=lambda r: (
        float(r.get("priority_score") or r.get("change_24h_pct") or 0),
        float(r.get("quote_volume_24h_usdt") or 0),
    ), reverse=True)
    priority_ids = {id(r) for r in priority[:max(0, int(priority_limit))]}
    selected_priority_ids = priority_ids & selected_ids
    audit = []
    for rank, row in enumerate(ordered, 1):
        chosen = id(row) in selected_ids
        is_priority = id(row) in selected_priority_ids
        audit.append({
            "symbol": row.get("symbol"),
            "exchange_source": row.get("exchange_source"),
            "universe_rank_by_quote_volume": rank,
            "quote_volume_24h_usdt": row.get("quote_volume_24h_usdt"),
            "change_24h_pct": row.get("change_24h_pct"),
            "rebound_from_24h_low_pct": row.get("rebound_from_24h_low_pct"),
            "priority_scan": row.get("priority_scan"),
            "priority_score": row.get("priority_score"),
            "scan_rotation_slot": int(slot),
            "selected_for_ohlcv": chosen,
            "selection_bucket": (
                "priority" if is_priority else
                "core_or_rotation" if chosen else
                "outside_250_budget"
            ),
        })
    return audit


def _closed_at(frame: pd.DataFrame, timeframe: str, timestamp_ms: int) -> pd.DataFrame:
    """Only expose candles whose close time is at or before the decision time."""
    if timeframe not in TF_MS or frame is None or frame.empty:
        return pd.DataFrame(columns=getattr(frame, "columns", []))
    return frame.loc[frame["ts"].astype("int64") + TF_MS[timeframe] <= int(timestamp_ms)].copy().reset_index(drop=True)


def forward_outcome(hourly: pd.DataFrame, decision_ms: int, entry_price: float,
                    horizon_hours: int) -> dict:
    """Measure close return, MFE and MAE strictly after the decision timestamp."""
    end_ms = int(decision_ms) + int(horizon_hours) * TF_MS["1h"]
    future = hourly.loc[
        (hourly["ts"].astype("int64") >= int(decision_ms))
        & (hourly["ts"].astype("int64") + TF_MS["1h"] <= end_ms)
    ]
    if future.empty or not math.isfinite(float(entry_price)) or float(entry_price) <= 0:
        return {"observations": 0, "close_return_pct": None, "mfe_pct": None, "mae_pct": None}
    entry = float(entry_price)
    last_close = float(future.iloc[-1]["close"])
    return {
        "observations": int(len(future)),
        "close_return_pct": round((last_close / entry - 1) * 100, 4),
        "mfe_pct": round((float(future["high"].max()) / entry - 1) * 100, 4),
        "mae_pct": round((float(future["low"].min()) / entry - 1) * 100, 4),
    }


def replay_symbol_frames(symbol: str, frames: Mapping[str, pd.DataFrame],
                         analyze_fn: Callable, ticker_fn: Callable,
                         regimes_fn: Callable | None = None,
                         quality_class: str = "unknown",
                         step_hours: int = 3,
                         horizons=(24, 72, 168)) -> list[dict]:
    """Replay scanner decisions on historical closed candles with no lookahead.

    analyze_fn has the same signature as early_radar_scan.analyse. ticker_fn
    receives (symbol, last_closed_price, decision_timestamp_ms). This makes
    spread/market metadata an explicit input instead of silently assuming it.
    """
    if step_hours < 1:
        raise ValueError("step_hours must be >= 1")
    hourly = frames.get("1h")
    if hourly is None or hourly.empty:
        return []
    hourly = hourly.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    decision_rows = []
    first_ts = int(hourly.iloc[0]["ts"])
    last_ts = int(hourly.iloc[-1]["ts"]) + TF_MS["1h"]
    step_ms = step_hours * TF_MS["1h"]
    decision_ms = first_ts + TF_MS["1h"]
    while decision_ms <= last_ts:
        sliced = {tf: _closed_at(frames.get(tf), tf, decision_ms) for tf in ("1h", "4h", "1d")}
        if len(sliced["1h"]) and len(sliced["4h"]):
            price = float(sliced["1h"].iloc[-1]["close"])
            ticker = ticker_fn(symbol, price, decision_ms)
            regimes = regimes_fn(decision_ms) if regimes_fn else {}
            result = analyze_fn(symbol, sliced, ticker, quality_class, regimes)
            row = {
                "symbol": symbol,
                "decision_time_ms": decision_ms,
                "decision_price": price,
                "status": result.get("status"),
                "alert_phase": result.get("alert_phase"),
                "early_watch_candidate": bool(result.get("early_watch_candidate")),
                "early_discovery_watch": bool(result.get("early_discovery_watch")),
                # Preserve the underlying point-in-time evidence so missed-mover
                # reviews can distinguish a missing clue from a restrictive gate.
                "early_watch_score": result.get("early_watch_score"),
                "early_watch_reasons": result.get("early_watch_reasons"),
                "preparation_evidence_count": result.get("preparation_evidence_count"),
                "preparation_stage_ready": bool(result.get("preparation_stage_ready")),
                "rising_lows": bool(result.get("rising_lows")),
                "rising_highs": bool(result.get("rising_highs")),
                "range_compression_watch": bool(result.get("range_compression_watch")),
                "obv_accumulation_watch": bool(result.get("obv_accumulation_watch")),
                "obv_flow_ratio_20h": result.get("obv_flow_ratio_20h"),
                "relative_strength_vs_btc_pct_points": result.get("relative_strength_vs_btc_pct_points"),
                "breakout_distance_to_resistance_pct": result.get("breakout_distance_to_resistance_pct"),
                "risk_score_heuristic_0_100": result.get("risk_score_heuristic_0_100"),
                "entry_ready_prebreakout": bool(result.get("entry_ready_prebreakout")),
                "early_entry_ready": bool(result.get("early_entry_ready")),
                "risk_flags": result.get("risk_flags"),
                "breakout_state": result.get("breakout_state"),
            }
            for horizon in horizons:
                outcome = forward_outcome(hourly, decision_ms, price, int(horizon))
                for key, value in outcome.items():
                    row[f"{horizon}h_{key}"] = value
            decision_rows.append(row)
        decision_ms += step_ms
    return decision_rows
