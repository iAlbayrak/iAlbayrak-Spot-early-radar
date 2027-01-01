"""Forward outcomes for report-only early-discovery observations.

No trade simulation or execution: returns are close-to-close research observations
from the first qualifying scan, grouped by EMA evidence.
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "config" / "early_discovery_outcomes.json"
INPUT_PATH = ROOT / "reports" / "early_radar_all_results.csv"
REPORT_PATH = ROOT / "reports" / "early_discovery_outcomes.json"
CSV_PATH = ROOT / "reports" / "early_discovery_outcomes.csv"
HORIZONS_HOURS = {"24h": 24, "72h": 72, "7d": 168}


def parse_bool(value):
    return value is True or str(value).strip().lower() in {"1", "true", "yes"}


def parse_float(value):
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None


def parse_time(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def update_state(state, rows, now):
    """Update active 7-day episodes and create first-seen cohort observations."""
    episodes = list(state.get("episodes", []))
    by_symbol = {}
    candidates = []
    for row in rows:
        source = str(row.get("exchange_source") or "unknown")
        symbol = str(row.get("symbol") or "")
        price = parse_float(row.get("price_last_closed_1h"))
        if not symbol or price is None or price <= 0:
            continue
        by_symbol[(source, symbol)] = price
        if parse_bool(row.get("early_discovery_watch")):
            score = parse_float(row.get("ema_alignment_score")) or 0.0
            cohort = "ema_supported" if score > 0 else "no_ema_support"
            candidates.append((source, symbol, price, cohort, score, row))

    # Refresh prices and mature the already-open episodes, even if a symbol has
    # temporarily left the discovery list.
    for episode in episodes:
        key = (episode.get("exchange_source"), episode.get("symbol"))
        current = by_symbol.get(key)
        if current is not None:
            episode["last_price"] = current
            episode["last_observed_at"] = now.isoformat()
            elapsed = (now - parse_time(episode["first_seen_at"])).total_seconds() / 3600
            for label, hours in HORIZONS_HOURS.items():
                if label not in episode["returns_pct"] and elapsed >= hours:
                    episode["returns_pct"][label] = round(
                        (current / float(episode["first_price"]) - 1) * 100, 4
                    )
                    episode["measured_at"][label] = now.isoformat()

    for source, symbol, price, cohort, score, row in candidates:
        existing = next((episode for episode in reversed(episodes)
                         if episode.get("exchange_source") == source
                         and episode.get("symbol") == symbol
                         and episode.get("cohort") == cohort
                         and (now - parse_time(episode["first_seen_at"])).total_seconds() < 7 * 86400), None)
        if existing is not None:
            continue
        episodes.append({
            "exchange_source": source,
            "symbol": symbol,
            "cohort": cohort,
            "first_seen_at": now.isoformat(),
            "first_price": price,
            "last_price": price,
            "last_observed_at": now.isoformat(),
            "ema_alignment_score": score,
            "ema_alignment_reasons": row.get("ema_alignment_reasons", ""),
            "returns_pct": {},
            "measured_at": {},
        })
    cutoff = now - timedelta(days=60)
    episodes = [episode for episode in episodes if parse_time(episode["first_seen_at"]) >= cutoff]
    return {"version": 1, "updated_at": now.isoformat(), "episodes": episodes}


def summarize(episodes):
    groups = {}
    for cohort in ("ema_supported", "no_ema_support"):
        group = [episode for episode in episodes if episode.get("cohort") == cohort]
        metrics = {}
        for label in HORIZONS_HOURS:
            values = [episode["returns_pct"][label] for episode in group
                      if label in episode.get("returns_pct", {})]
            metrics[label] = {
                "n": len(values),
                "mean_return_pct": round(sum(values) / len(values), 4) if values else None,
                "positive_rate_pct": round(100 * sum(value > 0 for value in values) / len(values), 2) if values else None,
            }
        groups[cohort] = {"episodes": len(group), "horizons": metrics}
    return groups


def main():
    now = datetime.now(timezone.utc)
    if INPUT_PATH.exists():
        with INPUT_PATH.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    else:
        rows = []
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        state = {"version": 1, "episodes": []}
    state = update_state(state, rows, now)
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {
        "generated_at": now.isoformat(),
        "method": "first-seen closed-1h price to first scan at or after each horizon; no fees, spread, slippage or trade execution model",
        "warning": "Research-only forward price observations, not realized PnL or a probability estimate. Cohorts are descriptive and require sufficient independent episodes.",
        "cohorts": summarize(state["episodes"]),
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = ["exchange_source", "symbol", "cohort", "first_seen_at", "first_price",
              "last_price", "ema_alignment_score", "ema_alignment_reasons",
              "24h_return_pct", "72h_return_pct", "7d_return_pct"]
    with CSV_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for episode in state["episodes"]:
            writer.writerow({
                "exchange_source": episode.get("exchange_source"),
                "symbol": episode.get("symbol"),
                "cohort": episode.get("cohort"),
                "first_seen_at": episode.get("first_seen_at"),
                "first_price": episode.get("first_price"),
                "last_price": episode.get("last_price"),
                "ema_alignment_score": episode.get("ema_alignment_score"),
                "ema_alignment_reasons": episode.get("ema_alignment_reasons"),
                "24h_return_pct": episode.get("returns_pct", {}).get("24h"),
                "72h_return_pct": episode.get("returns_pct", {}).get("72h"),
                "7d_return_pct": episode.get("returns_pct", {}).get("7d"),
            })
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
