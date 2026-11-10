"""Liquidity/spread classification plus stratified OHLCV history sampling.

This is a research-quality screen, not a buy signal. It retains low-liquidity
assets in the discovery universe but flags them for caution. No orders,
credentials, or Telegram messages are used.
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt

from market_universe import is_non_crypto_wrapped_symbol

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "settings.json"
RULES_PATH = ROOT / "config" / "quality_rules.json"
REPORT_DIR = ROOT / "reports"


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def classify_volume(volume: float | None, rules: dict[str, Any]) -> str:
    if volume is None or not math.isfinite(volume) or volume < 0:
        return "unknown_volume"
    if volume >= rules["liquid_min"]:
        return "liquid"
    if volume >= rules["watch_min"]:
        return "watch"
    if volume >= rules["thin_min"]:
        return "thin"
    return "very_thin"


def classify_spread(spread: float | None, rules: dict[str, Any]) -> str:
    if spread is None or not math.isfinite(spread):
        return "unknown_spread"
    if spread <= rules["good_max"]:
        return "good"
    if spread <= rules["acceptable_max"]:
        return "acceptable"
    if spread <= rules["wide_max"]:
        return "wide"
    return "very_wide"


def select_stratified_sample(rows: list[dict[str, Any]], size: int) -> list[dict[str, Any]]:
    """Pick top-ranked assets plus deterministic samples across the full rank range."""
    if not rows or size <= 0:
        return []
    ordered = sorted(
        rows,
        key=lambda r: r["quote_volume_24h_usdt"] if r["quote_volume_24h_usdt"] is not None else -1,
        reverse=True,
    )
    if len(ordered) <= size:
        return ordered
    # Evenly spaced ranks avoid testing only the largest coins. Always include
    # the highest-volume assets, then spread remaining slots over the universe.
    top_count = min(max(1, size // 3), len(ordered))
    indexes = set(range(top_count))
    remaining = size - len(indexes)
    if remaining > 0:
        for j in range(remaining):
            idx = round(top_count + j * (len(ordered) - 1 - top_count) / max(1, remaining - 1))
            indexes.add(min(len(ordered) - 1, idx))
    # Resolve any rounding duplicates by filling from the end of the universe.
    if len(indexes) < size:
        for idx in range(len(ordered) - 1, -1, -1):
            indexes.add(idx)
            if len(indexes) >= size:
                break
    return [ordered[i] for i in sorted(indexes)[:size]]


def main() -> int:
    config = read_json(CONFIG_PATH)
    quality = read_json(RULES_PATH)
    primary_exchange_id = config["exchange"]
    fallback_exchange_id = config.get("fallback_exchange")

    def make_exchange(exchange_id: str):
        exchange_class = getattr(ccxt, exchange_id)
        return exchange_class({
            "enableRateLimit": True,
            "timeout": 30000,
            "options": {"defaultType": "spot"},
        })

    active_exchange_id = primary_exchange_id
    exchange = make_exchange(active_exchange_id)
    errors: list[dict[str, str]] = []
    market_rows: list[dict[str, Any]] = []
    history_rows: list[dict[str, Any]] = []

    try:
        try:
            markets = exchange.load_markets()
        except Exception as exc:
            if not fallback_exchange_id or fallback_exchange_id == active_exchange_id:
                raise
            print(f"PRIMARY_EXCHANGE_ERROR={type(exc).__name__}: {exc}")
            try:
                exchange.close()
            except Exception:
                pass
            active_exchange_id = fallback_exchange_id
            exchange = make_exchange(active_exchange_id)
            markets = exchange.load_markets()
            print(f"FALLBACK_EXCHANGE_ACTIVE={active_exchange_id}")

        eligible = {
            symbol: market for symbol, market in markets.items()
            if market.get("spot")
            and market.get("active", True)
            and symbol.endswith(f"/{config['quote_currency']}")
            and market.get("base") not in {
                "USDT", "USDC", "FDUSD", "TUSD", "DAI", "USDE", "USDD", "BUSD", "USD1"
            }
            and not str(market.get("base", "")).upper().endswith(
                ("UP", "DOWN", "3L", "3S", "5L", "5S", "BULL", "BEAR")
            )
            and not is_non_crypto_wrapped_symbol(symbol, market)
        }
        print(f"ACTIVE_EXCHANGE={active_exchange_id}")
        print(f"ELIGIBLE_SPOT_PAIRS={len(eligible)}")

        try:
            tickers = exchange.fetch_tickers(list(eligible.keys()))
        except Exception as exc:
            if active_exchange_id != primary_exchange_id or not fallback_exchange_id:
                raise
            print(f"PRIMARY_EXCHANGE_ERROR={type(exc).__name__}: {exc}")
            try:
                exchange.close()
            except Exception:
                pass
            active_exchange_id = fallback_exchange_id
            exchange = make_exchange(active_exchange_id)
            markets = exchange.load_markets()
            eligible = {
                symbol: market for symbol, market in markets.items()
                if market.get("spot")
                and market.get("active", True)
                and symbol.endswith(f"/{config['quote_currency']}")
                and market.get("base") not in {
                    "USDT", "USDC", "FDUSD", "TUSD", "DAI", "USDE", "USDD", "BUSD", "USD1"
                }
                and not str(market.get("base", "")).upper().endswith(
                    ("UP", "DOWN", "3L", "3S", "5L", "5S", "BULL", "BEAR")
                )
                and not is_non_crypto_wrapped_symbol(symbol, market)
            }
            tickers = exchange.fetch_tickers(list(eligible.keys()))
            print(f"FALLBACK_EXCHANGE_ACTIVE={active_exchange_id}")
            print(f"ACTIVE_EXCHANGE={active_exchange_id}")
            print(f"ELIGIBLE_SPOT_PAIRS={len(eligible)}")

        volume_rules = quality["quote_volume_usdt"]
        spread_rules = quality["spread_percent"]

        for symbol, market in eligible.items():
            ticker = tickers.get(symbol) or {}
            last = ticker.get("last")
            quote_volume = ticker.get("quoteVolume")
            base_volume = ticker.get("baseVolume")
            volume_source = "exchange_quote_volume"
            if quote_volume is None and last is not None and base_volume is not None:
                quote_volume = float(last) * float(base_volume)
                volume_source = "estimated_base_volume_x_last"
            if quote_volume is not None:
                quote_volume = float(quote_volume)

            bid, ask = ticker.get("bid"), ticker.get("ask")
            spread = None
            if bid is not None and ask is not None:
                bid, ask = float(bid), float(ask)
                if bid > 0 and ask >= bid:
                    spread = (ask - bid) / ((ask + bid) / 2) * 100

            vol_class = classify_volume(quote_volume, volume_rules)
            spread_class = classify_spread(spread, spread_rules)
            if vol_class == "unknown_volume" or spread_class == "unknown_spread":
                overall = "needs_data_review"
            elif vol_class == "very_thin" or spread_class == "very_wide":
                overall = "high_execution_risk"
            elif vol_class == "thin" or spread_class == "wide":
                overall = "caution"
            elif vol_class == "watch" or spread_class == "acceptable":
                overall = "watchlist"
            else:
                overall = "liquidity_ok_for_research"

            market_rows.append({
                "symbol": symbol,
                "base": market.get("base"),
                "quote": market.get("quote"),
                "last": float(last) if last is not None else None,
                "quote_volume_24h_usdt": quote_volume,
                "volume_source": volume_source if quote_volume is not None else "unavailable",
                "spread_percent": spread,
                "volume_class": vol_class,
                "spread_class": spread_class,
                "quality_class": overall,
                "market_active": market.get("active", True),
                "ticker_timestamp_utc": (
                    datetime.fromtimestamp(ticker["timestamp"] / 1000, tz=timezone.utc).isoformat()
                    if ticker.get("timestamp") else None
                ),
            })

        market_rows.sort(
            key=lambda r: r["quote_volume_24h_usdt"] if r["quote_volume_24h_usdt"] is not None else -1,
            reverse=True,
        )
        for rank, row in enumerate(market_rows, 1):
            row["liquidity_rank"] = rank

        skip_history = os.getenv("SPOT_QUALITY_SKIP_HISTORY", "0").strip().lower() in {"1", "true", "yes"}
        sample = [] if skip_history else select_stratified_sample(
            market_rows, int(quality.get("ohlcv_sample_size", 60))
        )
        limit = int(quality.get("ohlcv_limit", 200))
        timeframes = quality.get("timeframes", ["1h", "4h", "1d"])
        history_rules = quality["history_requirements_closed_candles"]

        print(f"OHLCV_SAMPLE_SYMBOLS={len(sample)}")
        for idx, row in enumerate(sample, 1):
            symbol = row["symbol"]
            record: dict[str, Any] = {
                "symbol": symbol,
                "liquidity_rank": row["liquidity_rank"],
                "volume_class": row["volume_class"],
                "spread_class": row["spread_class"],
                "timeframes": {},
            }
            for timeframe in timeframes:
                try:
                    candles = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
                    now_ms = exchange.milliseconds()
                    tf_ms = exchange.parse_timeframe(timeframe) * 1000
                    closed = [
                        candle for candle in candles
                        if int(candle[0]) + tf_ms <= now_ms
                    ]
                    if closed:
                        last_closed = closed[-1]
                        last_closed_open = datetime.fromtimestamp(
                            last_closed[0] / 1000, tz=timezone.utc
                        ).isoformat()
                    else:
                        last_closed_open = None
                    count = len(closed)
                    required = int(history_rules.get(timeframe, 0))
                    if count >= required:
                        history_class = "history_ready"
                    elif count >= max(30, required // 2):
                        history_class = "developing_history"
                    else:
                        history_class = "insufficient_history"

                    record["timeframes"][timeframe] = {
                        "rows_received": len(candles),
                        "closed_candles": count,
                        "required_closed_candles": required,
                        "history_class": history_class,
                        "last_closed_candle_open_utc": last_closed_open,
                    }
                except Exception as exc:
                    err = f"{type(exc).__name__}: {exc}"
                    record["timeframes"][timeframe] = {"error": err}
                    errors.append({"symbol": symbol, "timeframe": timeframe, "error": err})
            history_rows.append(record)
            if idx % 10 == 0 or idx == len(sample):
                print(f"HISTORY_CHECK_PROGRESS={idx}/{len(sample)}")

    except Exception as exc:
        errors.append({"symbol": "*", "timeframe": "*", "error": f"{type(exc).__name__}: {exc}"})
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        close = getattr(exchange, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for row in market_rows:
        counts[row["quality_class"]] = counts.get(row["quality_class"], 0) + 1

    report = {
        "project": config["project_name"],
        "exchange": active_exchange_id,
        "primary_exchange": primary_exchange_id,
        "fallback_exchange": fallback_exchange_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "eligible_pairs": len(market_rows),
        "quality_class_counts": counts,
        "thresholds": quality,
        "important_note": "Liquidity and spread are quality/risk filters, not bullish signals. Non-crypto tokenized securities and commodity wrappers are excluded before ranking. OHLCV history is checked only for the stratified sample; live scheduled runs may skip this expensive optional sample.",
        "ohlcv_history_sample_skipped": os.getenv("SPOT_QUALITY_SKIP_HISTORY", "0").strip().lower() in {"1", "true", "yes"},
        "markets": market_rows,
        "ohlcv_history_sample": history_rows,
        "errors": errors,
    }
    (REPORT_DIR / "spot_quality_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (REPORT_DIR / "spot_quality_universe.csv").open("w", newline="", encoding="utf-8") as handle:
        fields = [
            "liquidity_rank", "symbol", "base", "quote", "last",
            "quote_volume_24h_usdt", "volume_source", "spread_percent",
            "volume_class", "spread_class", "quality_class", "market_active",
            "ticker_timestamp_utc"
        ]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="raise")
        writer.writeheader()
        writer.writerows(market_rows)

    print("QUALITY_CLASS_COUNTS=" + json.dumps(counts, sort_keys=True))
    print(f"OHLCV_HISTORY_SYMBOLS_CHECKED={len(history_rows)}")
    print(f"ERROR_COUNT={len(errors)}")
    print("REPORTS=reports/spot_quality_report.json,reports/spot_quality_universe.csv")
    return 1 if not market_rows else 0


if __name__ == "__main__":
    raise SystemExit(main())
