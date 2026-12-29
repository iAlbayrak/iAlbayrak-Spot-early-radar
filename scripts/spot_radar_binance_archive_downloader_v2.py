"""Download and audit selected Binance Data Vision spot kline ZIPs.

Research-only. Downloads require the archive's published SHA-256 CHECKSUM file.
No keys, trading, scheduling, Telegram or production integration.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

BASE_URL = "https://data.binance.vision/"
USER_AGENT = "SpotRadarResearch/2.0"
KLINE_COLUMNS = [
    "open_time", "open", "high", "low", "close", "volume",
    "close_time", "quote_volume", "trade_count",
    "taker_buy_base_volume", "taker_buy_quote_volume", "ignore",
]
OUTPUT_COLUMNS = [
    "timestamp", "open", "high", "low", "close", "volume",
    "quote_volume", "trade_count", "taker_buy_base_volume",
    "taker_buy_quote_volume",
]
INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
    "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
    "12h": 43_200_000, "1d": 86_400_000, "3d": 259_200_000,
    "1w": 604_800_000,
}


def _http_get(url: str, timeout: int = 45, max_bytes: int = 250_000_000) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        declared = response.headers.get("Content-Length")
        if declared and int(declared) > max_bytes:
            raise ValueError(f"download exceeds configured byte limit: {declared}")
        payload = response.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise ValueError("download exceeds configured byte limit")
    return payload


def object_url(key: str) -> str:
    if not key.startswith("data/spot/") or ".." in key.split("/"):
        raise ValueError("only normalized Binance spot archive keys are allowed")
    return BASE_URL + urllib.parse.quote(key, safe="/")


def parse_checksum(payload: bytes, expected_filename: str | None = None) -> str:
    text = payload.decode("ascii", errors="strict").strip()
    match = re.fullmatch(r"([0-9a-fA-F]{64})(?:\s+\*?([^\s]+))?", text)
    if not match:
        raise ValueError("checksum file must contain one SHA-256 digest and optional filename")
    filename = match.group(2)
    if expected_filename and filename and filename != expected_filename:
        raise ValueError("checksum filename does not match requested archive")
    return match.group(1).lower()


def verify_sha256(payload: bytes, checksum_payload: bytes, expected_filename: str | None = None) -> str:
    expected = parse_checksum(checksum_payload, expected_filename)
    actual = hashlib.sha256(payload).hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch: expected {expected}, got {actual}")
    return actual


def read_kline_zip(payload: bytes, symbol: str, interval: str, period_start_ms: int,
                   period_end_ms: int) -> tuple[list[dict], dict]:
    if interval not in INTERVAL_MS:
        raise ValueError(f"unsupported interval: {interval}")
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if len(csv_names) != 1:
                raise ValueError(f"expected exactly one CSV in ZIP, found {len(csv_names)}")
            raw = archive.read(csv_names[0])
    except zipfile.BadZipFile as exc:
        raise ValueError("download is not a valid ZIP archive") from exc

    rows = []
    invalid_rows = 0
    duplicate_timestamps = 0
    seen = set()
    millisecond_rows = 0
    microsecond_rows = 0
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
    for row in reader:
        if not row:
            continue
        if len(row) < 12:
            invalid_rows += 1
            continue
        try:
            ts_raw = int(row[0])
            close_time_raw = int(row[6])
            # Binance Spot public archives use microsecond timestamps for
            # newer data. Normalize to the repository's millisecond contract.
            if ts_raw >= 100_000_000_000_000:
                # Open times are exact candle boundaries; close times may be
                # the final microsecond of the interval (e.g. ...999), so floor
                # the close timestamp instead of requiring exact alignment.
                if ts_raw % 1000:
                    invalid_rows += 1
                    continue
                ts = ts_raw // 1000
                close_time = close_time_raw // 1000
                microsecond_rows += 1
            else:
                ts = ts_raw
                close_time = close_time_raw
                millisecond_rows += 1
            values = [float(row[i]) for i in (1, 2, 3, 4, 5, 7, 9, 10)]
            trade_count = int(float(row[8]))
            o, h, low, close, volume, quote_volume, taker_base, taker_quote = values
            if ts < period_start_ms or ts >= period_end_ms:
                invalid_rows += 1
                continue
            if min(o, h, low, close) <= 0 or volume < 0 or quote_volume < 0 or trade_count < 0:
                invalid_rows += 1
                continue
            if h < max(o, close, low) or low > min(o, close, h):
                invalid_rows += 1
                continue
            if close_time < ts or close_time >= ts + INTERVAL_MS[interval]:
                invalid_rows += 1
                continue
            if ts in seen:
                duplicate_timestamps += 1
                continue
            seen.add(ts)
            rows.append({
                "timestamp": ts, "open": o, "high": h, "low": low, "close": close,
                "volume": volume, "quote_volume": quote_volume, "trade_count": trade_count,
                "taker_buy_base_volume": taker_base, "taker_buy_quote_volume": taker_quote,
            })
        except (ValueError, TypeError, OverflowError):
            invalid_rows += 1

    rows.sort(key=lambda x: x["timestamp"])
    step = INTERVAL_MS[interval]
    gaps = []
    for previous, current in zip(rows, rows[1:]):
        delta = current["timestamp"] - previous["timestamp"]
        if delta != step:
            gaps.append({
                "after_timestamp": previous["timestamp"],
                "before_timestamp": current["timestamp"],
                "missing_candles": max(0, delta // step - 1) if delta > step and delta % step == 0 else None,
                "irregular_delta_ms": delta if delta <= 0 or delta % step else None,
            })
    audit = {
        "symbol": symbol, "interval": interval, "candle_count": len(rows),
        "invalid_rows": invalid_rows, "duplicate_timestamps": duplicate_timestamps,
        "gap_count": len(gaps),
        "missing_candle_count": sum(x["missing_candles"] or 0 for x in gaps),
        "gaps": gaps,
        "first_timestamp_ms": rows[0]["timestamp"] if rows else None,
        "last_timestamp_ms": rows[-1]["timestamp"] if rows else None,
        "schema": "binance_spot_12_column_kline",
        "timestamp_unit": (
            "mixed_ms_and_us_normalized_to_ms" if millisecond_rows and microsecond_rows
            else "microseconds_normalized_to_milliseconds" if microsecond_rows
            else "milliseconds"
        ),
        "millisecond_timestamp_rows": millisecond_rows,
        "microsecond_timestamp_rows": microsecond_rows,
    }
    return rows, audit


def select_archive_objects(index: dict, symbols: list[str] | None = None,
                           intervals: list[str] | None = None,
                           start_ms: int | None = None, end_ms: int | None = None,
                           archive_kind: str = "monthly") -> list[dict]:
    selected_symbols = set(symbols or [])
    selected_intervals = set(intervals or [])
    chosen = []
    for series in index.get("series", []):
        if selected_symbols and series.get("symbol") not in selected_symbols:
            continue
        if selected_intervals and series.get("interval") not in selected_intervals:
            continue
        records = [x for x in series.get("objects", []) if x.get("archive_kind") == archive_kind]
        for record in records:
            if start_ms is not None and record["period_end_exclusive_ms"] <= start_ms:
                continue
            if end_ms is not None and record["period_start_ms"] >= end_ms:
                continue
            chosen.append(record)
    return sorted(chosen, key=lambda x: (x["symbol"], x["interval"], x["period_start_ms"]))


def download_and_audit(record: dict, fetch: Callable[[str], bytes] = _http_get,
                       max_bytes: int = 250_000_000) -> tuple[list[dict], dict, bytes]:
    key = str(record["key"])
    filename = f"{record['symbol']}-{record['interval']}-{record['period_label']}.zip"
    archive = fetch(object_url(key))
    if len(archive) > max_bytes:
        raise ValueError("archive exceeds configured byte limit")
    checksum_payload = fetch(object_url(key + ".CHECKSUM"))
    digest = verify_sha256(archive, checksum_payload, filename)
    rows, audit = read_kline_zip(
        archive, str(record["symbol"]), str(record["interval"]),
        int(record["period_start_ms"]), int(record["period_end_exclusive_ms"]),
    )
    audit.update({
        "archive_key": key, "archive_sha256": digest,
        "archive_bytes": len(archive), "checksum_verified": True,
        "archive_kind": record["archive_kind"],
    })
    if not rows:
        raise ValueError(
            "archive checksum passed but contained zero valid candles; "
            f"invalid_rows={audit['invalid_rows']}, "
            f"timestamp_unit={audit['timestamp_unit']}"
        )
    return rows, audit, archive


def collect(index: dict, output_dir: str | Path, symbols: list[str] | None = None,
            intervals: list[str] | None = None, start_ms: int | None = None,
            end_ms: int | None = None, archive_kind: str = "monthly",
            fetch: Callable[[str], bytes] = _http_get, max_bytes: int = 250_000_000) -> dict:
    records = select_archive_objects(index, symbols, intervals, start_ms, end_ms, archive_kind)
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    grouped: dict[tuple[str, str], list[dict]] = {}
    audits, failures = [], []
    for record in records:
        try:
            rows, audit, _ = download_and_audit(record, fetch=fetch, max_bytes=max_bytes)
            grouped.setdefault((record["symbol"], record["interval"]), []).extend(rows)
            audits.append(audit)
        except Exception as exc:
            failures.append({"archive_key": record.get("key"), "error": str(exc)})

    series_reports = []
    for (symbol, interval), rows in sorted(grouped.items()):
        by_ts = {}
        for row in rows:
            by_ts.setdefault(row["timestamp"], row)
        ordered = [by_ts[ts] for ts in sorted(by_ts)]
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", symbol)
        path = root / f"{safe}_{interval}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
            writer.writeheader()
            writer.writerows(ordered)
        series_reports.append({
            "symbol": symbol, "interval": interval, "candle_count": len(ordered),
            "duplicate_timestamps_across_archives": len(rows) - len(ordered),
            "csv_path": str(path), "first_timestamp_ms": ordered[0]["timestamp"] if ordered else None,
            "last_timestamp_ms": ordered[-1]["timestamp"] if ordered else None,
        })

    manifest = {
        "schema_version": "1.0.0",
        "collector": "spot_radar_binance_archive_downloader_v2",
        "mode": "research_only_no_order_execution",
        "archive_kind": archive_kind,
        "requested_symbols": symbols, "requested_intervals": intervals,
        "requested_start_ms": start_ms, "requested_end_exclusive_ms": end_ms,
        "selected_archive_count": len(records), "verified_archive_count": len(audits),
        "failed_archive_count": len(failures),
        "checksum_policy": "required_sha256_sidecar",
        "archive_audits": audits, "series": series_reports, "failures": failures,
        "limitations": [
            "Only successfully checksum-verified archives are used.",
            "Archive files do not prove historical exchange membership or delisting.",
            "Overlapping daily/monthly files must not be treated as independent; select one archive kind per run.",
            "OHLCV replay still needs point-in-time membership and quote-volume liquidity evidence.",
        ],
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _date_ms(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download and checksum-audit Binance spot kline archives")
    parser.add_argument("--index", required=True)
    parser.add_argument("--output-dir", default="data/spot_radar_v2_binance_archive")
    parser.add_argument("--symbols", help="Comma-separated exact Binance symbols")
    parser.add_argument("--intervals", nargs="+", default=["1h"])
    parser.add_argument("--start", help="Inclusive ISO-8601 UTC date/time")
    parser.add_argument("--end", help="Exclusive ISO-8601 UTC date/time")
    parser.add_argument("--kind", choices=["daily", "monthly"], default="monthly")
    parser.add_argument("--max-file-mb", type=int, default=250)
    args = parser.parse_args()
    index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()] if args.symbols else None
    result = collect(
        index, args.output_dir, symbols, args.intervals,
        _date_ms(args.start) if args.start else None,
        _date_ms(args.end) if args.end else None,
        args.kind, max_bytes=args.max_file_mb * 1_000_000,
    )
    print(json.dumps({
        "manifest": str(Path(args.output_dir) / "manifest.json"),
        "selected_archives": result["selected_archive_count"],
        "verified_archives": result["verified_archive_count"],
        "failed_archives": result["failed_archive_count"],
        "series": len(result["series"]),
    }, indent=2))


if __name__ == "__main__":
    main()
