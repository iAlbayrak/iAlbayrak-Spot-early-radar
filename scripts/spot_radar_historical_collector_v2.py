"""Public historical OHLCV collector for Spot Radar v2 research.

Captures dated active-universe snapshots and paginates public OHLCV history.
A current snapshot is NOT a historical/delisted universe reconstruction.
No credentials, private endpoints, trading, scheduling or Telegram integration.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]


def timeframe_ms(exchange: Any, timeframe: str) -> int:
    seconds = int(exchange.parse_timeframe(timeframe))
    if seconds <= 0:
        raise ValueError("timeframe must resolve to a positive duration")
    return seconds * 1000


def discover_active_universe(
    exchange: Any,
    as_of_ms: int | None = None,
    min_quote_volume: float = 0,
    limit: int | None = None,
) -> dict:
    """Return a timestamped snapshot of currently active USDT spot markets."""
    as_of_ms = int(as_of_ms if as_of_ms is not None else time.time() * 1000)
    markets = exchange.load_markets()
    tickers = exchange.fetch_tickers()
    entries = []
    for symbol, market in markets.items():
        if market.get("spot") is not True or market.get("active") is not True:
            continue
        if market.get("quote") != "USDT" or market.get("settle"):
            continue
        ticker = tickers.get(symbol) or {}
        quote_volume = ticker.get("quoteVolume")
        try:
            quote_volume = float(quote_volume)
        except (TypeError, ValueError):
            continue
        if quote_volume < float(min_quote_volume):
            continue
        entries.append({
            "symbol": symbol,
            "venue_market_id": market.get("id"),
            "base": market.get("base"),
            "quote": market.get("quote"),
            "active_at_snapshot": bool(market.get("active", True)),
            "quote_volume_24h": quote_volume,
            "last_price": ticker.get("last"),
            "snapshot_as_of_ms": as_of_ms,
        })
    entries.sort(key=lambda row: row["quote_volume_24h"], reverse=True)
    if limit is not None:
        entries = entries[:max(0, int(limit))]
    return {
        "schema_version": "1.0.0",
        "venue": getattr(exchange, "id", "unknown"),
        "market_type": "spot",
        "quote_asset": "USDT",
        "snapshot_as_of_ms": as_of_ms,
        "snapshot_as_of_utc": datetime.fromtimestamp(as_of_ms / 1000, tz=timezone.utc).isoformat(),
        "universe_semantics": "markets observed active at collection time; not historical membership",
        "min_quote_volume_24h": float(min_quote_volume),
        "symbol_count": len(entries),
        "symbols": entries,
    }


def fetch_ohlcv_history(
    exchange: Any,
    symbol: str,
    timeframe: str,
    start_ms: int,
    end_ms: int,
    limit: int = 1000,
    max_pages: int = 10000,
    now_ms: int | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Fetch closed candles in [start_ms, end_ms), with safe pagination and audit."""
    interval = timeframe_ms(exchange, timeframe)
    start_ms, end_ms = int(start_ms), int(end_ms)
    if start_ms < 0 or end_ms <= start_ms:
        raise ValueError("invalid start/end range")
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    if max_pages < 1:
        raise ValueError("max_pages must be positive")

    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    effective_end = min(end_ms, now_ms)
    cursor = start_ms
    rows_by_timestamp = {}
    pages = 0
    errors = []
    duplicate_count = 0
    termination = "end_reached"

    while cursor < effective_end and pages < max_pages:
        try:
            batch = exchange.fetch_ohlcv(
                symbol, timeframe=timeframe, since=cursor, limit=limit
            ) or []
        except Exception as exc:
            errors.append({"page": pages + 1, "since_ms": cursor, "error": str(exc)})
            termination = "fetch_error"
            break
        pages += 1
        if not batch:
            termination = "empty_page"
            break

        page_timestamps = []
        for row in batch:
            if not row or len(row) < 6:
                continue
            try:
                ts = int(row[0])
                candle = [ts] + [float(value) for value in row[1:6]]
                page_timestamps.append(ts)
            except (TypeError, ValueError, OverflowError):
                continue
            if ts < start_ms or ts >= effective_end:
                continue
            # Exclude any candle whose full interval has not elapsed.
            if ts + interval > now_ms or ts + interval > effective_end:
                continue
            if ts in rows_by_timestamp:
                duplicate_count += 1
            rows_by_timestamp[ts] = candle

        max_ts = max(page_timestamps) if page_timestamps else None
        if max_ts is None:
            termination = "invalid_page"
            break
        next_cursor = max_ts + interval
        if next_cursor <= cursor:
            termination = "pagination_stalled"
            break
        cursor = next_cursor

    if pages >= max_pages and cursor < effective_end:
        termination = "max_pages_reached"

    rows = [rows_by_timestamp[key] for key in sorted(rows_by_timestamp)]
    frame = pd.DataFrame(rows, columns=REQUIRED_COLUMNS)
    timestamps = frame["timestamp"].astype("int64").tolist() if not frame.empty else []
    gaps = []
    for previous, current in zip(timestamps, timestamps[1:]):
        missing = (current - previous) // interval - 1
        if missing > 0:
            gaps.append({"after_timestamp": previous, "before_timestamp": current, "missing_candles": int(missing)})
    audit = {
        "symbol": symbol,
        "timeframe": timeframe,
        "requested_start_ms": start_ms,
        "requested_end_ms": end_ms,
        "effective_end_ms": effective_end,
        "pages_fetched": pages,
        "candle_count": len(frame),
        "duplicate_timestamps_collapsed": duplicate_count,
        "gap_count": len(gaps),
        "missing_candle_count": sum(g["missing_candles"] for g in gaps),
        "gaps": gaps,
        "errors": errors,
        "termination": termination,
        "complete_to_requested_end": termination == "end_reached" and effective_end == end_ms,
        "historical_delisted_coverage": False,
    }
    return frame, audit


