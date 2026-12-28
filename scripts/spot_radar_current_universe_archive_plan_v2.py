"""Build a bounded archive manifest from Binance's current public Spot universe.

This is a present-day liquidity snapshot used only to select a small research
sample. It does not reconstruct historical membership or remove survivorship
bias. Archive URLs remain candidates until ZIP + official CHECKSUM verification.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from spot_radar_binance_archive_index_v2 import build_explicit_archive_manifest, parse_utc_ms


def _get_json(url: str, timeout: int = 30) -> object:
    request = urllib.request.Request(
        url, headers={"User-Agent": "SpotRadarResearch/2.0"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _spot_permission(item: dict) -> bool | None:
    explicit = item.get("isSpotTradingAllowed")
    if isinstance(explicit, bool):
        return explicit
    permissions = item.get("permissions")
    if isinstance(permissions, list):
        return "SPOT" in permissions
    permission_sets = item.get("permissionSets")
    if isinstance(permission_sets, list):
        return any(
            "SPOT" in group for group in permission_sets if isinstance(group, list)
        )
    return None


def select_current_usdt_universe(
    exchange_info: dict,
    tickers: list[dict],
    observed_at_ms: int,
    top_n: int = 20,
    min_quote_volume: float = 1_000_000,
) -> dict:
    if top_n < 1 or not math.isfinite(min_quote_volume) or min_quote_volume < 0:
        raise ValueError("top_n must be positive and min_quote_volume finite and nonnegative")
    if int(observed_at_ms) < 0:
        raise ValueError("observed_at_ms must be nonnegative")
    ticker_by_symbol = {
        str(row.get("symbol", "")): row for row in tickers if row.get("symbol")
    }
    selected = []
    rejected = {"not_trading": 0, "not_usdt": 0, "spot_permission_unknown_or_denied": 0,
                "missing_ticker": 0, "below_min_quote_volume": 0, "invalid_quote_volume": 0}
    for item in exchange_info.get("symbols", []):
        symbol = str(item.get("symbol", ""))
        if not symbol:
            continue
        if item.get("status") != "TRADING":
            rejected["not_trading"] += 1
            continue
        if item.get("quoteAsset") != "USDT":
            rejected["not_usdt"] += 1
            continue
        if _spot_permission(item) is not True:
            rejected["spot_permission_unknown_or_denied"] += 1
            continue
        ticker = ticker_by_symbol.get(symbol)
        if ticker is None:
            rejected["missing_ticker"] += 1
            continue
        try:
            quote_volume = float(ticker["quoteVolume"])
        except (KeyError, TypeError, ValueError):
            rejected["invalid_quote_volume"] += 1
            continue
        if not math.isfinite(quote_volume) or quote_volume < 0:
            rejected["invalid_quote_volume"] += 1
            continue
        if quote_volume < min_quote_volume:
            rejected["below_min_quote_volume"] += 1
            continue
        selected.append({
            "symbol": symbol,
            "base_asset": str(item.get("baseAsset", "")),
            "quote_asset": "USDT",
            "quote_volume_24h": quote_volume,
            "exchange_status": "TRADING",
            "spot_eligible": True,
            "onboard_date_ms": item.get("onboardDate"),
        })
    selected.sort(key=lambda row: (-row["quote_volume_24h"], row["symbol"]))
    selected = selected[:top_n]
    return {
        "schema_version": "1.0.0",
        "collector": "spot_radar_current_binance_usdt_universe_manifest_v2",
        "venue": "binance_spot",
        "observed_at_ms": int(observed_at_ms),
        "observed_at_utc": datetime.fromtimestamp(
            observed_at_ms / 1000, tz=timezone.utc
        ).isoformat(),
        "selection": {
            "quote_asset": "USDT",
            "top_n": top_n,
            "minimum_quote_volume_24h_usdt": min_quote_volume,
            "ranking": "rolling_24h_quote_volume_descending",
        },
        "selected_symbol_count": len(selected),
        "symbols": selected,
        "rejected_counts": rejected,
        "limitations": [
            "This is a current snapshot, not a historical point-in-time universe.",
            "24h quote volume is a rolling snapshot and may include wash or inorganic volume.",
            "Current top-volume selection introduces survivorship and liquidity-selection bias.",
            "onboardDate is retained only when supplied by exchangeInfo; it is not inferred.",
            "Archive keys remain unverified until downloaded with matching official SHA-256 CHECKSUM files.",
        ],
    }




def select_current_all_spot_universe(
    exchange_info: dict,
    tickers: list[dict],
    observed_at_ms: int,
) -> dict:
    """Select every currently trading Spot market, across all quote assets."""
    if int(observed_at_ms) < 0:
        raise ValueError("observed_at_ms must be nonnegative")
    ticker_by_symbol = {
        str(row.get("symbol", "")): row for row in tickers if row.get("symbol")
    }
    selected, rejected = [], {
        "not_trading": 0, "spot_permission_unknown_or_denied": 0,
        "missing_ticker": 0, "invalid_quote_volume": 0,
    }
    for item in exchange_info.get("symbols", []):
        symbol = str(item.get("symbol", ""))
        if not symbol:
            continue
        if item.get("status") != "TRADING":
            rejected["not_trading"] += 1
            continue
        if _spot_permission(item) is not True:
            rejected["spot_permission_unknown_or_denied"] += 1
            continue
        ticker = ticker_by_symbol.get(symbol)
        if ticker is None:
            rejected["missing_ticker"] += 1
            ticker = {}
        try:
            quote_volume = float(ticker["quoteVolume"]) if ticker.get("quoteVolume") is not None else None
            if quote_volume is not None and (not math.isfinite(quote_volume) or quote_volume < 0):
                raise ValueError("invalid quote volume")
        except (TypeError, ValueError):
            rejected["invalid_quote_volume"] += 1
            quote_volume = None
        selected.append({
            "symbol": symbol,
            "base_asset": str(item.get("baseAsset", "")),
            "quote_asset": str(item.get("quoteAsset", "")),
            "quote_volume_24h_native": quote_volume,
            "exchange_status": "TRADING",
            "spot_eligible": True,
            "onboard_date_ms": item.get("onboardDate"),
            "ticker_available": bool(ticker),
        })
    selected.sort(key=lambda row: row["symbol"])
    return {
        "schema_version": "1.0.0",
        "collector": "spot_radar_current_binance_all_spot_universe_v2",
        "venue": "binance_spot",
        "observed_at_ms": int(observed_at_ms),
        "observed_at_utc": datetime.fromtimestamp(
            observed_at_ms / 1000, tz=timezone.utc
        ).isoformat(),
        "selection": {
            "scope": "all currently TRADING Spot symbols across all quote assets",
            "minimum_quote_volume": None,
            "top_n": None,
            "ranking": "none; no quote-volume cross-currency comparison",
        },
        "selected_symbol_count": len(selected),
        "distinct_base_asset_count": len({row["base_asset"] for row in selected}),
        "quote_assets": sorted({row["quote_asset"] for row in selected}),
        "symbols": selected,
        "rejected_counts": rejected,
        "limitations": [
            "Current active membership is not historical or delisted membership.",
            "Quote volume is native to each quote asset and is not cross-quote comparable.",
            "Missing ticker data does not remove a valid active Spot market.",
            "Archive URLs remain unverified until ZIP and official SHA-256 sidecar validation.",
        ],
    }


def build_current_all_spot_archive_plan(
    exchange_info: dict,
    tickers: list[dict],
    observed_at_ms: int,
    start_ms: int,
    end_ms: int,
    intervals: list[str] | None = None,
) -> dict:
    universe = select_current_all_spot_universe(exchange_info, tickers, observed_at_ms)
    symbols = [row["symbol"] for row in universe["symbols"]]
    if not symbols:
        raise ValueError("Binance returned no currently trading Spot symbols")
    manifest = build_explicit_archive_manifest(
        symbols, intervals or ["1h"], start_ms, end_ms, "monthly"
    )
    manifest["collector"] = "spot_radar_current_all_spot_archive_plan_v2"
    manifest["universe_snapshot"] = universe
    manifest["warnings"] = [
        "All currently trading Spot pairs are included, across quote assets.",
        "This is a current snapshot and does not reconstruct historical or delisted membership.",
        "Every archive candidate requires official SHA-256 verification before use.",
        "Missing archive files/candles are not proof of delisting.",
    ]
    return manifest

def build_current_archive_plan(
    exchange_info: dict,
    tickers: list[dict],
    observed_at_ms: int,
    start_ms: int,
    end_ms: int,
    intervals: list[str] | None = None,
    top_n: int = 20,
    min_quote_volume: float = 1_000_000,
) -> dict:
    universe = select_current_usdt_universe(
        exchange_info, tickers, observed_at_ms, top_n, min_quote_volume
    )
    symbols = [row["symbol"] for row in universe["symbols"]]
    if not symbols:
        raise ValueError("no symbols met the current-universe selection criteria")
    archive_manifest = build_explicit_archive_manifest(
        symbols, intervals or ["1h"], start_ms, end_ms, "monthly"
    )
    # Keep the explicit archive manifest fields at the top level so the
    # existing checksum downloader can consume this plan directly via --index.
    archive_manifest["collector"] = "spot_radar_current_universe_archive_plan_v2"
    archive_manifest["universe_snapshot"] = universe
    archive_manifest["warnings"] = [
        "This plan selects today's liquid USDT markets; it is not survivorship-free.",
        "Candidate archive objects are not confirmed until downloaded and checksum-verified.",
        "Do not interpret missing archive objects or candles as proof of delisting.",
    ]
    return archive_manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a bounded Binance current-USDT universe archive plan"
    )
    parser.add_argument("--start", required=True, help="Inclusive ISO-8601 UTC start")
    parser.add_argument("--end", required=True, help="Exclusive ISO-8601 UTC end")
    parser.add_argument("--intervals", nargs="+", default=["1h"])
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--min-quote-volume", type=float, default=1_000_000)
    parser.add_argument("--all-spot", action="store_true",
                        help="include every currently trading Binance Spot pair across all quote assets; ignore top/volume filters")
    parser.add_argument("--output", default="reports/spot_radar_v2_current_universe_archive_plan.json")
    args = parser.parse_args()

    exchange_info = _get_json("https://api.binance.com/api/v3/exchangeInfo")
    tickers = _get_json("https://api.binance.com/api/v3/ticker/24hr")
    if not isinstance(exchange_info, dict) or not isinstance(tickers, list):
        raise ValueError("unexpected Binance public API response shape")
    observed_at_ms = int(time.time() * 1000)
    if args.all_spot:
        result = build_current_all_spot_archive_plan(
            exchange_info, tickers, observed_at_ms,
            parse_utc_ms(args.start), parse_utc_ms(args.end), args.intervals,
        )
    else:
        result = build_current_archive_plan(
            exchange_info, tickers, observed_at_ms,
            parse_utc_ms(args.start), parse_utc_ms(args.end),
            args.intervals, args.top, args.min_quote_volume,
        )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "observed_at_ms": observed_at_ms,
        "selected_symbols": result["universe_snapshot"]["selected_symbol_count"],
        "scope": result["universe_snapshot"]["selection"],
        "candidate_archives": result["candidate_archive_count"],
        "warning": "Current-universe sample only; archive candidates still require SHA-256 verification.",
    }, indent=2))


if __name__ == "__main__":
    main()
