"""All-active-market Binance Spot scanner for Spot Radar v2 (read-only).

Every active Binance Spot pair is included regardless of quote asset or volume.
The broad pass uses closed OHLCV; expensive trades/L2 are fetched only for
research candidates. A current universe is not a historical/delisted universe.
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
from spot_radar_v2_pipeline import build_research_snapshot
from spot_radar_exchange_adapter_v2 import (
    _closed_ohlcv, _timeframe_ms, build_market_context, build_benchmark_cache,
    clip_trades_to_closed_bar, normalize_trades, orderbook_metrics,
)

DEFAULT_TIMEFRAMES = ("5m", "15m", "1h", "4h")


def active_spot_market(market: dict) -> bool:
    if market.get("spot") is not True or market.get("active") is False:
        return False
    info = market.get("info") or {}
    if info.get("status") not in (None, "TRADING"):
        return False
    if info.get("isSpotTradingAllowed") is False or str(info.get("isSpotTradingAllowed")).lower() == "false":
        return False
    return bool(market.get("base") and market.get("quote") and not market.get("settle"))


def _float(value):
    try:
        result = float(value)
        return result if pd.notna(result) and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None


def discover_all_spot_pairs(exchange, tickers=None, as_of_ms=None) -> dict:
    """Discover all active Spot pairs; deliberately no USDT, volume or top-N filter."""
    as_of_ms = int(as_of_ms if as_of_ms is not None else time.time() * 1000)
    markets = exchange.load_markets()
    tickers = tickers if tickers is not None else exchange.fetch_tickers()
    symbols = []
    for symbol, market in markets.items():
        if not active_spot_market(market):
            continue
        ticker = tickers.get(symbol) or {}
        base_volume, quote_volume, last = (
            _float(ticker.get("baseVolume")),
            _float(ticker.get("quoteVolume")),
            _float(ticker.get("last")),
        )
        estimated = False
        if quote_volume is None and base_volume is not None and last is not None:
            quote_volume, estimated = base_volume * last, True
        symbols.append({
            "symbol": symbol, "venue_symbol": market.get("id"),
            "base_asset": market["base"], "quote_asset": market["quote"],
            "quote_volume_24h_native": quote_volume,
            "quote_volume_estimated": estimated, "base_volume_24h": base_volume,
            "last_price": last, "change_24h_pct": _float(ticker.get("percentage")),
            "snapshot_as_of_ms": as_of_ms,
        })
    symbols.sort(key=lambda row: row["symbol"])
    return {
        "schema_version": "1.0.0", "venue": "binance", "market_type": "spot",
        "universe_policy": "all_active_spot_pairs_all_quote_assets_no_volume_cutoff",
        "snapshot_as_of_ms": as_of_ms,
        "snapshot_as_of_utc": datetime.fromtimestamp(as_of_ms / 1000, timezone.utc).isoformat(),
        "market_count": len(symbols),
        "distinct_base_asset_count": len({row["base_asset"] for row in symbols}),
        "quote_assets": sorted({row["quote_asset"] for row in symbols}),
        "symbols": symbols,
        "historical_membership": "unknown_from_current_snapshot",
    }


def _fetch_ohlcv(exchange, symbol, timeframe, limit):
    # CCXT enableRateLimit is on; retry transient public API failures.
    for attempt in range(5):
        try:
            return exchange.fetch_ohlcv(symbol, timeframe, None, limit)
        except (ccxt.RateLimitExceeded, ccxt.NetworkError, ccxt.RequestTimeout):
            if attempt == 4:
                raise
            time.sleep(min(2 ** attempt, 16))


def _make_snapshot(exchange, symbol, timeframe, limit, benchmarks, now_ms,
                   trade_limit=500, include_trade_flow=False):
    duration = _timeframe_ms(exchange, timeframe)
    candles = _closed_ohlcv(_fetch_ohlcv(exchange, symbol, timeframe, limit), duration, now_ms)
    if len(candles) < 260:
        return {"status": "insufficient_history", "closed_candles": len(candles)}
    market_context = build_market_context(candles, timeframe, benchmarks)
    observed = int(time.time() * 1000)
    trades, trade_status, trade_count = None, "not_requested", 0
    if include_trade_flow:
        try:
            raw_trades = exchange.fetch_trades(symbol, None, trade_limit)
            trades = normalize_trades(raw_trades, "binance")
            trades = clip_trades_to_closed_bar(trades, candles, duration)
            trade_status = "available" if trades is not None and not trades.empty else "empty_sample"
            trade_count = 0 if trades is None else len(trades)
        except Exception as exc:
            trade_status = f"error:{type(exc).__name__}"
    snapshot = build_research_snapshot(candles, trades=trades, context={
        "relative_strength_pct": market_context.get("relative_strength_vs_btc_pct"),
        "market_context": {**market_context, "observed_at_ms": observed},
        "quality": {"liquidity_status": "unknown", "data_quality_status": "valid",
                    "manipulation_status": "unknown"},
        "decision_time_ms": observed,
        "source": {"exchange": "binance", "market_type": "spot",
                   "observed_at_ms": observed, "as_of_ms": observed,
                   "closed_candles_only": True, "historical_pit_eligible": False},
    })
    return {
        "status": "available", "closed_candles": len(candles),
        "last_closed_candle_ms": int(candles.iloc[-1]["timestamp"]),
        "trade_sample_status": trade_status, "trade_sample_count": trade_count,
        "market_context": market_context, "snapshot": snapshot,
    }


def _deep_context(exchange, symbol, book_limit):
    """Fetch one candidate-only order-book snapshot; trade flow was sampled in broad pass."""
    try:
        book = orderbook_metrics(exchange.fetch_order_book(symbol, book_limit))
        observed = int(time.time() * 1000)
        book["observed_at_ms"] = observed
        return {
            "status": book.get("status", "unknown"),
            "orderbook": book,
            "observed_at_ms": observed,
            "limitations": ["one L2 snapshot is not cancellation/fill history"],
        }
    except Exception as exc:
        return {"status": "error", "error_type": type(exc).__name__, "error": str(exc)}


def scan_all_spot(exchange, timeframes=DEFAULT_TIMEFRAMES, candle_limit=300,
                  deep_candidate_limit=100, trades_limit=500, book_limit=100,
                  max_symbols=None, output_dir="reports/spot_radar_full_universe"):
    """Scan all active pairs; deep_candidate_limit never limits universe coverage.

    deep_candidate_limit=-1 enriches all candidates; 0 skips the expensive deep pass.
    max_symbols is an explicit development-only override and is unset by default.
    """
    now_ms = int(time.time() * 1000)
    tickers = exchange.fetch_tickers()
    universe = discover_all_spot_pairs(exchange, tickers, now_ms)
    markets = universe["symbols"] if max_symbols is None else universe["symbols"][:max(0, max_symbols)]
    benchmarks = build_benchmark_cache(exchange, timeframes, max(candle_limit, 260))
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (output / f"universe_{run_id}.json").write_text(json.dumps(universe, indent=2), encoding="utf-8")

    results, candidates, errors = [], [], []
    for index, market in enumerate(markets, 1):
        per_tf = {}
        for timeframe in timeframes:
            try:
                per_tf[timeframe] = _make_snapshot(
                    exchange, market["symbol"], timeframe, candle_limit, benchmarks, now_ms,
                    trades_limit, include_trade_flow=(timeframe == timeframes[0])
                )
            except Exception as exc:
                per_tf[timeframe] = {"status": "error", "error_type": type(exc).__name__,
                                     "error": str(exc)}
        engines = sorted({
            engine for item in per_tf.values() if item.get("status") == "available"
            for engine in item["snapshot"]["discovery"]["candidate_engines"]
        })
        row = {
            **market, "timeframes": per_tf, "candidate_engines": engines,
            "has_research_candidate": bool(engines), "deep_context": {"status": "not_selected"},
            "mode": "research_only_no_order_execution",
        }
        results.append(row)
        if engines:
            candidates.append(row)
        if any(item.get("status") == "error" for item in per_tf.values()):
            errors.append(market["symbol"])
        if index % 50 == 0:
            print(json.dumps({"scanned": index, "total": len(markets),
                              "candidates": len(candidates), "errors": len(errors)}), flush=True)

    if deep_candidate_limit == -1:
        selected = candidates
    elif deep_candidate_limit <= 0:
        selected = []
    else:
        selected = sorted(candidates, key=lambda row: (-len(row["candidate_engines"]), row["symbol"]))[:deep_candidate_limit]
    for row in selected:
        row["deep_context"] = _deep_context(
            exchange, row["symbol"], book_limit
        )

    jsonl = output / f"scan_{run_id}.jsonl"
    with jsonl.open("w", encoding="utf-8") as handle:
        for row in results:
            handle.write(json.dumps(row, separators=(",", ":"), default=str) + "\n")
    summary = {
        "schema_version": "1.0.0", "run_id": run_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "venue": "binance", "market_type": "spot",
        "universe_policy": universe["universe_policy"],
        "universe_markets": universe["market_count"],
        "distinct_base_assets": universe["distinct_base_asset_count"],
        "markets_scanned": len(results), "markets_with_candidates": len(candidates),
        "markets_with_any_available_timeframe": sum(
            any(item.get("status") == "available" for item in row["timeframes"].values())
            for row in results
        ),
        "full_requested_timeframe_coverage": sum(
            all(row["timeframes"].get(tf, {}).get("status") == "available" for tf in timeframes)
            for row in results
        ),
        "timeframe_coverage": {
            tf: {
                "available": sum(row["timeframes"].get(tf, {}).get("status") == "available" for row in results),
                "insufficient_history": sum(row["timeframes"].get(tf, {}).get("status") == "insufficient_history" for row in results),
                "errors": sum(row["timeframes"].get(tf, {}).get("status") == "error" for row in results),
                "coverage_pct": round(
                    100.0 * sum(row["timeframes"].get(tf, {}).get("status") == "available" for row in results) / len(results),
                    3,
                ) if results else None,
            } for tf in timeframes
        },
        "deep_enriched_candidates": len(selected), "market_scan_errors": len(errors),
        "error_symbols": errors, "timeframes": list(timeframes),
        "candidate_engine_counts": {
            engine: sum(engine in row["candidate_engines"] for row in results)
            for engine in ("volume_anomaly", "early_accumulation", "structural_reversal",
                           "breakout_preparation", "momentum_ignition")
        },
        "trade_flow_symbols_attempted": sum(
            any("trade_sample_status" in item for item in row["timeframes"].values())
            for row in results
        ),
        "trade_flow_samples_available": sum(
            item.get("trade_sample_status") == "available"
            for row in results for item in row["timeframes"].values()
        ),
        "deep_candidate_limit": deep_candidate_limit, "probability": None,
        "historical_pit_eligible": False,
        "limitations": [
            "current active universe only; delisted/history requires separate point-in-time archive",
            "all quote assets included; quote volumes are native and not cross-quote comparable",
            "CCXT OHLCV quote volume is not exchange-reported quote volume",
            "recent trade samples are attempted for every symbol on the shortest timeframe but are not historical microstructure",
            "unconfigured on-chain, social, unlock and catalyst sources remain unknown",
            "no orders, Telegram, scheduler or live service is started",
        ],
        "artifacts": {"universe": str(output / f"universe_{run_id}.json"),
                      "scan_jsonl": str(jsonl)},
        "mode": "research_only_no_order_execution",
    }
    (output / f"summary_{run_id}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description="Read-only full Binance Spot universe scan")
    parser.add_argument("--timeframes", nargs="+", default=list(DEFAULT_TIMEFRAMES))
    parser.add_argument("--candle-limit", type=int, default=300)
    parser.add_argument("--deep-candidate-limit", type=int, default=100,
                        help="-1=order-book snapshot for all candidates, 0=off; does not filter universe")
    parser.add_argument("--trades-limit", type=int, default=500)
    parser.add_argument("--book-limit", type=int, default=100)
    parser.add_argument("--max-symbols", type=int, default=None,
                        help="development-only cap; omit to scan all active Spot pairs")
    parser.add_argument("--output-dir", default="reports/spot_radar_full_universe")
    args = parser.parse_args()
    if args.candle_limit < 260 or args.candle_limit > 1000:
        parser.error("--candle-limit must be between 260 and 1000")
    exchange = ccxt.binance({"enableRateLimit": True, "timeout": 30000,
                             "options": {"defaultType": "spot"}})
    try:
        print(json.dumps(scan_all_spot(
            exchange, args.timeframes, args.candle_limit, args.deep_candidate_limit,
            args.trades_limit, args.book_limit, args.max_symbols, args.output_dir,
        ), indent=2))
    finally:
        exchange.close()


if __name__ == "__main__":
    main()
