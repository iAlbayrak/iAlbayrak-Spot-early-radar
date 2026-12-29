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
    initial_risk_pct = (entry - stop) / entry * 100.0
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
            target_touched = float(row["high"]) >= target_price * (1.0 - 1e-12)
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
            path_end_index = next(
                idx for idx, row in d.iterrows()
                if (float(row["open"]) <= stop or float(row["low"]) <= stop)
                and float(row["high"]) >= target_price * (1.0 - 1e-12)
            )
        elif hit_index is not None and (stop_index is None or hit_index < stop_index):
            state = "target_hit"
            path_end_index = hit_index
        elif stop_index is not None:
            state = "stop_hit_first"
            path_end_index = stop_index
        else:
            state = "not_reached"
            path_end_index = len(d) - 1
        path = d.iloc[:path_end_index + 1]
        path_mfe = (float(path["high"].max()) / entry - 1.0) * 100.0
        path_mae = (float(path["low"].min()) / entry - 1.0) * 100.0
        if state == "target_hit":
            exit_price = target_price
        elif stop_index is not None and state in {"stop_hit_first", "stop_first_same_bar_ambiguous"}:
            exit_price = stop_fill
        else:
            exit_price = float(d.iloc[path_end_index]["close"])
        gross_realized_return_pct = (exit_price / entry - 1.0) * 100.0
        net_realized_return_pct = gross_realized_return_pct - fee_and_slippage_pct
        targets[str(int(target_pct) if target_pct.is_integer() else target_pct)] = {
            "target_price": target_price,
            "state": state,
            "bars_to_target": int(hit_index + 1) if state == "target_hit" else None,
            "gross_target_return_pct": target_pct if state == "target_hit" else None,
            "net_target_return_after_costs_pct": (
                target_pct - fee_and_slippage_pct if state == "target_hit" else None
            ),
            "gross_realized_return_pct": gross_realized_return_pct,
            "net_realized_return_after_costs_pct": net_realized_return_pct,
            "gross_r_multiple": gross_realized_return_pct / initial_risk_pct,
            "net_r_multiple": net_realized_return_pct / initial_risk_pct,
            "mfe_until_exit_pct": path_mfe,
            "mae_until_exit_pct": path_mae,
            "bars_observed_until_exit": int(path_end_index + 1),
        }

    stop_net_return = None
    if stop_index is not None:
        stop_net_return = (stop_fill / entry - 1.0) * 100.0 - fee_and_slippage_pct
    return {
        "status": "measured",
        "bars_observed": int(len(d)),
        "mfe_pct": mfe,
        "mae_pct": mae,
        "initial_risk_pct": initial_risk_pct,
        "stop": {
            "state": "stop_hit" if stop_index is not None else "not_hit",
            "bars_to_stop": int(stop_index + 1) if stop_index is not None else None,
            "fill_price": stop_fill,
            "net_return_after_costs_pct": stop_net_return,
            "net_r_multiple": stop_net_return / initial_risk_pct if stop_net_return is not None else None,
        },
        "targets": targets,
        "same_bar_policy": "stop_first_conservative",
        "round_trip_cost_pct": fee_and_slippage_pct,
    }


