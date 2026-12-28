"""Free/public CCXT spot-market adapter for Spot Radar v2 research.

No API keys, trading methods, order placement or account endpoints are used.
The adapter is read-only. Venue-specific trade-side semantics are checked before
a trade stream is labeled aggressor-side Spot CVD.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from typing import Any

import ccxt
import pandas as pd

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from spot_radar_v2_pipeline import build_research_snapshot  # noqa: E402
from spot_radar_derivatives_adapter_v2 import (  # noqa: E402
    make_derivatives_exchange, collect_derivatives_context,
)


DEFAULT_TIMEFRAMES = ("5m", "15m", "1h", "4h")


def make_exchange(exchange_id: str = "binance"):
    exchange_class = getattr(ccxt, exchange_id, None)
    if exchange_class is None:
        raise ValueError(f"unsupported CCXT exchange: {exchange_id}")
    exchange = exchange_class({
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {"defaultType": "spot"},
    })
    return exchange


def _closed_ohlcv(rows: list, timeframe_ms: int, now_ms: int | None = None) -> pd.DataFrame:
    """Normalize OHLCV and remove the current, potentially open candle."""
    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    columns = ["timestamp", "open", "high", "low", "close", "volume"]
    frame = pd.DataFrame(rows or [], columns=columns)
    if frame.empty:
        return frame
    frame["timestamp"] = pd.to_numeric(frame["timestamp"], errors="coerce")
    # A candle is closed only after its full interval has elapsed.
    frame = frame[frame["timestamp"] + int(timeframe_ms) <= now_ms]
    return frame.dropna(subset=columns).sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)


def _timeframe_ms(exchange, timeframe: str) -> int:
    seconds = exchange.parse_timeframe(timeframe)
    return int(seconds * 1000)


def _aggressor_side(trade: dict, exchange_id: str) -> str | None:
    """Return taker side only where raw venue semantics are explicit.

    Binance public trade payload: m/isBuyerMaker=True means buyer was maker,
    therefore seller was aggressor. False means buyer was aggressor.
    Other venues are accepted only when adapter explicitly exposes a documented
    aggressor-side field in raw info; generic CCXT 'side' is not assumed safe.
    """
    info = trade.get("info") or {}
    if exchange_id == "binance":
        maker = info.get("m", info.get("isBuyerMaker"))
        if maker is True or str(maker).lower() in {"true", "1"}:
            return "sell"
        if maker is False or str(maker).lower() in {"false", "0"}:
            return "buy"
    aggressor = info.get("aggressorSide", info.get("takerSide"))
    if isinstance(aggressor, str) and aggressor.lower() in {"buy", "sell"}:
        return aggressor.lower()
    return None


def normalize_trades(raw_trades: list[dict], exchange_id: str) -> pd.DataFrame | None:
    rows = []
    for trade in raw_trades or []:
        side = _aggressor_side(trade, exchange_id)
        if side is None:
            continue
        price = trade.get("price")
        amount = trade.get("amount")
        timestamp = trade.get("timestamp")
        if price is None or amount is None or timestamp is None:
            continue
        rows.append({
            "timestamp": int(timestamp),
            "price": float(price),
            "amount": float(amount),
            "side": side,
        })
    if not rows:
        return None
    return pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)


def clip_trades_to_closed_bar(trades: pd.DataFrame | None, closed_candles: pd.DataFrame,
                              timeframe_ms: int) -> pd.DataFrame | None:
    """Exclude trades after the latest fully closed candle's decision time."""
    if trades is None or trades.empty or closed_candles.empty:
        return None
    start_ms = int(closed_candles.iloc[-1]["timestamp"])
    cutoff_ms = start_ms + int(timeframe_ms)
    clipped = trades[(trades["timestamp"] >= start_ms) & (trades["timestamp"] < cutoff_ms)].copy().reset_index(drop=True)
    return clipped if not clipped.empty else None


def orderbook_metrics(book: dict, mid_price: float | None = None) -> dict:
    bids = book.get("bids") or []
    asks = book.get("asks") or []
    if not bids or not asks:
        return {"status": "unknown", "reason": "empty_orderbook"}
    best_bid = float(bids[0][0])
    best_ask = float(asks[0][0])
    if best_bid <= 0 or best_ask <= best_bid:
        return {"status": "invalid", "reason": "crossed_or_invalid_book"}
    mid = float(mid_price or ((best_bid + best_ask) / 2))
    result = {
        "status": "available",
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid_price": mid,
        "spread_bps": (best_ask - best_bid) / mid * 10000,
    }
    for band in (0.01, 0.02):
        bid_depth = sum(float(price) * float(amount) for price, amount in bids
                        if float(price) >= mid * (1 - band))
        ask_depth = sum(float(price) * float(amount) for price, amount in asks
                        if float(price) <= mid * (1 + band))
        result[f"bid_depth_{int(band*100)}pct_quote"] = bid_depth
        result[f"ask_depth_{int(band*100)}pct_quote"] = ask_depth
        total = bid_depth + ask_depth
        result[f"depth_imbalance_{int(band*100)}pct"] = (
            (bid_depth - ask_depth) / total if total > 0 else None
        )
    return result


