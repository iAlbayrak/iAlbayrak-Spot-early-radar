"""Time-purged walk-forward evaluation for Spot Radar v2 CSV histories.

All labels must mature within their own train/validation/test segment. The
current rule set is evaluated as-is; this tool does not tune thresholds or
calibrate probabilities. Input universes must be point-in-time/survivorship
audited separately.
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
from spot_radar_v2_outcomes import evaluate_forward_path  # noqa: E402


TIMEFRAME_MS = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def parse_boundary(value: str) -> int:
    dt = pd.Timestamp(value)
    if dt.tzinfo is None:
        dt = dt.tz_localize("UTC")
    return int(dt.timestamp() * 1000)


def audit_candle_spacing(timestamps: list[int], interval_ms: int) -> dict:
    gaps = []
    irregular = []
    for previous, current in zip(timestamps, timestamps[1:]):
        delta = int(current) - int(previous)
        if delta == interval_ms:
            continue
        if delta > interval_ms and delta % interval_ms == 0:
            gaps.append({
                "after_timestamp": int(previous),
                "before_timestamp": int(current),
                "missing_candles": delta // interval_ms - 1,
            })
        else:
            irregular.append({
                "after_timestamp": int(previous),
                "before_timestamp": int(current),
                "delta_ms": delta,
            })
    return {
        "gap_count": len(gaps),
        "missing_candle_count": sum(x["missing_candles"] for x in gaps),
        "irregular_interval_count": len(irregular),
        "gaps": gaps,
        "irregular_intervals": irregular,
    }


def assign_segment(decision_ts: int, outcome_end_ts: int, train_end: int, validation_end: int, test_end: int) -> str | None:
    if decision_ts < train_end and outcome_end_ts <= train_end:
        return "train"
    if train_end <= decision_ts < validation_end and outcome_end_ts <= validation_end:
        return "validation"
    if validation_end <= decision_ts < test_end and outcome_end_ts <= test_end:
        return "test"
    return None


def _target_summary(events: list[dict], target: int) -> dict:
    key = str(target)
    measured = [event for event in events if event.get("outcome", {}).get("status") == "measured"]
    hits = sum(event["outcome"].get("targets", {}).get(key, {}).get("state") == "target_hit" for event in measured)
    return {
        "measured": len(measured),
        "target_hits": int(hits),
        "hit_rate": hits / len(measured) if measured else None,
    }


def summarize_segment(baseline: list[dict], candidates: list[dict]) -> dict:
    targets = {}
    for target in (10, 20, 30):
        base = _target_summary(baseline, target)
        cand = _target_summary(candidates, target)
        targets[str(target)] = {
            "baseline": base,
            "candidate": cand,
            "candidate_lift_vs_baseline": (
                cand["hit_rate"] / base["hit_rate"]
                if cand["hit_rate"] is not None and base["hit_rate"] not in (None, 0) else None
            ),
            "candidate_capture_of_baseline_hits": (
                cand["target_hits"] / base["target_hits"] if base["target_hits"] else None
            ),
        }
    engines = sorted({engine for event in candidates for engine in event.get("candidate_engines", [])})
    engine_summary = {}
    for engine in engines:
        selected = [event for event in candidates if engine in event.get("candidate_engines", [])]
        engine_summary[engine] = {
            str(target): _target_summary(selected, target) for target in (10, 20, 30)
        }
    return {
        "baseline_decisions": len(baseline),
        "candidate_decisions": len(candidates),
        "candidate_rate": len(candidates) / len(baseline) if baseline else None,
        "targets": targets,
        "by_engine": engine_summary,
    }


def run_walk_forward(
    input_dir: str | Path,
    timeframe: str,
    train_end_ms: int,
    validation_end_ms: int,
    test_end_ms: int,
    minimum_history: int = 260,
    lookahead_bars: int = 168,
    stop_atr_multiple: float = 2.0,
    fee_pct_per_side: float = 0.1,
    slippage_pct_per_side: float = 0.1,
) -> dict:
    if timeframe not in TIMEFRAME_MS:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    if not train_end_ms < validation_end_ms < test_end_ms:
        raise ValueError("boundaries must satisfy train_end < validation_end < test_end")
    if minimum_history < 220 or lookahead_bars < 1 or stop_atr_multiple <= 0:
        raise ValueError("invalid replay parameters")
    interval = TIMEFRAME_MS[timeframe]
    files = sorted(Path(input_dir).glob("*.csv"))
    if not files:
        raise ValueError("no symbol CSV files found")

    baseline = {name: [] for name in ("train", "validation", "test")}
    candidates = {name: [] for name in ("train", "validation", "test")}
    audit = []
    for path in files:
        frame = pd.read_csv(path)
        symbol = str(frame["symbol"].iloc[0]) if "symbol" in frame.columns and len(frame) else path.stem
        required = ["timestamp", "open", "high", "low", "close", "volume"]
        missing = sorted(set(required) - set(frame.columns))
        if missing:
            audit.append({"symbol": symbol, "status": "skipped", "reason": f"missing_columns:{missing}"})
            continue
        data = frame[required].copy()
        for col in required:
            data[col] = pd.to_numeric(data[col], errors="coerce")
        data = data.dropna(subset=required).sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
        spacing_audit = audit_candle_spacing(data["timestamp"].astype("int64").tolist(), interval)
        if spacing_audit["gap_count"] or spacing_audit["irregular_interval_count"]:
            audit.append({
                "symbol": symbol,
                "status": "skipped",
                "reason": "candle_spacing_incomplete_or_irregular",
                "spacing_audit": spacing_audit,
            })
            continue
        if len(data) < minimum_history + lookahead_bars + 1:
            audit.append({"symbol": symbol, "status": "skipped", "reason": "insufficient_history"})
            continue

        feature_frame = build_ohlcv_features(data)
        symbol_counts = {"eligible_decisions": 0, "purged_or_outside": 0, "candidate_decisions": 0}
        end_index = len(data) - lookahead_bars - 1
        for decision_index in range(minimum_history - 1, end_index + 1):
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
            entry_index = decision_index + 1
            future_end_index = entry_index + lookahead_bars - 1
            decision_ts = int(data.iloc[decision_index]["timestamp"])
            outcome_end_ts = int(data.iloc[future_end_index]["timestamp"]) + interval
            segment = assign_segment(
                decision_ts, outcome_end_ts, train_end_ms, validation_end_ms, test_end_ms
            )
            if segment is None:
                symbol_counts["purged_or_outside"] += 1
                continue
            entry = float(data.iloc[entry_index]["open"])
            atr = snapshot.get("features", {}).get("atr14")
            if atr is None or pd.isna(atr) or float(atr) <= 0 or entry <= 0:
                continue
            stop = entry - float(atr) * stop_atr_multiple
            if stop <= 0:
                continue
            future = data.iloc[entry_index:future_end_index + 1][["open", "high", "low", "close"]]
            outcome = evaluate_forward_path(
                future, entry, stop, (10, 20, 30),
                fee_pct_per_side, slippage_pct_per_side,
            )
            base_event = {
                "symbol": symbol,
                "decision_timestamp": decision_ts,
                "entry_timestamp": int(data.iloc[entry_index]["timestamp"]),
                "outcome_end_timestamp": outcome_end_ts,
                "outcome": outcome,
            }
            baseline[segment].append(base_event)
            symbol_counts["eligible_decisions"] += 1
            discovery = snapshot.get("discovery", {})
            if discovery.get("has_research_candidate"):
                candidates[segment].append({
                    **base_event,
                    "candidate_engines": discovery.get("candidate_engines", []),
                })
                symbol_counts["candidate_decisions"] += 1
        audit.append({"symbol": symbol, "status": "measured", **symbol_counts})

    segments = {
        name: summarize_segment(baseline[name], candidates[name])
        for name in ("train", "validation", "test")
    }
    return {
        "mode": "research_only_time_purged_walk_forward_no_probability_calibration",
        "timeframe": timeframe,
        "boundaries_ms": {
            "train_end_exclusive": train_end_ms,
            "validation_end_exclusive": validation_end_ms,
            "test_end_exclusive": test_end_ms,
        },
        "lookahead_bars": lookahead_bars,
        "label_maturity_policy": "each decision's full forward outcome window must end inside its own segment; boundary-crossing labels are purged",
        "entry_policy": "next_bar_open_after_decision_close",
        "stop_policy": f"experimental_{stop_atr_multiple}x_decision_ATR",
        "same_bar_policy": "stop_first_conservative",
        "round_trip_cost_assumption_pct": 2 * (fee_pct_per_side + slippage_pct_per_side),
        "segments": segments,
        "symbol_audit": audit,
        "symbols_processed": sum(x["status"] == "measured" for x in audit),
        "candidate_events": candidates,
        "limitations": [
            "This evaluates the current fixed rule set; no parameter fitting or probability calibration is performed.",
            "Train/validation/test periods must be selected before inspecting results.",
            "Universe survivorship and point-in-time listing membership are not repaired by this evaluator.",
            "Input CSVs must have consistent timestamp semantics and closed candles.",
            "Metrics are descriptive and may remain correlated across symbols and regimes.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Time-purged walk-forward evaluation for Spot Radar v2")
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--train-end", required=True)
    parser.add_argument("--validation-end", required=True)
    parser.add_argument("--test-end", required=True)
    parser.add_argument("--minimum-history", type=int, default=260)
    parser.add_argument("--lookahead-bars", type=int, default=168)
    parser.add_argument("--stop-atr-multiple", type=float, default=2.0)
    parser.add_argument("--fee-pct-per-side", type=float, default=0.1)
    parser.add_argument("--slippage-pct-per-side", type=float, default=0.1)
    parser.add_argument("--output", default="reports/spot_radar_v2_walk_forward.json")
    args = parser.parse_args()
    result = run_walk_forward(
        args.input_dir, args.timeframe, parse_boundary(args.train_end),
        parse_boundary(args.validation_end), parse_boundary(args.test_end),
        args.minimum_history, args.lookahead_bars, args.stop_atr_multiple,
        args.fee_pct_per_side, args.slippage_pct_per_side,
    )
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "segments": {k: {"baseline": v["baseline_decisions"], "candidates": v["candidate_decisions"]} for k, v in result["segments"].items()},
        "symbols_processed": result["symbols_processed"],
    }, indent=2))


if __name__ == "__main__":
    main()
