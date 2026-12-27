"""Index Binance public Data Vision spot kline archives (research-only).

The archive index proves that a dated OHLCV file is publicly listed. It does
NOT prove historical exchange membership, a delisting date, or complete
coverage for every instrument. Never infer delisting from archive absence.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

BASE_URL = "https://data.binance.vision/"
ARCHIVE_ROOT = "data/spot"
ALLOWED_MARKET = "spot"
ALLOWED_KINDS = {"daily", "monthly"}
ALLOWED_DATA_TYPES = {"klines"}
USER_AGENT = "SpotRadarResearch/2.0"


def _request_page(url: str, timeout: int = 30) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse_list_objects_xml(payload: bytes) -> dict:
    """Parse one S3 ListObjectsV2 page, retaining opaque continuation token."""
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        sample = payload[:800].decode("utf-8", errors="replace")
        raise ValueError(f"archive listing returned malformed XML: {sample}") from exc
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    contents = []
    for item in root.findall("s3:Contents", ns):
        key = item.findtext("s3:Key", default="", namespaces=ns)
        size_text = item.findtext("s3:Size", default="0", namespaces=ns)
        modified = item.findtext("s3:LastModified", default="", namespaces=ns)
        if key:
            contents.append({
                "key": key,
                "size_bytes": int(size_text or 0),
                "last_modified": modified or None,
            })
    return {
        "keys": contents,
        "is_truncated": root.findtext("s3:IsTruncated", default="false", namespaces=ns).lower() == "true",
        "next_continuation_token": root.findtext("s3:NextContinuationToken", default="", namespaces=ns) or None,
    }


def parse_kline_archive_key(key: str) -> dict | None:
    """Accept only dated Binance spot kline ZIP object keys."""
    parts = key.split("/")
    # data/spot/{daily|monthly}/klines/{symbol}/{interval}/{symbol}-{interval}-{date}.zip
    if len(parts) != 7 or parts[0] != "data" or parts[1] != ALLOWED_MARKET:
        return None
    kind, data_type, symbol, interval, filename = parts[2:]
    if kind not in ALLOWED_KINDS or data_type not in ALLOWED_DATA_TYPES:
        return None
    if not symbol or not interval or not filename.endswith(".zip"):
        return None
    filename_stem = filename[:-4]
    expected_prefix = f"{symbol}-{interval}-"
    if not filename_stem.startswith(expected_prefix):
        return None
    date_part = filename_stem[len(expected_prefix):]
    try:
        if kind == "monthly":
            parsed = datetime.strptime(date_part, "%Y-%m").replace(tzinfo=timezone.utc)
            period_start = int(parsed.timestamp() * 1000)
            # month end is represented as a boundary, not inferred file coverage
            if parsed.month == 12:
                next_month = parsed.replace(year=parsed.year + 1, month=1)
            else:
                next_month = parsed.replace(month=parsed.month + 1)
            period_end = int(next_month.timestamp() * 1000)
        else:
            parsed = datetime.strptime(date_part, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            period_start = int(parsed.timestamp() * 1000)
            period_end = period_start + 86_400_000
    except ValueError:
        return None
    return {
        "market": ALLOWED_MARKET,
        "archive_kind": kind,
        "data_type": data_type,
        "symbol": symbol,
        "interval": interval,
        "period_label": date_part,
        "period_start_ms": period_start,
        "period_end_exclusive_ms": period_end,
        "key": key,
    }


def build_archive_index(objects: list[dict], observed_at_ms: int) -> dict:
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    invalid_keys = []
    total_bytes = 0
    for obj in objects:
        object_key = str(obj.get("key", ""))
        # S3 listings also include checksum sidecars and optional folder markers.
        if object_key.endswith(".zip.CHECKSUM") or object_key.endswith("/"):
            continue
        parsed = parse_kline_archive_key(object_key)
        if parsed is None:
            invalid_keys.append(object_key)
            continue
        parsed["size_bytes"] = int(obj.get("size_bytes") or 0)
        parsed["last_modified"] = obj.get("last_modified")
        total_bytes += parsed["size_bytes"]
        grouped[(parsed["symbol"], parsed["interval"])].append(parsed)

    series = []
    for (symbol, interval), records in sorted(grouped.items()):
        records.sort(key=lambda row: (row["period_start_ms"], row["archive_kind"]))
        monthly = [row for row in records if row["archive_kind"] == "monthly"]
        daily = [row for row in records if row["archive_kind"] == "daily"]
        series.append({
            "venue": "binance",
            "market_type": "spot",
            "symbol": symbol,
            "interval": interval,
            "monthly_file_count": len(monthly),
            "daily_file_count": len(daily),
            "first_archived_period_ms": min(row["period_start_ms"] for row in records),
            "last_archived_period_end_exclusive_ms": max(row["period_end_exclusive_ms"] for row in records),
            "archive_object_count": len(records),
            "objects": records,
            "historical_membership_status": "unknown",
            "delisting_status": "unknown",
            "coverage_semantics": "dated public kline archive objects only; not proof of listing or delisting",
        })

    return {
        "schema_version": "1.0.0",
        "collector": "spot_radar_binance_archive_index_v2",
        "source": BASE_URL,
        "observed_at_ms": int(observed_at_ms),
        "observed_at_utc": datetime.fromtimestamp(observed_at_ms / 1000, tz=timezone.utc).isoformat(),
        "market": "binance_spot",
        "archive_object_count": sum(len(rows) for rows in grouped.values()),
        "symbol_interval_series_count": len(series),
        "symbol_count": len({row["symbol"] for row in series}),
        "total_listed_object_bytes": total_bytes,
        "series": series,
        "invalid_or_unrecognized_keys": invalid_keys,
        "limitations": [
            "Archive presence proves only that a dated file is listed in this public archive.",
            "Archive absence does not prove a market was never listed or was delisted.",
            "Archive file dates are not authoritative listing/delisting effective timestamps.",
            "Daily and monthly objects may overlap; do not count both as independent observations.",
            "ZIP objects must be downloaded, checksum-validated and candle-audited before replay.",
            "This index does not establish historical quote volume, tradability, or point-in-time universe membership.",
        ],
    }


def list_archive_objects(
    prefix: str,
    fetch_page: Callable[[str], bytes] = _request_page,
    max_pages: int = 100000,
) -> tuple[list[dict], dict]:
    """Paginate the public bucket index; fail closed on truncated pages without tokens."""
    if not prefix.startswith(ARCHIVE_ROOT + "/"):
        raise ValueError("prefix must remain inside Binance spot archive root")
    objects: list[dict] = []
    token = None
    pages = 0
    while pages < max_pages:
        params = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if token:
            params["continuation-token"] = token
        url = BASE_URL + "?" + urllib.parse.urlencode(params)
        page = parse_list_objects_xml(fetch_page(url))
        pages += 1
        objects.extend(page["keys"])
        if not page["is_truncated"]:
            return objects, {"pages_fetched": pages, "complete": True, "termination": "end_of_listing"}
        next_token = page["next_continuation_token"]
        if not next_token or next_token == token:
            return objects, {"pages_fetched": pages, "complete": False, "termination": "missing_or_repeated_continuation_token"}
        token = next_token
    return objects, {"pages_fetched": pages, "complete": False, "termination": "max_pages_reached"}


def collect_archive_index(kinds: list[str], intervals: list[str], observed_at_ms: int | None = None,
                          fetch_page: Callable[[str], bytes] = _request_page) -> dict:
    observed = int(observed_at_ms if observed_at_ms is not None else time.time() * 1000)
    all_objects = []
    page_audits = []
    for kind in kinds:
        if kind not in ALLOWED_KINDS:
            raise ValueError(f"unsupported archive kind: {kind}")
        if not intervals or any(not interval or "/" in interval for interval in intervals):
            raise ValueError("invalid interval list")
        prefix = f"{ARCHIVE_ROOT}/{kind}/klines/"
        # List each archive family once; filter intervals locally to avoid repeated bucket scans.
        objects, audit = list_archive_objects(prefix, fetch_page=fetch_page)
        selected_by_interval = {interval: [] for interval in intervals}
        for obj in objects:
            parsed = parse_kline_archive_key(obj["key"])
            if parsed and parsed["archive_kind"] == kind and parsed["interval"] in selected_by_interval:
                selected_by_interval[parsed["interval"]].append(obj)
        all_objects.extend(obj for rows in selected_by_interval.values() for obj in rows)
        page_audits.append({"prefix": prefix, "requested_intervals": list(intervals), **audit,
                            "matching_objects_by_interval": {key: len(value) for key, value in selected_by_interval.items()}})
    # Remove duplicate keys if the same broad prefix was requested for multiple intervals.
    unique = {obj["key"]: obj for obj in all_objects}
    index = build_archive_index(list(unique.values()), observed)
    index["listing_audit"] = page_audits
    index["listing_complete"] = all(row["complete"] for row in page_audits)
    if not index["listing_complete"]:
        index["limitations"].append("At least one bucket listing was incomplete; archive coverage is partial.")
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description="Index public Binance spot kline archive objects")
    parser.add_argument("--kinds", nargs="+", choices=sorted(ALLOWED_KINDS), default=["monthly"])
    parser.add_argument("--intervals", nargs="+", default=["1h"])
    parser.add_argument("--output", default="reports/spot_radar_v2_binance_archive_index.json")
    args = parser.parse_args()
    result = collect_archive_index(args.kinds, args.intervals)
    output = Path(__file__).resolve().parents[1] / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "symbol_count": result["symbol_count"],
        "series_count": result["symbol_interval_series_count"],
        "objects": result["archive_object_count"],
        "listing_complete": result["listing_complete"],
        "warning": "Archive coverage is not historical exchange membership or delisting proof.",
    }, indent=2))


if __name__ == "__main__":
    main()
