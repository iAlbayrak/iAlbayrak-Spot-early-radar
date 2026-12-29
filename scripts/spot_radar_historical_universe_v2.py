"""Build conservative historical Spot universe evidence from archived candles.

A timestamped candle is positive evidence of observed trading activity for that
instrument and interval. Missing candles do not prove inactivity, delisting or
non-membership. Only manually reviewed official lifecycle records can establish
a delisting effective time.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

REQUIRED = {"timestamp", "open", "high", "low", "close", "volume"}
ALLOWED_EVENTS = {"official_listing_announcement", "official_delisting_announcement"}


def validate_reviewed_lifecycle_event(event: dict) -> dict:
    required = (
        "venue", "market_id", "event_type", "published_at_ms", "effective_at_ms",
        "observed_at_ms", "reviewed_at_ms", "reviewer", "review_status",
        "source_url", "evidence",
    )
    missing = [key for key in required if event.get(key) in (None, "")]
    if missing:
        raise ValueError(f"lifecycle event missing fields: {missing}")
    if event["event_type"] not in ALLOWED_EVENTS:
        raise ValueError("unsupported lifecycle event type")
    if str(event["venue"]).lower() != "binance":
        raise ValueError("this resolver currently supports Binance only")
    parsed = urlparse(str(event["source_url"]))
    if parsed.scheme != "https" or parsed.hostname not in {"binance.com", "www.binance.com"}:
        raise ValueError("lifecycle evidence must come from the official Binance domain")
    if "/support/announcement/" not in parsed.path:
        raise ValueError("source URL must identify an official Binance announcement")
    if str(event["review_status"]).lower() != "verified":
        raise ValueError("lifecycle evidence is not marked verified")
    for key in ("published_at_ms", "effective_at_ms", "observed_at_ms", "reviewed_at_ms"):
        event[key] = int(event[key])
        if event[key] < 0:
            raise ValueError(f"{key} must be nonnegative")
    if event["observed_at_ms"] < event["published_at_ms"]:
        raise ValueError("observation cannot precede publication")
    if event["reviewed_at_ms"] < event["observed_at_ms"]:
        raise ValueError("review cannot precede observation")
    result = dict(event)
    result["venue"] = "binance"
    result["market_id"] = str(result["market_id"]).upper()
    result["identity"] = f"binance:{result['market_id']}"
    result["evidence_class"] = "manually_reviewed_official_announcement"
    return result


def load_candle_evidence(input_dir: str | Path, interval: str) -> tuple[dict, list[dict]]:
    folder = Path(input_dir)
    files = sorted(folder.glob("*.csv"))
    if not files:
        raise ValueError(f"no CSV files found in {folder}")
    evidence = {}
    audits = []
    interval_ms = {
        "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
        "4h": 14_400_000, "1d": 86_400_000,
    }[interval]
    for path in files:
        if not path.stem.endswith(f"_{interval}"):
            audits.append({"file": str(path), "status": "skipped", "reason": "different_interval"})
            continue
        frame = pd.read_csv(path)
        missing = REQUIRED - set(frame.columns)
        if missing:
            audits.append({"file": str(path), "status": "rejected", "reason": f"missing_columns:{sorted(missing)}"})
            continue
        for column in REQUIRED:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        invalid_numeric = frame[list(REQUIRED)].isna().any(axis=1)
        frame = frame.loc[~invalid_numeric].copy()
        valid_ohlc = (
            (frame["timestamp"] >= 0) & (frame["open"] > 0) &
            (frame["high"] >= frame[["open", "close", "low"]].max(axis=1)) &
            (frame["low"] <= frame[["open", "close", "high"]].min(axis=1)) &
            (frame["close"] > 0) & (frame["volume"] >= 0) &
            ((frame["timestamp"].astype("int64") % interval_ms) == 0)
        )
        invalid_ohlc = int((~valid_ohlc).sum())
        frame = frame.loc[valid_ohlc].copy()
        duplicate_count = int(frame["timestamp"].duplicated(keep="first").sum())
        frame = frame.sort_values("timestamp").drop_duplicates("timestamp")
        symbol = path.stem.rsplit("_", 1)[0].upper()
        timestamps = sorted(int(x) for x in frame["timestamp"].tolist())
        if not timestamps:
            audits.append({
                "file": str(path), "symbol": symbol, "status": "rejected",
                "reason": "no_valid_candles", "invalid_numeric_rows": int(invalid_numeric.sum()),
                "invalid_ohlc_or_alignment_rows": invalid_ohlc,
            })
            continue
        evidence.setdefault(symbol, set()).update(timestamps)
        audits.append({
            "file": str(path), "symbol": symbol, "interval": interval,
            "status": "accepted", "observed_candle_count": len(timestamps),
            "invalid_numeric_rows": int(invalid_numeric.sum()),
            "invalid_ohlc_or_alignment_rows": invalid_ohlc,
            "duplicate_timestamps_removed": duplicate_count,
            "first_observed_candle_ms": timestamps[0], "last_observed_candle_ms": timestamps[-1],
        })
    return evidence, audits


def resolve_archive_membership(symbol: str, as_of_ms: int, interval_ms: int,
                               candle_timestamps: set[int], lifecycle_events: list[dict]) -> dict:
    identity = f"binance:{symbol.upper()}"
    matching = [e for e in lifecycle_events if e.get("identity") == identity]
    delistings = [e for e in matching if e["event_type"] == "official_delisting_announcement"]
    effective_delistings = [e for e in delistings if int(e["effective_at_ms"]) <= int(as_of_ms)]
    if effective_delistings:
        latest = max(effective_delistings, key=lambda x: int(x["effective_at_ms"]))
        return {
            "status": "not_member_after_verified_delisting",
            "identity": identity,
            "as_of_ms": int(as_of_ms),
            "effective_at_ms": int(latest["effective_at_ms"]),
            "evidence_url": latest["source_url"],
        }
    observed = int(as_of_ms) in candle_timestamps
    if observed:
        return {
            "status": "active_observed_candle",
            "identity": identity,
            "as_of_ms": int(as_of_ms),
            "evidence": "checksum_verified_archive_candle_timestamp",
        }
    return {
        "status": "unknown",
        "identity": identity,
        "as_of_ms": int(as_of_ms),
        "reason": "no_candle_at_exact_decision_time_and_no_verified_delisting_rule",
    }


def build_universe_evidence(input_dir: str | Path, interval: str,
                            lifecycle_path: str | Path | None = None) -> dict:
    interval_ms_map = {
        "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
        "4h": 14_400_000, "1d": 86_400_000,
    }
    if interval not in interval_ms_map:
        raise ValueError("unsupported interval")
    evidence, audits = load_candle_evidence(input_dir, interval)
    lifecycle = []
    if lifecycle_path:
        for line in Path(lifecycle_path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                lifecycle.append(validate_reviewed_lifecycle_event(json.loads(line)))
    summaries = []
    for symbol, timestamps in sorted(evidence.items()):
        summaries.append({
            "identity": f"binance:{symbol}",
            "symbol": symbol,
            "interval": interval,
            "observed_candle_count": len(timestamps),
            "first_observed_candle_ms": min(timestamps),
            "last_observed_candle_ms": max(timestamps),
            "verified_delisting_event_count": sum(
                e["identity"] == f"binance:{symbol}" and e["event_type"] == "official_delisting_announcement"
                for e in lifecycle
            ),
            "membership_semantics": "positive candle evidence only; absence remains unknown",
        })
    return {
        "schema_version": "1.0.0",
        "collector": "spot_radar_historical_universe_evidence_v2",
        "venue": "binance_spot",
        "interval": interval,
        "symbol_count_with_observed_candles": len(summaries),
        "symbols": summaries,
        "lifecycle_events": lifecycle,
        "file_audits": audits,
        "limitations": [
            "A candle is positive evidence of observed market activity at that timestamp only.",
            "No candle at a timestamp is not evidence of delisting or non-membership.",
            "Delisting is recognized only from manually reviewed official Binance announcement records.",
            "First and last archive candles are not exact listing/delisting effective times.",
            "This evidence registry does not fabricate full historical active-universe snapshots.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build conservative historical Binance Spot universe evidence")
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--interval", required=True, choices=["5m", "15m", "1h", "4h", "1d"])
    parser.add_argument("--lifecycle-jsonl")
    parser.add_argument("--output", default="reports/spot_radar_v2_historical_universe_evidence.json")
    args = parser.parse_args()
    result = build_universe_evidence(args.input_dir, args.interval, args.lifecycle_jsonl)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "symbols_with_observed_candles": result["symbol_count_with_observed_candles"],
        "verified_lifecycle_events": len(result["lifecycle_events"]),
        "warning": "This is positive activity evidence, not a complete historical membership reconstruction.",
    }, indent=2))


if __name__ == "__main__":
    main()
