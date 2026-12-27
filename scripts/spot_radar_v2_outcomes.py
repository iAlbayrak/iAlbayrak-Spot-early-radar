"""Conservative forward-path outcome metrics for Spot Radar v2 research."""
from __future__ import annotations

import pandas as pd


def evaluate_forward_path(
    future_candles: pd.DataFrame,
    entry_price: float,
    stop_price: float,
    target_returns_pct=(10.0, 20.0, 30.0),
    fee_pct_per_side: float = 0.1,
    slippage_pct_per_side: float = 0.1,
) -> dict:
    """Evaluate only candles occurring AFTER the decision/entry timestamp.

    If a candle touches both a stop and a target, stop is assumed first.
    Long-only spot research semantics. Fees and slippage are charged on entry
    and exit. This is a measurement primitive, not an order or execution model.
    """
    required = {"open", "high", "low", "close"}
    missing = required - set(future_candles.columns)
    if missing:
        raise ValueError(f"missing future OHLCV columns: {sorted(missing)}")
    entry = float(entry_price)
    stop = float(stop_price)
    if entry <= 0 or stop <= 0 or stop >= entry:
        raise ValueError("long spot outcome requires 0 < stop < entry")
    if fee_pct_per_side < 0 or slippage_pct_per_side < 0:
        raise ValueError("fees and slippage cannot be negative")

    d = future_candles.reset_index(drop=True).copy()
    for col in ("open", "high", "low", "close"):
        d[col] = pd.to_numeric(d[col], errors="coerce")
    d = d.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    if d.empty:
        return {"status": "unmeasured", "reason": "no_future_candles",
                "mfe_pct": None, "mae_pct": None, "targets": {}}

    mfe = (float(d["high"].max()) / entry - 1.0) * 100.0
    mae = (float(d["low"].min()) / entry - 1.0) * 100.0
    stop_index = None
    stop_fill = None
    for idx, row in d.iterrows():
        if float(row["open"]) <= stop:
            stop_index, stop_fill = idx, float(row["open"])
            break
        if float(row["low"]) <= stop:
            stop_index, stop_fill = idx, stop
            break

    fee_and_slippage_pct = 2.0 * (float(fee_pct_per_side) + float(slippage_pct_per_side))
    targets = {}
    for target_pct in target_returns_pct:
        target_pct = float(target_pct)
        if target_pct <= 0:
            raise ValueError("target returns must be positive")
        target_price = entry * (1.0 + target_pct / 100.0)
        hit_index = None
        same_bar_ambiguous = False
        for idx, row in d.iterrows():
            stop_touched = float(row["open"]) <= stop or float(row["low"]) <= stop
            target_touched = float(row["high"]) >= target_price
            if stop_touched and target_touched:
                same_bar_ambiguous = True
                break
            if stop_touched:
                break
            if target_touched:
                hit_index = idx
                break
        if same_bar_ambiguous:
            state = "stop_first_same_bar_ambiguous"
        elif hit_index is not None and (stop_index is None or hit_index < stop_index):
            state = "target_hit"
        elif stop_index is not None:
            state = "stop_hit_first"
        else:
            state = "not_reached"
        targets[str(int(target_pct) if target_pct.is_integer() else target_pct)] = {
            "target_price": target_price,
            "state": state,
            "bars_to_target": int(hit_index + 1) if state == "target_hit" else None,
            "gross_target_return_pct": target_pct if state == "target_hit" else None,
            "net_target_return_after_costs_pct": (
                target_pct - fee_and_slippage_pct if state == "target_hit" else None
            ),
        }

    stop_net_return = None
    if stop_index is not None:
        stop_net_return = (stop_fill / entry - 1.0) * 100.0 - fee_and_slippage_pct
    return {
        "status": "measured",
        "bars_observed": int(len(d)),
        "mfe_pct": mfe,
        "mae_pct": mae,
        "stop": {
            "state": "stop_hit" if stop_index is not None else "not_hit",
            "bars_to_stop": int(stop_index + 1) if stop_index is not None else None,
            "fill_price": stop_fill,
            "net_return_after_costs_pct": stop_net_return,
        },
        "targets": targets,
        "same_bar_policy": "stop_first_conservative",
        "round_trip_cost_pct": fee_and_slippage_pct,
    }
