"""Read-only validation of public spot OHLCV data.

This script does not authenticate, trade, or send Telegram messages.
It intentionally probes a small number of spot pairs first.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "settings.json"


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def utc_iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def main() -> int:
    config = load_config()
    exchange_id = config["exchange"]
    fallback_exchange_id = config.get("fallback_exchange")
    def make_exchange(exchange_name: str):
        exchange_class = getattr(ccxt, exchange_name, None)
        if exchange_class is None:
            raise RuntimeError(f"CCXT exchange not found: {exchange_name}")
        return exchange_class({
            "enableRateLimit": True,
            "timeout": 20000,
            "options": {"defaultType": "spot"},
        })
    exchange = make_exchange(exchange_id)

    print(f"PROJECT={config['project_name']}")
    print(f"MODE={config['mode']}")
    print(f"EXCHANGE={exchange_id}")
    print("TRADING_ENABLED=false")
    print("TELEGRAM_ENABLED=false")

    report: dict[str, Any] = {
        "project": config["project_name"],
        "mode": config["mode"],
        "exchange": exchange_id,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "trading_enabled": False,
        "telegram_enabled": False,
        "symbols": {},
        "errors": [],
    }

    try:
        try:
            markets = exchange.load_markets()
        except Exception as exc:
            if not fallback_exchange_id:
                raise
            print(f"PRIMARY_EXCHANGE_ERROR={type(exc).__name__}: {exc}")
            exchange_id = fallback_exchange_id
            exchange = make_exchange(exchange_id)
            markets = exchange.load_markets()
            print(f"FALLBACK_EXCHANGE_ACTIVE={exchange_id}")
        report["exchange"] = exchange_id
        spot_markets = {
            symbol: market
            for symbol, market in markets.items()
            if market.get("spot") and market.get("active", True)
            and symbol.endswith(f"/{config['quote_currency']}")
        }
        preferred = list(dict.fromkeys(
            config["reference_symbols"] +
            sorted(spot_markets.keys())
        ))
        probe_symbols = [
            symbol for symbol in preferred
            if symbol in spot_markets
        ][: int(config["max_symbols_to_probe"])]

        report["active_spot_usdt_pairs_seen"] = len(spot_markets)
        report["probe_symbols"] = probe_symbols
        print(f"ACTIVE_SPOT_{config['quote_currency']}_PAIRS={len(spot_markets)}")
        print(f"PROBING_SYMBOLS={len(probe_symbols)}")

        for symbol in probe_symbols:
            symbol_report: dict[str, Any] = {}
            for timeframe in config["timeframes"]:
                try:
                    rows = exchange.fetch_ohlcv(
                        symbol,
                        timeframe=timeframe,
                        limit=int(config["ohlcv_limit"]),
                    )
                    if not rows:
                        raise RuntimeError("Exchange returned no candles")

                    frame = pd.DataFrame(
                        rows,
                        columns=["timestamp", "open", "high", "low", "close", "volume"],
                    )
                    frame["datetime_utc"] = pd.to_datetime(
                        frame["timestamp"], unit="ms", utc=True
                    )

                    # Last row may still be forming; report it, but do not
                    # use it for any future scoring.
                    now_ms = exchange.milliseconds()
                    timeframe_ms = exchange.parse_timeframe(timeframe) * 1000
                    last_open_ms = int(frame.iloc[-1]["timestamp"])
                    last_closed_idx = frame.index[
                        frame["timestamp"].astype("int64") + timeframe_ms <= now_ms
                    ]
                    closed_count = len(last_closed_idx)
                    if closed_count == 0:
                        raise RuntimeError("No fully closed candles available")
                    closed_frame = frame.loc[last_closed_idx]
                    latest_closed = closed_frame.iloc[-1]

                    timeframe_report = {
                        "rows_received": int(len(frame)),
                        "closed_candles": int(closed_count),
                        "first_candle_utc": utc_iso(int(frame.iloc[0]["timestamp"])),
                        "latest_closed_candle_open_utc": utc_iso(int(latest_closed["timestamp"])),
                        "latest_received_candle_open_utc": utc_iso(last_open_ms),
                        "latest_closed_close": float(latest_closed["close"]),
                        "latest_closed_volume": float(latest_closed["volume"]),
                        "missing_or_invalid_values": int(
                            frame[["open", "high", "low", "close", "volume"]]
                            .isna().sum().sum()
                        ),
                    }
                    symbol_report[timeframe] = timeframe_report
                    print(
                        f"OK {symbol} {timeframe}: rows={len(frame)}, "
                        f"closed={closed_count}, latest_closed_close={timeframe_report['latest_closed_close']}"
                    )
                except Exception as exc:  # keep one pair/timeframe failure from aborting the whole report
                    symbol_report[timeframe] = {"error": f"{type(exc).__name__}: {exc}"}
                    report["errors"].append({
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                    print(f"ERROR {symbol} {timeframe}: {type(exc).__name__}: {exc}")

            report["symbols"][symbol] = symbol_report

    finally:
        close = getattr(exchange, "close", None)
        if callable(close):
            try:
                exchange.close()
            except Exception:
                pass

    output_dir = ROOT / "reports"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "spot_data_check.json"
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"REPORT_WRITTEN={output_path.relative_to(ROOT)}")
    print(f"ERROR_COUNT={len(report['errors'])}")
    return 0 if report["symbols"] and not all(
        all("error" in details.get(tf, {}) for tf in config["timeframes"])
        for details in report["symbols"].values()
    ) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
