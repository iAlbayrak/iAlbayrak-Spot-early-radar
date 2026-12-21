"""Summarize live Spot Early Radar alert quality from forward outcomes.

Read-only performance reporting. This does not place orders or change alert logic.
Success is reported transparently at multiple thresholds; it is not a calibrated
probability and small +1/+2% moves are shown separately from meaningful moves.
"""
from __future__ import annotations
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTCOMES_PATH = ROOT / "config" / "telegram_alert_outcomes.json"
REPORT_PATH = ROOT / "reports" / "early_radar_performance.json"

HORIZONS = ("1d", "3d", "7d", "14d", "30d")


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _pct_rate(values, predicate):
    if not values:
        return None
    return round(100.0 * sum(bool(predicate(v)) for v in values) / len(values), 2)


def summarize_alerts(alerts):
    """Pure aggregation used by the scheduled report and regression tests."""
    by_horizon = {}
    by_phase = defaultdict(lambda: defaultdict(list))
    source_matched = []
    for alert in alerts:
        source = str(alert.get("exchange_source") or "").strip().lower()
        status = str(alert.get("outcome_source_status") or "").strip().lower()
        if source not in {"okx", "gateio"} or status != f"measured_on:{source}":
            continue
        source_matched.append(alert)
    for alert in source_matched:
        phase = str(alert.get("phase") or alert.get("alert_phase") or "UNKNOWN")
        for horizon, outcome in (alert.get("outcomes") or {}).items():
            if horizon not in HORIZONS or not isinstance(outcome, dict):
                continue
            if not _num(outcome.get("end_close_return_pct")):
                continue
            row = {
                "return_pct": float(outcome["end_close_return_pct"]),
                "mfe_pct": float(outcome["mfe_pct"]) if _num(outcome.get("mfe_pct")) else None,
                "mae_pct": float(outcome["mae_pct"]) if _num(outcome.get("mae_pct")) else None,
                "tp_hits": outcome.get("structural_tp_hits") or {},
                "first_level_event": outcome.get("first_level_event"),
                "first_level_net_return_pct": float(outcome["first_level_net_return_pct"])
                    if _num(outcome.get("first_level_net_return_pct")) else None,
            }
            by_phase[phase][horizon].append(row)

    def metrics(rows):
        if not rows:
            return {"n": 0}
        returns = [r["return_pct"] for r in rows]
        mfes = [r["mfe_pct"] for r in rows if r["mfe_pct"] is not None]
        maes = [r["mae_pct"] for r in rows if r["mae_pct"] is not None]
        result = {
            "n": len(rows),
            "positive_close_rate_pct": _pct_rate(returns, lambda x: x > 0),
            "meaningful_5pct_close_rate_pct": _pct_rate(returns, lambda x: x >= 5),
            "meaningful_10pct_close_rate_pct": _pct_rate(returns, lambda x: x >= 10),
            "meaningful_20pct_close_rate_pct": _pct_rate(returns, lambda x: x >= 20),
            "avg_close_return_pct": round(sum(returns) / len(returns), 4),
            "avg_mfe_pct": round(sum(mfes) / len(mfes), 4) if mfes else None,
            "avg_mae_pct": round(sum(maes) / len(maes), 4) if maes else None,
        }
        for target in ("tp1", "tp2", "tp3"):
            observed = [bool(r["tp_hits"].get(target, {}).get("hit_by_high_within_horizon"))
                        for r in rows if target in r["tp_hits"]]
            result[f"{target}_observed_n"] = len(observed)
            result[f"{target}_hit_rate_pct"] = round(100 * sum(observed) / len(observed), 2) if observed else None
        event_rows = [r for r in rows if r["first_level_event"] in {"tp1_first", "stop_first"}]
        event_returns = [r["first_level_net_return_pct"] for r in rows
                         if r["first_level_net_return_pct"] is not None]
        result["first_level_event_observed_n"] = sum(
            r["first_level_event"] in {"tp1_first", "stop_first", "ambiguous_same_candle", "no_level_hit",
                                       "tp1_hit_stop_unknown", "stop_level_missing_no_target_hit"}
            for r in rows
        )
        result["first_level_resolved_n"] = len(event_rows)
        result["tp1_first_rate_pct_of_resolved"] = (
            round(100 * sum(r["first_level_event"] == "tp1_first" for r in event_rows) / len(event_rows), 2)
            if event_rows else None
        )
        result["stop_first_rate_pct_of_resolved"] = (
            round(100 * sum(r["first_level_event"] == "stop_first" for r in event_rows) / len(event_rows), 2)
            if event_rows else None
        )
        result["ambiguous_same_candle_n"] = sum(r["first_level_event"] == "ambiguous_same_candle" for r in rows)
        result["no_level_hit_n"] = sum(r["first_level_event"] == "no_level_hit" for r in rows)
        result["tp1_hit_stop_unknown_n"] = sum(r["first_level_event"] == "tp1_hit_stop_unknown" for r in rows)
        result["stop_level_missing_n"] = sum(r["first_level_event"] == "stop_level_missing_no_target_hit" for r in rows)
        result["mean_first_level_net_return_pct"] = (
            round(sum(event_returns) / len(event_returns), 4) if event_returns else None
        )
        return result

    for horizon in HORIZONS:
        rows = [row for phase_rows in by_phase.values() for row in phase_rows.get(horizon, [])]
        by_horizon[horizon] = metrics(rows)

    return {
        "source_matched_alert_count": len(source_matched),
        "excluded_unmatched_source_alert_count": len(alerts) - len(source_matched),
        "all_alerts": by_horizon,
        "by_alert_phase": {
            phase: {horizon: metrics(rows.get(horizon, [])) for horizon in HORIZONS}
            for phase, rows in sorted(by_phase.items())
        },
        "sample_size_note": "Rates with small n are descriptive only and should not be treated as stable probabilities.",
    }