def _wilder_atr(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    previous_close = frame["close"].shift(1)
    true_range = pd.concat([
        frame["high"] - frame["low"],
        (frame["high"] - previous_close).abs(),
        (frame["low"] - previous_close).abs(),
    ], axis=1).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def evaluate_dynamic_atr_trail(
    past_candles: pd.DataFrame,
    future_candles: pd.DataFrame,
    entry_price: float,
    atr_multiple: float = 2.0,
    target_returns_pct=(10.0, 20.0, 30.0),
    fee_pct_per_side: float = 0.1,
    slippage_pct_per_side: float = 0.1,
    atr_period: int = 14,
) -> dict:
    """Evaluate a causal, ratcheting ATR trail using only prior-bar information.

    Entry is assumed at the first future candle open. The stop applied to each
    future candle uses the high-water mark and ATR known BEFORE that candle.
    A candle touching both stop and target resolves stop-first. This is a
    research comparison, not an executable order model.
    """
    required = {"open", "high", "low", "close"}
    for label, frame in (("past", past_candles), ("future", future_candles)):
        missing = required - set(frame.columns)
        if missing:
            raise ValueError(f"missing {label} OHLC columns: {sorted(missing)}")
    entry = float(entry_price)
    multiple = float(atr_multiple)
    if entry <= 0 or multiple <= 0 or atr_period < 2:
        raise ValueError("entry, ATR multiple and ATR period must be positive")
    if fee_pct_per_side < 0 or slippage_pct_per_side < 0:
        raise ValueError("fees and slippage cannot be negative")

    past = past_candles.reset_index(drop=True).copy()
    future = future_candles.reset_index(drop=True).copy()
    combined = pd.concat([past, future], ignore_index=True)
    for col in required:
        combined[col] = pd.to_numeric(combined[col], errors="coerce")
    combined = combined.dropna(subset=list(required)).reset_index(drop=True)
    if len(combined) <= len(past) or future.empty:
        return {"status": "unmeasured", "reason": "missing_past_or_future_data",
                "mfe_pct": None, "mae_pct": None, "targets": {}}

    # Preserve the boundary after cleaning; malformed rows must not silently
    # shift the decision/entry boundary.
    if len(combined) != len(past) + len(future):
        return {"status": "unmeasured", "reason": "invalid_ohlc_rows",
                "mfe_pct": None, "mae_pct": None, "targets": {}}
    atr = _wilder_atr(combined, atr_period)
    initial_atr = atr.iloc[len(past) - 1]
    if pd.isna(initial_atr) or float(initial_atr) <= 0:
        return {"status": "unmeasured", "reason": "decision_atr_unavailable",
                "mfe_pct": None, "mae_pct": None, "targets": {}}

    future = combined.iloc[len(past):].reset_index(drop=True)
    future_atr = atr.iloc[len(past):].reset_index(drop=True)
    mfe = (float(future["high"].max()) / entry - 1.0) * 100.0
    mae = (float(future["low"].min()) / entry - 1.0) * 100.0
    cost_pct = 2.0 * (float(fee_pct_per_side) + float(slippage_pct_per_side))
    targets = {}

    for target_pct in target_returns_pct:
        target_pct = float(target_pct)
        if target_pct <= 0:
            raise ValueError("target returns must be positive")
        target_price = entry * (1.0 + target_pct / 100.0)
        stop_price = entry - multiple * float(initial_atr)
        if stop_price <= 0:
            targets[str(target_pct)] = {"state": "unmeasured", "reason": "nonpositive_initial_stop"}
            continue
        high_water = entry
        prior_atr = float(initial_atr)
        state = "not_reached"
        exit_price = float(future.iloc[-1]["close"])
        bars_to_exit = None
        stop_at_exit = None

        for idx, row in future.iterrows():
            # Stop only ratchets using information available before this bar.
            stop_price = max(stop_price, high_water - multiple * prior_atr)
            stop_touched = float(row["open"]) <= stop_price or float(row["low"]) <= stop_price
            target_touched = float(row["high"]) >= target_price * (1.0 - 1e-12)
            if stop_touched and target_touched:
                state = "stop_first_same_bar_ambiguous"
                exit_price = float(row["open"]) if float(row["open"]) <= stop_price else stop_price
                bars_to_exit = idx + 1
                stop_at_exit = stop_price
                break
            if stop_touched:
                state = "stop_hit"
                exit_price = float(row["open"]) if float(row["open"]) <= stop_price else stop_price
                bars_to_exit = idx + 1
                stop_at_exit = stop_price
                break
            if target_touched:
                state = "target_hit"
                exit_price = target_price
                bars_to_exit = idx + 1
                stop_at_exit = stop_price
                break

            high_water = max(high_water, float(row["high"]))
            current_atr = future_atr.iloc[idx]
            if not pd.isna(current_atr) and float(current_atr) > 0:
                prior_atr = float(current_atr)

        gross_return = (exit_price / entry - 1.0) * 100.0
        path_end = bars_to_exit if bars_to_exit is not None else len(future)
        path = future.iloc[:path_end]
        path_mfe = (float(path["high"].max()) / entry - 1.0) * 100.0
        path_mae = (float(path["low"].min()) / entry - 1.0) * 100.0
        targets[str(int(target_pct) if target_pct.is_integer() else target_pct)] = {
            "target_price": target_price,
            "state": state,
            "bars_to_exit": bars_to_exit,
            "exit_price": exit_price,
            "net_return_after_costs_pct": gross_return - cost_pct,
            "final_or_exit_trailing_stop": stop_at_exit if stop_at_exit is not None else stop_price,
            "mfe_until_exit_pct": path_mfe,
            "mae_until_exit_pct": path_mae,
            "bars_observed_until_exit": int(path_end),
        }

    return {
        "status": "measured",
        "bars_observed": int(len(future)),
        "mfe_pct": mfe,
        "mae_pct": mae,
        "atr_multiple": multiple,
        "atr_period": atr_period,
        "round_trip_cost_pct": cost_pct,
        "stop_update_policy": "prior_bar_atr_and_prior_high_watermark_only",
        "same_bar_policy": "stop_first_conservative",
        "targets": targets,
    }