def discover_usdt_spot_universe(exchange, min_quote_volume: float = 1_000_000,
                                limit: int = 100) -> list[dict]:
    markets = exchange.load_markets()
    tickers = exchange.fetch_tickers()
    eligible = []
    for symbol, market in markets.items():
        if not market.get("spot") or not market.get("active", True):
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
        eligible.append({
            "symbol": symbol,
            "quote_volume_24h": quote_volume,
            "last": ticker.get("last"),
            "percentage_24h": ticker.get("percentage"),
            "base": market.get("base"),
        })
    eligible.sort(key=lambda item: item["quote_volume_24h"], reverse=True)
    return eligible[:int(limit)]


def _return_over_bars(candles: pd.DataFrame | None, bars: int = 24) -> float | None:
    if candles is None or len(candles) <= bars:
        return None
    old = float(candles.iloc[-bars-1]["close"])
    new = float(candles.iloc[-1]["close"])
    return (new / old - 1.0) * 100.0 if old > 0 else None


def build_market_context(asset_candles: pd.DataFrame, timeframe: str,
                         benchmark_cache: dict | None = None) -> dict:
    """Point-in-time BTC/ETH regime and relative-strength context.

    Uses only closed bars. Sector breadth and sector membership are deliberately
    absent until a versioned point-in-time sector map exists.
    """
    benchmark_cache = benchmark_cache or {}
    btc = benchmark_cache.get(timeframe, {}).get("BTC/USDT")
    eth = benchmark_cache.get(timeframe, {}).get("ETH/USDT")
    asset_return = _return_over_bars(asset_candles, 24)
    btc_return = _return_over_bars(btc, 24) if btc is not None else None
    eth_return = _return_over_bars(eth, 24) if eth is not None else None
    relative_strength = (
        asset_return - btc_return
        if asset_return is not None and btc_return is not None else None
    )
    btc_regime = {"status": "unknown"}
    if btc is not None and len(btc) >= 200:
        close = float(btc.iloc[-1]["close"])
        ema50 = float(btc["close"].ewm(span=50, adjust=False).mean().iloc[-1])
        ema200 = float(btc["close"].ewm(span=200, adjust=False).mean().iloc[-1])
        btc_regime = {
            "status": "available",
            "close_above_ema50": close > ema50,
            "close_above_ema200": close > ema200,
            "return_24bars_pct": btc_return,
        }
    return {
        "asset_return_24bars_pct": asset_return,
        "btc_return_24bars_pct": btc_return,
        "relative_strength_vs_btc_pct": relative_strength,
        "eth_return_24bars_pct": eth_return,
        "eth_relative_strength_vs_btc_pct": (
            eth_return - btc_return
            if eth_return is not None and btc_return is not None else None
        ),
        "btc_regime": btc_regime,
        "sector_breadth": {"status": "unknown", "reason": "versioned_sector_map_not_integrated"},
    }


def build_benchmark_cache(exchange, timeframes=DEFAULT_TIMEFRAMES, limit: int = 260) -> dict:
    cache = {}
    now_ms = int(time.time() * 1000)
    for timeframe in timeframes:
        duration = _timeframe_ms(exchange, timeframe)
        cache[timeframe] = {}
        for symbol in ("BTC/USDT", "ETH/USDT"):
            try:
                raw = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
                cache[timeframe][symbol] = _closed_ohlcv(raw, duration, now_ms)
            except Exception:
                cache[timeframe][symbol] = None
    return cache