def main():
    if not OUTCOMES_PATH.exists():
        payload = {"alerts": []}
    else:
        payload = json.loads(OUTCOMES_PATH.read_text(encoding="utf-8"))
    alerts = payload.get("alerts") if isinstance(payload, dict) else []
    if not isinstance(alerts, list):
        alerts = []
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "read_only_live_alert_performance_tracking",
        "definitions": {
            "positive": "end-of-horizon close return > 0%",
            "meaningful_5pct": "end-of-horizon close return >= +5%",
            "meaningful_10pct": "end-of-horizon close return >= +10%",
            "meaningful_20pct": "end-of-horizon close return >= +20%",
            "tp_hit": "recorded target price touched by candle high within the horizon; not event-ordered",
            "first_level_event": "hourly order of first TP1/structural-stop touch; same-candle touches are ambiguous",
            "first_level_net_return": "TP1 or stop reference return less assumed 0.4% round-trip fees and slippage; only resolved first events are included",
        },
        "alerts_logged": len(alerts),
        "source_matched_alerts": sum(1 for a in alerts if str(a.get("exchange_source") or "").strip().lower() in {"okx", "gateio"} and str(a.get("outcome_source_status") or "").strip().lower() == "measured_on:" + str(a.get("exchange_source") or "").strip().lower()),
        "metrics": summarize_alerts(alerts),
        "limitations": [
            "Only outcomes measured on the same exchange recorded in each alert are included. Legacy alerts without a verified exchange match are excluded.",
            "Forward outcomes use exchange OHLCV and do not reconstruct fills, fees, spread or market impact.",
            "A high win rate alone is not the objective; meaningful-move rates and missed-mover diagnostics must also be reviewed.",
            "The report does not claim or guarantee a 70-80% success rate.",
        ],
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"PERFORMANCE_ALERTS_LOGGED={len(alerts)}")
    for horizon in HORIZONS:
        m = report["metrics"]["all_alerts"][horizon]
        print(f"PERFORMANCE_{horizon}_N={m['n']}")
        if m["n"]:
            print(f"PERFORMANCE_{horizon}_POSITIVE_RATE_PCT={m['positive_close_rate_pct']}")
            print(f"PERFORMANCE_{horizon}_MEANINGFUL_10PCT_RATE_PCT={m['meaningful_10pct_close_rate_pct']}")
    print(f"PERFORMANCE_REPORT={REPORT_PATH}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
