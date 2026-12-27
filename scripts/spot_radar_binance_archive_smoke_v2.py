"""One-off public Binance Data Vision archive smoke test.

Downloads one historical BTCUSDT 1h monthly spot archive and its SHA-256
sidecar. This is read-only, bounded, and does not touch production systems.
"""
from __future__ import annotations

import json

from spot_radar_binance_archive_downloader_v2 import download_and_audit

RECORD = {
    "key": "data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip",
    "symbol": "BTCUSDT",
    "interval": "1h",
    "archive_kind": "monthly",
    "period_label": "2024-01",
    "period_start_ms": 1704067200000,
    "period_end_exclusive_ms": 1706745600000,
}


def main() -> None:
    rows, audit, _ = download_and_audit(RECORD, max_bytes=20_000_000)
    if not rows:
        raise RuntimeError("public archive returned no valid candles")
    print(json.dumps({
        "status": "passed",
        "symbol": RECORD["symbol"],
        "interval": RECORD["interval"],
        "candles": len(rows),
        "checksum_verified": audit["checksum_verified"],
        "sha256": audit["archive_sha256"],
        "gap_count": audit["gap_count"],
        "invalid_rows": audit["invalid_rows"],
    }, indent=2))


if __name__ == "__main__":
    main()
