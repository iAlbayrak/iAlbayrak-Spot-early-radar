"""Multi-symbol, point-in-time batch replay for Spot Radar v2 research.

Input: one OHLCV CSV per symbol. Candidate signals come from the existing
single-symbol replay/shared research pipeline. Baselines evaluate every eligible
decision bar with the same next-bar-open entry, decision-time ATR stop and
forward outcome evaluator. Overlapping horizons are explicitly flagged.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from spot_radar_v2_replay import run_symbol_replay  # noqa: E402
from spot_radar_v2_outcomes import evaluate_forward_path  # noqa: E402
from spot_radar_features_v2 import build_ohlcv_features  # noqa: E402

TARGETS = (10, 20, 30)
REQUIRED = {"timestamp", "open", "high", "low", "close", "volume"}


def _timeframe_ms(timeframe: str) -> int | None:
    match = re.fullmatch(r"(\d+)(m|h|d|w)", timeframe.strip().lower())
    if not match:
        return None
    amount, unit = int(match.group(1)), match.group(2)
    return amount * {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}[unit]


def _clean_and_audit(frame: pd.DataFrame, timeframe: str) -> tuple[pd.DataFrame, dict]:
    missing = sorted(REQUIRED - set(frame.columns))
    if missing:
        raise ValueError(f"missing required columns: {missing}")
    raw = frame.copy()
    for col in ("timestamp", "open", "high", "low", "close", "volume"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    invalid_numeric = int(raw[list(REQUIRED)].isna().any(axis=1).sum())
    duplicate_timestamps = int(raw["timestamp"].duplicated(keep="first").sum())
    ordered = raw.sort_values("timestamp").drop_duplicates("timestamp", keep="first").reset_index(drop=True)
    valid_ohlc = (
        (ordered["open"] > 0) & (ordered["high"] > 0) &
        (ordered["low"] > 0) & (ordered["close"] > 0) &
        (ordered["volume"] >= 0) &
        (ordered["high"] >= ordered[["open", "close", "low"]].max(axis=1)) &
        (ordered["low"] <= ordered[["open", "close", "high"]].min(axis=1))
    )
    invalid_ohlc = int((~valid_ohlc).sum())
    clean = ordered.loc[valid_ohlc].dropna(subset=list(REQUIRED)).reset_index(drop=True)
    interval = _timeframe_ms(timeframe)
    gaps = 0
    if interval and len(clean) > 1:
        deltas = clean["timestamp"].diff().dropna()
        gaps = int((deltas > interval * 1.5).sum())
    audit = {
        "input_rows": int(len(raw)),
        "rows_after_timestamp_deduplication": int(len(ordered)),
        "rows_used": int(len(clean)),
        "invalid_numeric_rows": invalid_numeric,
        "duplicate_timestamps_removed": duplicate_timestamps,
        "invalid_ohlc_rows_removed": invalid_ohlc,
        "detected_gaps": gaps,
        "timeframe": timeframe,
        "timeframe_interval_ms": interval,
    }
    return clean, audit


def _target_counts(outcomes: list[dict], targets=TARGETS) -> dict:
    result = {}
    for target in targets:
        key = str(target)
        measured = [x for x in outcomes if x.get("status") == "measured" and key in x.get("targets", {})]
        hits = sum(x["targets"][key].get("state") == "target_hit" for x in measured)
        result[key] = {
            "measured": len(measured),
            "target_hits": int(hits),
            "target_hit_rate": hits / len(measured) if measured else None,
        }
    return result


def _non_overlapping(events: list[dict], timestamp_to_index: dict, lookahead_bars: int) -> list[dict]:
    """Greedy chronological subset with non-overlapping forward outcome windows."""
    selected = []
    next_allowed_index = -1
    for event in sorted(events, key=lambda x: str(x["decision_timestamp"])):
        index = timestamp_to_index.get(str(event["decision_timestamp"]))
        if index is None or index < next_allowed_index:
            continue
        selected.append(event)
        next_allowed_index = index + lookahead_bars
    return selected


def run_batch_replay(
    input_dir: str | Path,
    timeframe: str = "1h",
    minimum_history: int = 260,
    lookahead_bars: int = 168,
    stop_atr_multiple: float = 2.0,
    fee_pct_per_side: float = 0.1,
    slippage_pct_per_side: float = 0.1,
) -> dict:
    folder = Path(input_dir)
    files = sorted(folder.glob("*.csv")) if folder.is_dir() else [folder]
    if not files:
        raise ValueError(f"no CSV files found in {folder}")

    symbol_reports = []
    all_candidate_events = []
    all_baseline_outcomes = []
    timestamp_to_index_by_symbol = {}
    total_decisions = 0
    skipped = []

    for path in files:
        try:
            raw = pd.read_csv(path)
            symbol = str(raw["symbol"].iloc[0]) if "symbol" in raw.columns and len(raw) else path.stem
            candles, audit = _clean_and_audit(raw, timeframe)
            replay = run_symbol_replay(
                candles, symbol, timeframe, minimum_history, lookahead_bars,
                stop_atr_multiple, fee_pct_per_side, slippage_pct_per_side,
            )
            if replay.get("status") != "measured":
                symbol_reports.append({
                    "symbol": symbol, "status": replay.get("status"),
                    "reason": replay.get("reason"), "data_quality": audit,
                    "decisions": 0, "candidate_event_count": 0,
                })
                continue

            events = replay["candidate_events"]
            candidate_by_decision = {str(e["decision_timestamp"]): e for e in events}
            index_map = {str(ts): i for i, ts in enumerate(candles["timestamp"].tolist())}
            timestamp_to_index_by_symbol[symbol] = index_map
            baseline_outcomes = []
            end_index = len(candles) - 1 - lookahead_bars
            for decision_index in range(minimum_history - 1, end_index + 1):
                history = candles.iloc[:decision_index + 1].copy()
                feature_frame = build_ohlcv_features(history)
                if feature_frame.empty:
                    continue
                atr_raw = feature_frame.iloc[-1].get("atr14")
                entry_row = candles.iloc[decision_index + 1]
                entry = float(entry_row["open"])
                if pd.isna(atr_raw) or float(atr_raw) <= 0 or entry <= 0:
                    continue
                stop = entry - float(atr_raw) * stop_atr_multiple
                if stop <= 0:
                    continue
                future = candles.iloc[
                    decision_index + 1: decision_index + 1 + lookahead_bars
                ][["open", "high", "low", "close"]]
                baseline_outcomes.append(evaluate_forward_path(
                    future, entry, stop, TARGETS,
                    fee_pct_per_side, slippage_pct_per_side,
                ))

            decisions = max(0, end_index - (minimum_history - 1) + 1)
            total_decisions += decisions
            all_candidate_events.extend(events)
            all_baseline_outcomes.extend(baseline_outcomes)
            symbol_reports.append({
                "symbol": symbol,
                "status": "measured",
                "data_quality": audit,
                "decisions": decisions,
                "baseline_measured_decisions": len(baseline_outcomes),
                "candidate_event_count": len(events),
                "baseline_targets": _target_counts(baseline_outcomes),
                "candidate_targets": _target_counts([e["outcome"] for e in events]),
                "overlapping_windows": True,
            })
        except Exception as exc:
            skipped.append({"file": path.name, "error": str(exc)})

    baseline_metrics = _target_counts(all_baseline_outcomes)
    candidate_metrics = _target_counts([e["outcome"] for e in all_candidate_events])
    nonoverlap_events = []
    for report in symbol_reports:
        symbol = report.get("symbol")
        symbol_events = [e for e in all_candidate_events if e.get("symbol") == symbol]
        index_map = timestamp_to_index_by_symbol.get(symbol, {})
        nonoverlap_events.extend(_non_overlapping(symbol_events, index_map, lookahead_bars))
    nonoverlap_metrics = _target_counts([e["outcome"] for e in nonoverlap_events])

    comparison = {}
    for target in TARGETS:
        key = str(target)
        base = baseline_metrics[key]
        candidate = candidate_metrics[key]
        nonoverlap = nonoverlap_metrics[key]
        base_rate = base["target_hit_rate"]
        precision = candidate["target_hit_rate"]
        comparison[key] = {
            "baseline_target_hit_rate": base_rate,
            "candidate_precision": precision,
            "candidate_lift_vs_baseline": (
                precision / base_rate if precision is not None and base_rate not in (None, 0) else None
            ),
            "candidate_capture_of_all_baseline_hits": (
                candidate["target_hits"] / base["target_hits"] if base["target_hits"] else None
            ),
            "candidate_events": candidate["measured"],
            "candidate_target_hits": candidate["target_hits"],
            "non_overlapping_candidate_events": nonoverlap["measured"],
            "non_overlapping_candidate_precision": nonoverlap["target_hit_rate"],
            "non_overlapping_candidate_hits": nonoverlap["target_hits"],
        }

    return {
        "status": "measured" if symbol_reports else "unmeasured",
        "mode": "research_only_no_order_execution",
        "timeframe": timeframe,
        "minimum_history": minimum_history,
        "lookahead_bars": lookahead_bars,
        "stop_policy": f"experimental_{stop_atr_multiple}x_decision_ATR",
        "entry_policy": "next_bar_open_after_decision_close",
        "same_bar_policy": "stop_first_conservative",
        "round_trip_cost_assumption_pct": 2 * (fee_pct_per_side + slippage_pct_per_side),
        "symbols_processed": len(symbol_reports),
        "symbols_skipped": skipped,
        "total_decision_bars": total_decisions,
        "baseline_measured_decisions": len(all_baseline_outcomes),
        "candidate_event_count": len(all_candidate_events),
        "overlapping_windows": True,
        "independence_warning": (
            "Candidate and baseline decision windows overlap and are correlated. "
            "Rates/lift are descriptive, not independent-trial estimates or calibrated probabilities. "
            "The non-overlapping candidate subset is a sensitivity check, not a substitute for "
            "walk-forward/out-of-sample validation."
        ),
        "baseline": baseline_metrics,
        "candidates": candidate_metrics,
        "candidate_non_overlapping_subset": nonoverlap_metrics,
        "comparison": comparison,
        "symbols": symbol_reports,
        "candidate_events": all_candidate_events,
    }


def main():
    parser = argparse.ArgumentParser(description="Spot Radar v2 multi-symbol batch replay")
    parser.add_argument("--input-dir", required=True, help="Directory containing one OHLCV CSV per symbol")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--minimum-history", type=int, default=260)
    parser.add_argument("--lookahead-bars", type=int, default=168)
    parser.add_argument("--stop-atr-multiple", type=float, default=2.0)
    parser.add_argument("--fee-pct-per-side", type=float, default=0.1)
    parser.add_argument("--slippage-pct-per-side", type=float, default=0.1)
    parser.add_argument("--output", default="reports/spot_radar_v2_batch_replay.json")
    parser.add_argument("--events-csv", default="reports/spot_radar_v2_batch_events.csv")
    args = parser.parse_args()
    result = run_batch_replay(
        args.input_dir, args.timeframe, args.minimum_history, args.lookahead_bars,
        args.stop_atr_multiple, args.fee_pct_per_side, args.slippage_pct_per_side,
    )
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    events_path = ROOT / args.events_csv
    events_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(result["candidate_events"]).to_csv(events_path, index=False)
    print(json.dumps({
        "output": str(output), "events_csv": str(events_path),
        "symbols_processed": result["symbols_processed"],
        "decisions": result["total_decision_bars"],
        "candidate_events": result["candidate_event_count"],
        "comparison": result["comparison"],
    }, indent=2))


if __name__ == "__main__":
    main()
