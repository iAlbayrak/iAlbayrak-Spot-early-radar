"""Build a read-only crypto-only spot USDT universe snapshot.

Binance is primary and the configured secondary exchange is used only on a
primary-access failure. 24h quote volume prioritizes data collection but never
creates a bullish signal; chart/candle structure remains the radar's core logic.
No credentials, orders, or Telegram messages are used.
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt

from market_universe import is_non_crypto_wrapped_symbol

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "settings.json"
REPORT_DIR = ROOT / "reports"
LEVERAGED_SUFFIXES = ("UP", "DOWN", "3L", "3S", "5L", "5S", "BULL", "BEAR")
STABLE_BASES = {
    "USDT", "USDC", "FDUSD", "TUSD", "DAI", "USDE", "USDD", "BUSD", "USD1"
}


def main() -> int:
    config: dict[str, Any] = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    primary_exchange_id = config["exchange"]
    fallback_exchange_id = config.get("fallback_exchange")
    def make_exchange(exchange_id: str):
        return getattr(ccxt, exchange_id)({
            "enableRateLimit": True,
            "timeout": 30000,
            "options": {"defaultType": "spot"},
        })
    active_exchange_id = primary_exchange_id
    exchange = make_exchange(active_exchange_id)
    errors: list[str] = []
    rows_out: list[dict[str, Any]] = []

    try:
        try:
            markets = exchange.load_markets()
        except Exception as exc:
            if not fallback_exchange_id:
                raise
            print(f"PRIMARY_EXCHANGE_ERROR={type(exc).__name__}: {exc}")
            try:
                close = getattr(exchange, "close", None)
                if callable(close):
                    close()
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
            and market.get("base") not in STABLE_BASES
            and not str(market.get("base", "")).upper().endswith(LEVERAGED_SUFFIXES)
            and not is_non_crypto_wrapped_symbol(symbol, market)
        }
        print(f"ACTIVE_SPOT_PAIRS_BEFORE_FILTERS={sum(1 for m in markets.values() if m.get('spot') and m.get('active', True) and str(m.get('symbol','')).endswith('/'+config['quote_currency']))}")
        print(f"ELIGIBLE_PAIRS_AFTER_BASIC_FILTERS={len(eligible)}")

        # Bulk ticker retrieval is required for a complete universe snapshot. Do not
        # silently mislabel a partial response as the full market universe.
        tickers = exchange.fetch_tickers(list(eligible.keys()))
        for symbol, market in eligible.items():
            ticker = tickers.get(symbol) or {}
            last = ticker.get("last")
            base_volume = ticker.get("baseVolume")
            quote_volume = ticker.get("quoteVolume")
            if quote_volume is None and last is not None and base_volume is not None:
                quote_volume = float(last) * float(base_volume)
                quote_volume_source = "estimated_base_volume_x_last"
            else:
                quote_volume_source = "exchange_quote_volume" if quote_volume is not None else "unavailable"

            bid, ask = ticker.get("bid"), ticker.get("ask")
            spread_pct = None
            if bid is not None and ask is not None and float(bid) > 0 and float(ask) >= float(bid):
                spread_pct = (float(ask) - float(bid)) / ((float(ask) + float(bid)) / 2) * 100

            rows_out.append({
                "symbol": symbol,
                "base": market.get("base"),
                "quote": market.get("quote"),
                "last": float(last) if last is not None else None,
                "quote_volume_24h": float(quote_volume) if quote_volume is not None else None,
                "quote_volume_source": quote_volume_source,
                "spread_pct": spread_pct,
                "market_active": market.get("active", True),
                "ticker_timestamp_utc": (
                    datetime.fromtimestamp(ticker["timestamp"] / 1000, tz=timezone.utc).isoformat()
                    if ticker.get("timestamp") else None
                ),
            })

        # Sort only to prioritize later OHLCV downloads. Volume is not a signal.
        rows_out.sort(
            key=lambda row: row["quote_volume_24h"] if row["quote_volume_24h"] is not None else -1,
            reverse=True,
        )
        for rank, row in enumerate(rows_out, start=1):
            row["liquidity_collection_rank"] = rank

    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        print(f"ERROR: {errors[-1]}", file=sys.stderr)
    finally:
        close = getattr(exchange, "close", None)
        if callable(close):
            try:
                exchange.close()
            except Exception:
                pass

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "project": config["project_name"],
        "exchange": active_exchange_id,
        "primary_exchange": primary_exchange_id,
        "fallback_exchange": fallback_exchange_id,
        "quote_currency": config["quote_currency"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Universe discovery and data-collection prioritization only; volume is not a buy signal.",
        "eligible_pair_count": len(rows_out),
        "symbols_with_quote_volume": sum(r["quote_volume_24h"] is not None for r in rows_out),
        "errors": errors,
        "markets": rows_out,
    }
    (REPORT_DIR / "spot_universe.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (REPORT_DIR / "spot_universe.csv").open("w", newline="", encoding="utf-8") as handle:
        fieldnames = [
            "liquidity_collection_rank", "symbol", "base", "quote", "last",
            "quote_volume_24h", "quote_volume_source", "spread_pct",
            "market_active", "ticker_timestamp_utc"
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows_out)

    print(f"UNIVERSE_ROWS={len(rows_out)}")
    print(f"ROWS_WITH_QUOTE_VOLUME={snapshot['symbols_with_quote_volume']}")
    print("REPORTS=reports/spot_universe.json,reports/spot_universe.csv")
    print("NOTE=Volume ranks collection priority only; it does not create a bullish score.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