def parse_utc_ms(value: str) -> int:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect public Binance spot OHLCV for research")
    parser.add_argument("--start", required=True, help="ISO-8601 UTC start, e.g. 2024-01-01T00:00:00Z")
    parser.add_argument("--end", required=True, help="ISO-8601 UTC end (exclusive)")
    parser.add_argument("--symbols", help="Comma-separated exact CCXT symbols; otherwise discover active USDT universe")
    parser.add_argument("--timeframes", nargs="+", default=["1h"])
    parser.add_argument("--top", type=int, default=100)
    parser.add_argument("--min-quote-volume", type=float, default=1_000_000)
    parser.add_argument("--output-dir", default="data/spot_radar_v2_history")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()

    exchange = ccxt.binance({"enableRateLimit": True, "timeout": 20000, "options": {"defaultType": "spot"}})
    exchange.load_markets()
    start_ms, end_ms = parse_utc_ms(args.start), parse_utc_ms(args.end)
    if args.symbols:
        symbols = [item.strip() for item in args.symbols.split(",") if item.strip()]
        universe = {
            "venue": "binance", "market_type": "spot", "snapshot_as_of_ms": int(time.time() * 1000),
            "universe_semantics": "explicit user-supplied symbols; not historical membership",
            "symbol_count": len(symbols), "symbols": [{"symbol": symbol} for symbol in symbols],
        }
    else:
        universe = discover_active_universe(
            exchange, min_quote_volume=args.min_quote_volume, limit=args.top
        )
        symbols = [item["symbol"] for item in universe["symbols"]]

    output_dir = ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (output_dir / f"universe_{stamp}.json").write_text(
        json.dumps(universe, indent=2), encoding="utf-8"
    )
    reports = []
    for symbol in symbols:
        for timeframe in args.timeframes:
            frame, audit = fetch_ohlcv_history(
                exchange, symbol, timeframe, start_ms, end_ms, limit=args.limit
            )
            safe_symbol = symbol.replace("/", "_").replace(":", "_")
            path = output_dir / f"{safe_symbol}_{timeframe}_{stamp}.csv"
            frame.to_csv(path, index=False)
            audit["csv_path"] = str(path.relative_to(ROOT))
            reports.append(audit)
    manifest = {
        "schema_version": "1.0.0",
        "collector": "spot_radar_historical_collector_v2",
        "venue": "binance",
        "mode": "research_only_no_order_execution",
        "universe_snapshot": universe,
        "requested_range": {"start_ms": start_ms, "end_ms_exclusive": end_ms},
        "reports": reports,
        "limitations": [
            "Universe snapshot records current collection-time membership only.",
            "Delisted assets are not reconstructed by this collector.",
            "OHLCV does not include historical trades, order-book events, liquidations or tokenomics.",
            "Missing candles are reported, not silently interpolated.",
        ],
    }
    manifest_path = output_dir / f"manifest_{stamp}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({"manifest": str(manifest_path.relative_to(ROOT)), "symbols": len(symbols), "series": len(reports)}))


if __name__ == "__main__":
    main()