def collect_symbol_snapshot(exchange, exchange_id: str, symbol: str,
                            timeframes=DEFAULT_TIMEFRAMES, limit: int = 260,
                            trade_limit: int = 500, orderbook_limit: int = 100,
                            derivatives_exchange=None, benchmark_cache=None) -> dict:
    now_ms = int(time.time() * 1000)
    ticker = exchange.fetch_ticker(symbol)
    last = ticker.get("last")
    timeframe_results = {}
    # Fetch the recent trade sample once per symbol. It is only used for the
    # shortest timeframe and is clipped to that timeframe's last closed bar.
    shortest_duration = _timeframe_ms(exchange, timeframes[0])
    shortest_raw = exchange.fetch_ohlcv(
        symbol, timeframe=timeframes[0], limit=limit
    )
    shortest_closed = _closed_ohlcv(shortest_raw, shortest_duration, now_ms)
    raw_trades = exchange.fetch_trades(symbol, limit=trade_limit)
    normalized_trades = normalize_trades(raw_trades, exchange_id)
    normalized_trades = clip_trades_to_closed_bar(
        normalized_trades, shortest_closed, shortest_duration
    )
    try:
        book_metrics = orderbook_metrics(exchange.fetch_order_book(symbol, limit=orderbook_limit))
    except Exception as exc:
        book_metrics = {"status": "unknown", "reason": "orderbook_endpoint_error", "error_type": type(exc).__name__}
    derivatives = None
    if derivatives_exchange is not None:
        try:
            derivatives = collect_derivatives_context(derivatives_exchange, symbol)
        except Exception as exc:
            derivatives = {"status": "unknown", "reason": "adapter_error", "error_type": type(exc).__name__}
    else:
        derivatives = {"status": "not_requested", "reason": "optional_public_context_disabled"}
    observed_at_ms = int(time.time() * 1000)
    book_metrics["observed_at_ms"] = observed_at_ms
    derivatives.setdefault("observed_at_ms", observed_at_ms)

    for timeframe in timeframes:
        duration = _timeframe_ms(exchange, timeframe)
        if timeframe == timeframes[0]:
            candles = shortest_closed
        else:
            raw = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
            candles = _closed_ohlcv(raw, duration, now_ms)
        if candles.empty:
            timeframe_results[timeframe] = {
                "status": "unknown", "reason": "no_closed_candles"
            }
            continue
        # CVD is attached only to the shortest requested timeframe; the trade
        # sample is clipped to that candle's close and is not a historical series.
        trades = normalized_trades if timeframe == timeframes[0] else None
        market_context = build_market_context(candles, timeframe, benchmark_cache)
        context = {
            "decision_time_ms": observed_at_ms,
            "relative_strength_pct": market_context["relative_strength_vs_btc_pct"],
            "market_context": market_context,
            "quality": {
                "liquidity_status": "unknown",
                "data_quality_status": "valid",
                "manipulation_status": "unknown",
            },
            "orderbook": book_metrics,
            "derivatives": derivatives,
            "source": {
                "exchange": exchange_id,
                "market_type": "spot",
                "observed_at_ms": observed_at_ms,
                "as_of_ms": observed_at_ms,
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "closed_candles_only": True,
                "trade_side_semantics": (
                    "verified_aggressor_side" if trades is not None else "unavailable"
                ),
                "quote_volume_semantics": "close_times_base_volume_estimate",
                "quote_volume_is_estimated": True,
                "trade_history_semantics": "recent_exchange_sample_only",
            },
        }
        if timeframe == timeframes[0] and last is not None:
            context["last_price"] = float(last)
        snapshot = build_research_snapshot(
            candles,
            trades=trades if timeframe == timeframes[0] else None,
            context=context,
        )
        timeframe_results[timeframe] = {
            "status": "available",
            "closed_candles": int(len(candles)),
            "first_candle_ms": int(candles.iloc[0]["timestamp"]),
            "last_closed_candle_ms": int(candles.iloc[-1]["timestamp"]),
            "market_context": market_context,
            "snapshot": snapshot,
        }

    return {
        "symbol": symbol,
        "exchange": exchange_id,
        "market_type": "spot",
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "ticker": {
            "last": last,
            "quote_volume_24h": ticker.get("quoteVolume"),
            "percentage_24h": ticker.get("percentage"),
        },
        "orderbook": book_metrics,
        "derivatives": derivatives or {
            "status": "not_requested", "reason": "optional_public_context_disabled"
        },
        "timeframes": timeframe_results,
        "mode": "research_only_no_order_execution",
    }


def main():
    parser = argparse.ArgumentParser(description="Read-only Spot Radar v2 public market snapshot")
    parser.add_argument("--exchange", default="binance")
    parser.add_argument("--symbol", help="e.g. BTC/USDT; if omitted, scan top liquid USDT spot markets")
    parser.add_argument("--min-quote-volume", type=float, default=1_000_000)
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--timeframes", nargs="+", default=list(DEFAULT_TIMEFRAMES))
    parser.add_argument("--limit", type=int, default=260)
    parser.add_argument("--trades", type=int, default=500)
    parser.add_argument("--with-derivatives", action="store_true",
                        help="also query public perpetual OI/funding context; no trading")
    parser.add_argument("--output", default="reports/spot_radar_v2_public_snapshot.json")
    args = parser.parse_args()

    exchange = make_exchange(args.exchange)
    derivatives_exchange = make_derivatives_exchange() if args.with_derivatives else None
    try:
        benchmark_cache = build_benchmark_cache(exchange, args.timeframes, args.limit)
        symbols = [args.symbol] if args.symbol else [
            item["symbol"] for item in discover_usdt_spot_universe(
                exchange, args.min_quote_volume, args.top
            )
        ]
        report = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "exchange": args.exchange,
            "universe_count": len(symbols),
            "universe": symbols,
            "snapshots": [],
            "mode": "research_only_no_order_execution",
        }
        for symbol in symbols:
            try:
                report["snapshots"].append(collect_symbol_snapshot(
                    exchange, args.exchange, symbol, args.timeframes, args.limit, args.trades,
                    derivatives_exchange=derivatives_exchange,
                    benchmark_cache=benchmark_cache
                ))
            except Exception as exc:  # per-symbol failure is explicit, not a silent skip
                report["snapshots"].append({
                    "symbol": symbol, "status": "error",
                    "error_type": type(exc).__name__, "error": str(exc),
                })
        output = ROOT / args.output
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps({
            "output": str(output), "symbols": len(symbols),
            "successful": sum("timeframes" in item for item in report["snapshots"]),
            "errors": sum("error" in item for item in report["snapshots"]),
        }))
    finally:
        exchange.close()
        if derivatives_exchange is not None:
            derivatives_exchange.close()


if __name__ == "__main__":
    main()
