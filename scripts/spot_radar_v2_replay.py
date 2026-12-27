"""Point-in-time OHLCV replay for Spot Radar v2 research.

For each decision, only candles up to the decision close are passed to the shared
v2 pipeline. Entry is the next candle open. This is a research replay, not an
execution simulator; slippage/fees are simple configurable assumptions.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from spot_radar_v2_pipeline import build_research_snapshot  # noqa: E402
from spot_radar_features_v2 import build_ohlcv_features  # noqa: E402
from spot_radar_v2_outcomes import (  # noqa: E402
    evaluate_forward_path, evaluate_dynamic_atr_trail,
)


def run_symbol_replay(
    candles: pd.DataFrame,
    symbol: str,
    timeframe: str,
    minimum_history: int = 260,
    lookahead_bars: int = 168,
    stop_atr_multiple: float = 2.0,
    fee_pct_per_side: float = 0.1,
    slippage_pct_per_side: float = 0.1,
) -> dict:
    required = {"timestamp", "open", "high", "low", "close", "volume"}
    missing = required - set(candles.columns)
    if missing:
        raise ValueError(f"missing replay columns: {sorted(missing)}")
    if minimum_history < 220 or lookahead_bars < 1 or stop_atr_multiple <= 0:
        raise ValueError("invalid replay window or stop ATR multiple")

    data = candles.copy().sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume"):
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna(subset=list(required)).reset_index(drop=True)
    if len(data) <= minimum_history + 1:
        return {
            "symbol": symbol, "timeframe": timeframe, "status": "unmeasured",
            "reason": "insufficient_history", "decisions": 0, "candidate_events": [],
            "mode": "research_only_no_order_execution",
        }

    # Causal features are computed once; recomputing every growing prefix is quadratic.
    feature_frame = build_ohlcv_features(data)
    events = []
    total_decisions = 0
    end_index = len(data) - 1 - lookahead_bars
    for decision_index in range(minimum_history - 1, end_index + 1):
        # Strict point-in-time prefix. No future row is passed to the feature engine.
        history = data.iloc[:decision_index + 1]
        snapshot = build_research_snapshot(
            history,
            precomputed_features=feature_frame.iloc[:decision_index + 1],
            context={"quality": {
                "liquidity_status": "unknown",
                "data_quality_status": "valid",
                "manipulation_status": "unknown",
            }},
        )
        total_decisions += 1
        discovery = snapshot["discovery"]
        if not discovery.get("has_research_candidate"):
            continue

        entry_row = data.iloc[decision_index + 1]
        entry_price = float(entry_row["open"])
        atr = snapshot["features"].get("atr14")
        stop_price = 0.0
        dynamic_atr_outcomes = {}
        structural_outcome = {
            "status": "unmeasured", "reason": "entry_or_stop_unavailable",
            "mfe_pct": None, "mae_pct": None, "targets": {},
        }
        if atr is None or float(atr) <= 0 or entry_price <= 0:
            outcome = {
                "status": "unmeasured",
                "reason": "entry_or_decision_atr_unavailable",
                "mfe_pct": None, "mae_pct": None, "targets": {},
            }
        else:
            stop_price = entry_price - float(atr) * float(stop_atr_multiple)
            if stop_price <= 0:
                outcome = {
                    "status": "unmeasured",
                    "reason": "atr_stop_nonpositive",
                    "mfe_pct": None, "mae_pct": None, "targets": {},
                }
            else:
                future = data.iloc[
                    decision_index + 1 : decision_index + 1 + lookahead_bars
                ][["open", "high", "low", "close"]]
                outcome = evaluate_forward_path(
                    future,
                    entry_price=entry_price,
                    stop_price=stop_price,
                    target_returns_pct=(10, 20, 30),
                    fee_pct_per_side=fee_pct_per_side,
                    slippage_pct_per_side=slippage_pct_per_side,
                )
                dynamic_atr_outcomes = {}
                for multiple in (1.5, 2.0, 2.5, 3.0):
                    dynamic_atr_outcomes[str(multiple)] = evaluate_dynamic_atr_trail(
                        history[["open", "high", "low", "close"]],
                        future,
                        entry_price=entry_price,
                        atr_multiple=multiple,
                        target_returns_pct=(10, 20, 30),
                        fee_pct_per_side=fee_pct_per_side,
                        slippage_pct_per_side=slippage_pct_per_side,
                    )
                structural_stop = snapshot["features"].get("prior_low_20")
                structural_outcome = None
                if structural_stop is not None and 0 < float(structural_stop) < entry_price:
                    structural_outcome = evaluate_forward_path(
                        future, entry_price=entry_price,
                        stop_price=float(structural_stop),
                        target_returns_pct=(10, 20, 30),
                        fee_pct_per_side=fee_pct_per_side,
                        slippage_pct_per_side=slippage_pct_per_side,
                    )
                else:
                    structural_outcome = {
                        "status": "unmeasured",
                        "reason": "prior_20_bar_support_unavailable_or_above_entry",
                        "mfe_pct": None, "mae_pct": None, "targets": {},
                    }

        if atr is None or float(atr) <= 0 or entry_price <= 0 or stop_price <= 0:
            dynamic_atr_outcomes = {}
            structural_outcome = {
                "status": "unmeasured", "reason": "entry_or_stop_unavailable",
                "mfe_pct": None, "mae_pct": None, "targets": {},
            }

        events.append({
            "symbol": symbol,
            "timeframe": timeframe,
            "decision_timestamp": data.iloc[decision_index]["timestamp"],
            "entry_timestamp": entry_row["timestamp"],
            "entry_price_next_bar_open": entry_price,
            "experimental_stop_atr_multiple": stop_atr_multiple,
            "candidate_engines": discovery.get("candidate_engines", []),
            "feature_availability": snapshot.get("feature_availability", {}),
            "outcome": outcome,
            "structural_stop_comparison": structural_outcome,
            "dynamic_atr_trailing_comparisons": dynamic_atr_outcomes,
            "probability": None,
        })

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "status": "measured",
        "decisions": total_decisions,
        "candidate_event_count": len(events),
        "candidate_events": events,
        "entry_policy": "next_bar_open_after_decision_close",
        "stop_policy": f"experimental_{stop_atr_multiple}x_decision_ATR",
        "lookahead_bars": lookahead_bars,
        "mode": "research_only_no_order_execution",
    }


def main():
    parser = argparse.ArgumentParser(description="Spot Radar v2 point-in-time OHLCV replay")
    parser.add_argument("--input", required=True, help="CSV with timestamp,open,high,low,close,volume")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--minimum-history", type=int, default=260)
    parser.add_argument("--lookahead-bars", type=int, default=168)
    parser.add_argument("--stop-atr-multiple", type=float, default=2.0)
    parser.add_argument("--output", default="reports/spot_radar_v2_replay.json")
    args = parser.parse_args()
    frame = pd.read_csv(args.input)
    result = run_symbol_replay(
        frame, args.symbol, args.timeframe, args.minimum_history,
        args.lookahead_bars, args.stop_atr_multiple,
    )
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "decisions": result.get("decisions"),
        "candidate_events": result.get("candidate_event_count"),
        "status": result["status"],
    }))


if __name__ == "__main__":
    main()
