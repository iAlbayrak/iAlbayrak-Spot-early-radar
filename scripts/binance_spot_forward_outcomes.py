"""Measure forward performance of post-installation Spot Radar scan decisions.

Consumes the scanner's timestamped JSONL output, waits for a fully matured
forward horizon, enters at the next bar open, and uses the shared conservative
outcome evaluator. This is read-only research; it does not trade or schedule.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import ccxt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from spot_radar_exchange_adapter_v2 import _closed_ohlcv, _timeframe_ms
from spot_radar_v2_outcomes import evaluate_forward_path


def read_scan_decisions(paths):
    decisions = []
    for path in paths:
        with Path(path).open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                for timeframe, item in (row.get("timeframes") or {}).items():
                    if item.get("status") != "available":
                        continue
                    snapshot = item.get("snapshot") or {}
                    engines = (snapshot.get("discovery") or {}).get("candidate_engines") or []
                    if not engines:
                        continue
                    features = snapshot.get("features") or {}
                    target_plan = snapshot.get("target_plan") or {}
                    objective_scenarios = target_plan.get("upside_objectives_20pct_and_above")
                    if objective_scenarios is None:
                        objective_scenarios = [
                            item for item in target_plan.get("scenarios", [])
                            if float(item.get("upside_pct", 0)) >= 20.0
                        ]
                    target_percentages = sorted({
                        round(float(item["upside_pct"]), 4)
                        for item in objective_scenarios
                        if float(item.get("upside_pct", 0)) >= 20.0
                    })
                    candle_ts = features.get("timestamp")
                    atr = features.get("atr14")
                    close = features.get("close")
                    try:
                        candle_ts, atr, close = int(candle_ts), float(atr), float(close)
                    except (TypeError, ValueError):
                        continue
                    if pd.isna(atr) or pd.isna(close) or atr <= 0 or close <= 0:
                        continue
                    decisions.append({
                        "symbol": row["symbol"], "timeframe": timeframe,
                        "candle_timestamp_ms": candle_ts,
                        "candidate_engines": sorted(set(engines)),
                        "decision_close": close, "decision_atr14": atr,
                        "target_percentages": target_percentages,
                        "target_scenarios": objective_scenarios,
                        "scan_source": str(path),
                    })
    # Stable deduplication protects against the same scan file being passed twice.
    unique = {}
    for row in decisions:
        key = (row["symbol"], row["timeframe"], row["candle_timestamp_ms"])
        unique[key] = row
    return sorted(unique.values(), key=lambda row: (
        row["symbol"], row["timeframe"], row["candle_timestamp_ms"]
    ))


def _closed_future(exchange, symbol, timeframe, decision_ms, bars, now_ms):
    duration = _timeframe_ms(exchange, timeframe)
    if now_ms < decision_ms + bars * duration:
        return None, "horizon_not_matured"
    raw = exchange.fetch_ohlcv(symbol, timeframe, decision_ms, bars)
    future = _closed_ohlcv(raw, duration, now_ms)
    if len(future) < bars:
        return None, "future_history_incomplete"
    future = future[future["timestamp"] >= decision_ms].head(bars).reset_index(drop=True)
    expected = [decision_ms + i * duration for i in range(bars)]
    if future["timestamp"].astype("int64").tolist() != expected:
        return None, "future_candle_gap_or_boundary_mismatch"
    return future, None


def _summarize(records, engine=None):
    selected = [r for r in records if engine is None or (r.get("episode_engine") == engine if "episode_engine" in r else engine in r["candidate_engines"])]
    result = {"events": len(selected), "targets": {}}
    target_keys = sorted({
        key for row in selected for key in row["outcome"].get("targets", {})
    }, key=lambda value: float(value))
    for target in target_keys:
        states = [r["outcome"]["targets"][target]["state"] for r in selected
                  if target in r["outcome"].get("targets", {})]
        denominator = len(states)
        hits = sum(state == "target_hit" for state in states)
        stopped = sum(state in {"stop_hit_first", "stop_first_same_bar_ambiguous"} for state in states)
        result["targets"][target] = {
            "target_hits": hits,
            "target_before_stop_rate_pct": round(100 * hits / denominator, 4) if denominator else None,
            "stop_first_or_ambiguous": stopped,
            "not_reached_or_other": denominator - hits - stopped,
            "measured_events": denominator,
        }
    return result


def evaluate_post_installation(exchange, decisions, horizon_bars=168,
                               atr_stop_multiple=2.0, fee_pct_per_side=0.1,
                               slippage_pct_per_side=0.1, now_ms=None):
    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    measured, pending = [], []
    for row in decisions:
        duration = _timeframe_ms(exchange, row["timeframe"])
        decision_ms = row["candle_timestamp_ms"] + duration
        try:
            future, reason = _closed_future(
                exchange, row["symbol"], row["timeframe"], decision_ms,
                horizon_bars, now_ms,
            )
        except Exception as exc:
            future, reason = None, f"fetch_error:{type(exc).__name__}"
        if future is None:
            pending.append({**row, "decision_time_ms": decision_ms, "reason": reason})
            continue
        entry = float(future.iloc[0]["open"])
        stop = entry - atr_stop_multiple * row["decision_atr14"]
        if stop <= 0 or stop >= entry:
            pending.append({**row, "decision_time_ms": decision_ms,
                            "reason": "invalid_decision_atr_stop"})
            continue
        outcome = evaluate_forward_path(
            future, entry, stop, target_returns_pct=tuple(row["target_percentages"]),
            fee_pct_per_side=fee_pct_per_side,
            slippage_pct_per_side=slippage_pct_per_side,
        )
        measured.append({
            **row, "decision_time_ms": decision_ms, "entry_price": entry,
            "stop_price": stop, "outcome": outcome,
            "measurement": "post_installation_forward_only",
        })

    # One independent-ish episode per symbol/timeframe/engine per outcome horizon.
    # Raw decision stats remain available separately and are explicitly overlapping.
    episode_records = []
    last_seen = {}
    for row in measured:
        duration = _timeframe_ms(exchange, row["timeframe"])
        for engine in row["candidate_engines"]:
            key = (row["symbol"], row["timeframe"], engine)
            if key not in last_seen or row["decision_time_ms"] - last_seen[key] >= horizon_bars * duration:
                episode_records.append({**row, "episode_engine": engine})
                last_seen[key] = row["decision_time_ms"]

    engines = ("volume_anomaly", "early_accumulation", "structural_reversal",
               "breakout_preparation", "momentum_ignition")
    return {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "measurement_scope": "post_installation_scan_decisions_only",
        "horizon_bars": horizon_bars,
        "stop_policy": f"{atr_stop_multiple}x decision-time ATR14",
        "entry_policy": "next_bar_open_after_closed_decision_candle",
        "same_bar_policy": "stop_first_conservative",
        "round_trip_cost_pct": 2 * (fee_pct_per_side + slippage_pct_per_side),
        "decisions_seen": len(decisions), "matured_decisions": len(measured),
        "pending_or_unmeasured": len(pending),
        "raw_overlapping_decision_metrics": _summarize(measured),
        "deduplicated_episode_count": len(episode_records),
        "deduplicated_episode_metrics": {
            engine: _summarize(episode_records, engine) for engine in engines
        },
        "records": measured, "pending": pending,
        "limitations": [
            "candidate windows overlap in raw decision metrics",
            "episode de-duplication is a reporting convention, not proof of statistical independence",
            "this measures candidate target-before-stop outcomes, not portfolio PnL or executable fills",
            "only symbols and timeframes present in post-installation scan logs are measured",
            "missing source evidence remains unknown and is not imputed",
        ],
        "probability": None,
        "mode": "research_only_no_order_execution",
    }


def main():
    parser = argparse.ArgumentParser(description="Measure post-installation Spot Radar forward outcomes")
    parser.add_argument("--scan-jsonl", nargs="+", required=True)
    parser.add_argument("--horizon-bars", type=int, default=168)
    parser.add_argument("--atr-stop-multiple", type=float, default=2.0)
    parser.add_argument("--fee-pct-per-side", type=float, default=0.1)
    parser.add_argument("--slippage-pct-per-side", type=float, default=0.1)
    parser.add_argument("--output", default="reports/spot_radar_post_installation_forward.json")
    args = parser.parse_args()
    exchange = ccxt.binance({"enableRateLimit": True, "timeout": 30000,
                             "options": {"defaultType": "spot"}})
    try:
        decisions = read_scan_decisions(args.scan_jsonl)
        report = evaluate_post_installation(
            exchange, decisions, args.horizon_bars, args.atr_stop_multiple,
            args.fee_pct_per_side, args.slippage_pct_per_side,
        )
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps({
            "output": str(output), "decisions_seen": report["decisions_seen"],
            "matured": report["matured_decisions"],
            "pending": report["pending_or_unmeasured"],
            "deduplicated_episodes": report["deduplicated_episode_count"],
        }))
    finally:
        exchange.close()


if __name__ == "__main__":
    main()
