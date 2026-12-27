"""Build an explicit Binance Data Vision archive manifest without bucket listing.

Uses only documented public file URL structure. It does not enumerate or query
the underlying S3 bucket. Candidate keys are unverified until the downloader
fetches the archive and its official SHA-256 sidecar.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = "https://data.binance.vision/"
ALLOWED_KINDS = {"daily", "monthly"}
INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
    "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
    "12h": 43_200_000, "1d": 86_400_000, "3d": 259_200_000,
    "1w": 604_800_000, "1mo": 2_592_000_000,
}


def parse_utc_ms(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _month_labels(start: datetime, end: datetime) -> list[tuple[str, int, int]]:
    cursor = datetime(start.year, start.month, 1, tzinfo=timezone.utc)
    labels = []
    while cursor < end:
        if cursor.month == 12:
            nxt = cursor.replace(year=cursor.year + 1, month=1)
        else:
            nxt = cursor.replace(month=cursor.month + 1)
        labels.append((cursor.strftime("%Y-%m"), int(cursor.timestamp() * 1000), int(nxt.timestamp() * 1000)))
        cursor = nxt
    return labels


def _day_labels(start: datetime, end: datetime) -> list[tuple[str, int, int]]:
    from datetime import timedelta
    cursor = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    labels = []
    while cursor < end:
        nxt = cursor + timedelta(days=1)
        labels.append((cursor.strftime("%Y-%m-%d"), int(cursor.timestamp() * 1000), int(nxt.timestamp() * 1000)))
        cursor = nxt
    return labels


def build_explicit_archive_manifest(symbols: list[str], intervals: list[str],
                                    start_ms: int, end_ms: int,
                                    archive_kind: str = "monthly") -> dict:
    if archive_kind not in ALLOWED_KINDS:
        raise ValueError("archive_kind must be daily or monthly")
    if start_ms < 0 or end_ms <= start_ms:
        raise ValueError("invalid start/end range")
    if not symbols or not intervals:
        raise ValueError("at least one exact symbol and interval are required")
    clean_symbols = sorted({str(s).strip().upper() for s in symbols if str(s).strip()})
    if len(clean_symbols) != len(symbols):
        raise ValueError("symbols must be nonempty and unique after normalization")
    if any(not s.isalnum() for s in clean_symbols):
        raise ValueError("symbols may contain only letters and digits")
    if any(interval not in INTERVAL_MS for interval in intervals):
        raise ValueError("unsupported interval")
    if len(set(intervals)) != len(intervals):
        raise ValueError("intervals must be unique")

    start = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
    end = datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc)
    periods = _month_labels(start, end) if archive_kind == "monthly" else _day_labels(start, end)
    series = []
    candidate_count = 0
    for symbol in clean_symbols:
        for interval in intervals:
            objects = []
            for label, period_start, period_end in periods:
                if period_end <= start_ms or period_start >= end_ms:
                    continue
                if archive_kind == "monthly":
                    filename = f"{symbol}-{interval}-{label}.zip"
                else:
                    filename = f"{symbol}-{interval}-{label}.zip"
                key = f"data/spot/{archive_kind}/klines/{symbol}/{interval}/{filename}"
                objects.append({
                    "venue": "binance", "market_type": "spot",
                    "symbol": symbol, "interval": interval,
                    "archive_kind": archive_kind, "period_label": label,
                    "period_start_ms": period_start,
                    "period_end_exclusive_ms": period_end,
                    "key": key, "download_url": BASE_URL + key,
                    "archive_status": "candidate_unverified",
                })
            candidate_count += len(objects)
            series.append({
                "venue": "binance", "market_type": "spot",
                "symbol": symbol, "interval": interval,
                "archive_object_count": len(objects), "objects": objects,
                "historical_membership_status": "unknown",
                "delisting_status": "unknown",
            })
    return {
        "schema_version": "1.1.0",
        "collector": "spot_radar_binance_explicit_archive_manifest_v2",
        "source": BASE_URL,
        "listing_method": "explicit_documented_file_url_construction_no_bucket_listing",
        "observed_at_ms": int(datetime.now(timezone.utc).timestamp() * 1000),
        "market": "binance_spot",
        "archive_kind": archive_kind,
        "requested_symbols": clean_symbols,
        "requested_intervals": intervals,
        "requested_start_ms": start_ms,
        "requested_end_exclusive_ms": end_ms,
        "candidate_archive_count": candidate_count,
        "verified_archive_count": 0,
        "series": series,
        "limitations": [
            "Candidate file keys are not proof that the archive objects exist.",
            "Use the documented data.binance.vision download URLs and verify each official .CHECKSUM sidecar.",
            "No underlying S3 bucket listing or unsupported listing endpoint is used.",
            "Archive presence/candles are positive activity evidence only; absence is not proof of delisting.",
            "Historical exchange membership and effective lifecycle dates require separate evidence.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build explicit Binance Data Vision archive download manifest")
    parser.add_argument("--symbols", required=True, help="Comma-separated exact Binance symbols")
    parser.add_argument("--intervals", nargs="+", default=["1h"])
    parser.add_argument("--start", required=True, help="Inclusive ISO-8601 UTC start")
    parser.add_argument("--end", required=True, help="Exclusive ISO-8601 UTC end")
    parser.add_argument("--kind", choices=sorted(ALLOWED_KINDS), default="monthly")
    parser.add_argument("--output", default="reports/spot_radar_v2_binance_explicit_archive_manifest.json")
    args = parser.parse_args()
    result = build_explicit_archive_manifest(
        [x.strip() for x in args.symbols.split(",") if x.strip()],
        args.intervals, parse_utc_ms(args.start), parse_utc_ms(args.end), args.kind,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output), "symbols": len(result["requested_symbols"]),
        "series": len(result["series"]),
        "candidate_archives": result["candidate_archive_count"],
        "warning": "Candidates remain unverified until downloaded and checksum-verified.",
    }, indent=2))


if __name__ == "__main__":
    main()
