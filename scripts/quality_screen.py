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
    # Use an ordered list so the runner can continue even when an exchange blocks
    # GitHub-hosted IP ranges. The primary remains Binance when reachable.
    configured_fallback = config.get("fallback_exchange")
    exchange_candidates = [primary_exchange_id]
    for exchange_id in [configured_fallback, "okx", "kucoin", "gateio"]:
        if exchange_id and exchange_id not in exchange_candidates:
            exchange_candidates.append(exchange_id)

    def make_exchange(exchange_id: str, public_endpoint: str | None = None):
        exchange_class = getattr(ccxt, exchange_id)
        exchange = exchange_class({
            "enableRateLimit": True,
            "timeout": 30000,
            "options": {"defaultType": "spot"},
        })
        if public_endpoint:
            # Public-market-data endpoints only; no trading/private API routing is changed.
            exchange.urls["api"]["public"] = public_endpoint
        return exchange

    def candidate_connections(exchange_id: str):
        if exchange_id != "binance":
            return [(exchange_id, None)]
        endpoints = config.get("binance_public_endpoints") or ["https://api.binance.com/api/v3"]
        return [(exchange_id, endpoint) for endpoint in endpoints]

    errors: list[dict[str, str]] = []
    market_rows: list[dict[str, Any]] = []
    history_rows: list[dict[str, Any]] = []
    exchange = None
    active_exchange_id = None
    eligible = {}
    tickers = {}

    try:
        last_exc = None
        for candidate in exchange_candidates:
            candidate_success = False
            for candidate_id, public_endpoint in candidate_connections(candidate):
                candidate_exchange = None
                try:
                    if public_endpoint:
                        print(f"BINANCE_ENDPOINT_TRY={public_endpoint}")
                    candidate_exchange = make_exchange(candidate_id, public_endpoint)
                    candidate_markets = candidate_exchange.load_markets()
                    candidate_eligible = {
                        symbol: market for symbol, market in candidate_markets.items()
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
                    candidate_tickers = candidate_exchange.fetch_tickers(list(candidate_eligible.keys()))
                    exchange = candidate_exchange
                    active_exchange_id = candidate
                    eligible = candidate_eligible
                    tickers = candidate_tickers
                    if public_endpoint:
                        print(f"BINANCE_ENDPOINT_ACTIVE={public_endpoint}")
                    if candidate != primary_exchange_id:
                        print(f"FALLBACK_EXCHANGE_ACTIVE={candidate}")
                    print(f"ACTIVE_EXCHANGE={candidate}")
                    print(f"ELIGIBLE_SPOT_PAIRS={len(eligible)}")
                    candidate_success = True
                    break
                except Exception as exc:
                    last_exc = exc
                    endpoint_label = public_endpoint or candidate
                    print(f"EXCHANGE_ENDPOINT_UNAVAILABLE={candidate}:{endpoint_label}:{type(exc).__name__}: {exc}")
                    if candidate_exchange is not None:
                        try:
                            candidate_exchange.close()
                        except Exception:
                            pass
            if candidate_success:
                break
        if exchange is None:
            raise RuntimeError(f"All configured exchange sources failed: {last_exc}")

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
                quality_class = "unknown"
            elif vol_class == "low" or spread_class == "wide":
                quality_class = "weak"
            else:
                quality_class = "usable"
            market_rows.append({
                "symbol": symbol,
                "quote_volume_24h_usdt": quote_volume,
                "spread_pct": spread,
                "volume_class": vol_class,
                "spread_class": spread_class,
                "quality_class": quality_class,
            })

        market_rows.sort(
            key=lambda row: row["quote_volume_24h_usdt"] if row["quote_volume_24h_usdt"] is not None else -1,
            reverse=True,
        )
        # The live workflow deliberately skips optional history sampling here;
        # the full radar scan performs the OHLCV work. Do not require optional
        # history-selection helpers when this lightweight preflight is skipped.
        if os.environ.get("SPOT_QUALITY_SKIP_HISTORY") != "1":
            history_sample = select_history_sample(market_rows, quality)
            for row in history_sample:
                try:
                    frame = pd.DataFrame(
                        exchange.fetch_ohlcv(row["symbol"], timeframe="1h", limit=80),
                        columns=["ts", "open", "high", "low", "close", "volume"],
                    )
                    history_rows.append({"symbol": row["symbol"], "rows": len(frame)})
                except Exception as exc:
                    errors.append({"symbol": row["symbol"], "error": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:
        errors.append({"symbol": "*", "error": f"{type(exc).__name__}: {exc}"})
        print(f"FATAL: {errors[-1]['error']}", file=sys.stderr)
    finally:
        if exchange is not None:
            try:
                exchange.close()
            except Exception:
                pass

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "project": config["project_name"],
        "exchange": active_exchange_id or primary_exchange_id,
        "primary_exchange": primary_exchange_id,
        "fallback_exchange": configured_fallback,
        "quote_currency": config["quote_currency"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "eligible_pair_count": len(market_rows),
        "market_rows": market_rows,
        "history_rows": history_rows,
        "errors": errors,
    }
    (REPORT_DIR / "spot_quality_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    fieldnames = ["symbol", "quote_volume_24h_usdt", "spread_pct", "volume_class", "spread_class", "quality_class"]
    with (REPORT_DIR / "spot_quality_universe.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(market_rows)
    class_counts = {k: sum(row["quality_class"] == k for row in market_rows)
                    for k in sorted(set(row["quality_class"] for row in market_rows))}
    print(f"QUALITY_CLASS_COUNTS={class_counts}")
    print(f"OHLCV_HISTORY_SYMBOLS_CHECKED={len(history_rows)}")
    print(f"ERROR_COUNT={len(errors)}")
    print("REPORTS=reports/spot_quality_report.json,reports/spot_quality_universe.csv")
    return 1 if errors or not market_rows else 0

if __name__ == "__main__":
    raise SystemExit(main())
