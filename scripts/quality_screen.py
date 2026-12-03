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
import pandas as pd

from market_universe import is_leveraged_product, is_non_crypto_wrapped_symbol, non_crypto_exclusion_reason
from discovery_replay import rolling_change_pct, rolling_peak_from_trough_pct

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


def is_priority_mover(
    change_24h_pct: float | None,
    rebound_from_low_pct: float | None,
    quote_volume_24h_usdt: float | None,
    quality_class: str,
    config: dict[str, Any],
) -> bool:
    """Promote only liquid, executable movers into the scarce OHLCV priority slice."""
    try:
        quote_volume = float(quote_volume_24h_usdt)
        if not math.isfinite(quote_volume):
            return False
    except (TypeError, ValueError):
        return False
    min_volume = float(config.get("priority_mover_min_quote_volume_usdt", 100000))
    if quote_volume < min_volume or quality_class in {"high_execution_risk", "needs_data_review"}:
        return False
    try:
        change = float(change_24h_pct)
    except (TypeError, ValueError):
        change = -999.0
    try:
        rebound = float(rebound_from_low_pct)
    except (TypeError, ValueError):
        rebound = -999.0
    return (
        change >= float(config.get("priority_mover_min_change_24h_pct", 6.0))
        or rebound >= float(config.get("priority_mover_min_rebound_pct", 4.0))
    )


def is_discovery_mover(
    change_24h_pct: float | None,
    rebound_from_low_pct: float | None,
    quote_volume_24h_usdt: float | None,
    quality_class: str,
    config: dict[str, Any],
    change_7d_pct: float | None = None,
    peak_from_trough_7d_pct: float | None = None,
) -> bool:
    """Flag notable, sufficiently traded movers for research-only OHLCV coverage.

    Unlike is_priority_mover, this intentionally admits high_execution_risk
    assets so the radar can explain large moves it otherwise never analyzes.
    Unknown market data remains excluded; this flag never changes execution
    quality or Telegram eligibility.
    """
    try:
        quote_volume = float(quote_volume_24h_usdt)
        if not math.isfinite(quote_volume):
            return False
    except (TypeError, ValueError):
        return False
    min_volume = float(config.get("discovery_mover_min_quote_volume_usdt", 100000))
    if quote_volume < min_volume or quality_class == "needs_data_review":
        return False
    try:
        change = float(change_24h_pct)
    except (TypeError, ValueError):
        change = -999.0
    try:
        rebound = float(rebound_from_low_pct)
    except (TypeError, ValueError):
        rebound = -999.0
    try:
        weekly = float(change_7d_pct)
    except (TypeError, ValueError):
        weekly = -999.0
    try:
        weekly_excursion = float(peak_from_trough_7d_pct)
    except (TypeError, ValueError):
        weekly_excursion = -999.0
    return (
        change >= float(config.get("discovery_mover_min_change_24h_pct", 6.0))
        or rebound >= float(config.get("discovery_mover_min_rebound_pct", 4.0))
        or weekly >= float(config.get("discovery_mover_min_change_7d_pct", 20.0))
        or weekly_excursion >= float(config.get("discovery_mover_min_peak_from_trough_7d_pct", 30.0))
    )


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
    fallback_exchange_id = config.get("fallback_exchange") or "okx"
    exchange_ids = list(dict.fromkeys([primary_exchange_id, fallback_exchange_id]))

    def make_exchange(exchange_id: str):
        return getattr(ccxt, {"gateio": "gate"}.get(exchange_id, exchange_id))({
            "enableRateLimit": True, "timeout": 30000,
            "options": {"defaultType": "spot"},
        })

    state_path = ROOT / "config" / "radar_schedule_state.json"
    try:
        schedule_state = read_json(state_path)
    except Exception:
        schedule_state = {}
    symbol_price_history = schedule_state.get("symbol_price_history", {})
    if not isinstance(symbol_price_history, dict):
        symbol_price_history = {}
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    errors: list[dict[str, str]] = []
    excluded_rows: list[dict[str, Any]] = []
    source_rows: dict[str, dict[str, dict[str, Any]]] = {}
    successful_sources: list[str] = []
    exchanges: dict[str, Any] = {}
    try:
        # Both exchanges are queried only for lightweight market/ticker metadata.
        # This expands the candidate universe without doubling the later 250-symbol
        # OHLCV scan budget.
        for exchange_id in exchange_ids:
            ex = None
            try:
                ex = make_exchange(exchange_id)
                markets = ex.load_markets()
                eligible = {}
                for symbol, market in markets.items():
                    if not market.get("spot") or not market.get("active", True):
                        continue
                    if not symbol.endswith(f"/{config['quote_currency']}"):
                        continue
                    if market.get("base") in {"USDT","USDC","FDUSD","TUSD","DAI","USDE","USDD","BUSD","USD1"}:
                        continue
                    exclusion_reason = non_crypto_exclusion_reason(symbol, market)
                    leveraged = is_leveraged_product(symbol, market)
                    if exclusion_reason or leveraged:
                        info = market.get("info") or {}
                        if not isinstance(info, dict):
                            info = {}
                        excluded_rows.append({
                            "symbol": symbol,
                            "exchange_source": exchange_id,
                            "base": market.get("base"),
                            "quote": market.get("quote"),
                            "market_id": market.get("id"),
                            "market_type": market.get("type"),
                            "market_name": market.get("name") or info.get("name"),
                            "market_description": market.get("description") or info.get("description"),
                            "exclusion_reason": exclusion_reason or "leveraged_product",
                        })
                        continue
                    eligible[symbol] = market
                tickers = ex.fetch_tickers(list(eligible.keys()))
                successful_sources.append(exchange_id)
                source_rows[exchange_id] = {}
                for symbol, market in eligible.items():
                    ticker = tickers.get(symbol) or {}
                    last, qv, bv = ticker.get("last"), ticker.get("quoteVolume"), ticker.get("baseVolume")
                    change_24h = ticker.get("percentage")
                    if qv is None and last is not None and bv is not None:
                        qv = float(last) * float(bv)
                    qv = float(qv) if qv is not None else None
                    try:
                        change_24h = float(change_24h)
                        if not math.isfinite(change_24h):
                            change_24h = None
                    except (TypeError, ValueError):
                        change_24h = None
                    bid, ask = ticker.get("bid"), ticker.get("ask")
                    spread = None
                    if bid is not None and ask is not None and float(bid) > 0 and float(ask) >= float(bid):
                        spread = (float(ask)-float(bid))/((float(ask)+float(bid))/2)*100
                    vol_class = classify_volume(qv, quality["quote_volume_usdt"])
                    spread_class = classify_spread(spread, quality["spread_percent"])
                    if "unknown" in (vol_class, spread_class):
                        quality_class = "needs_data_review"
                    elif vol_class == "very_thin" or spread_class == "very_wide":
                        quality_class = "high_execution_risk"
                    elif vol_class == "thin" or spread_class == "wide":
                        quality_class = "caution"
                    elif vol_class == "watch" or spread_class == "acceptable":
                        quality_class = "watchlist"
                    else:
                        quality_class = "liquidity_ok_for_research"
                    low_24h = ticker.get("low")
                    rebound_24h_pct = None
                    try:
                        if last is not None and low_24h is not None and float(low_24h) > 0:
                            rebound_24h_pct = (float(last) / float(low_24h) - 1.0) * 100.0
                            if not math.isfinite(rebound_24h_pct):
                                rebound_24h_pct = None
                    except (TypeError, ValueError):
                        rebound_24h_pct = None
                    priority_score = max(
                        float(change_24h) if change_24h is not None else -999.0,
                        (float(rebound_24h_pct) * 0.75) if rebound_24h_pct is not None else -999.0,
                    )
                    history_key = f"{exchange_id}:{symbol}"
                    history_samples = symbol_price_history.get(history_key, [])
                    change_7d_pct = rolling_change_pct(last, history_samples, now_ms)
                    peak_from_trough_7d_pct = rolling_peak_from_trough_pct(
                        history_samples, now_ms,
                        current_high=ticker.get("high"), current_low=ticker.get("low"),
                    )
                    priority_scan = is_priority_mover(
                        change_24h, rebound_24h_pct, qv, quality_class, config
                    )
                    discovery_scan = is_discovery_mover(
                        change_24h, rebound_24h_pct, qv, quality_class, config,
                        change_7d_pct=change_7d_pct,
                        peak_from_trough_7d_pct=peak_from_trough_7d_pct,
                    )
                    weekly_metrics = [
                        float(value) for value in (change_7d_pct, peak_from_trough_7d_pct)
                        if value is not None and math.isfinite(float(value))
                    ]
                    weekly_score = (
                        max(0.0, max(weekly_metrics))
                        * float(config.get("discovery_mover_7d_score_weight", 0.25))
                        if weekly_metrics else 0.0
                    )
                    discovery_score = min(100.0, max(priority_score, weekly_score))
                    source_rows[exchange_id][symbol] = {
                        "symbol": symbol, "exchange_source": exchange_id,
                        "quote_volume_24h_usdt": qv, "change_24h_pct": change_24h,
                        "change_7d_pct": change_7d_pct,
                        "peak_from_trough_7d_pct": peak_from_trough_7d_pct,
                        "rebound_from_24h_low_pct": round(rebound_24h_pct, 3) if rebound_24h_pct is not None else None,
                        "priority_score": round(priority_score, 3) if priority_scan else None,
                        "priority_scan": priority_scan,
                        "discovery_score": round(discovery_score, 3) if discovery_scan else None,
                        "discovery_scan": discovery_scan, "spread_pct": spread,
                        "volume_class": vol_class, "spread_class": spread_class,
                        "quality_class": quality_class,
                    }
                exchanges[exchange_id] = ex
                ex = None
                print(f"EXCHANGE_UNIVERSE_READY={exchange_id} PAIRS={len(source_rows[exchange_id])}")
            except Exception as exc:
                errors.append({"symbol":"*", "exchange":exchange_id, "error":f"{type(exc).__name__}: {exc}"})
                print(f"EXCHANGE_UNAVAILABLE={exchange_id}:{type(exc).__name__}: {exc}")
            finally:
                if ex is not None:
                    try: ex.close()
                    except Exception: pass

        if not successful_sources:
            raise RuntimeError("All configured exchange sources failed")

        # Merge duplicate symbols. Prefer primary for execution/data continuity;
        # for unique assets keep whichever exchange exposes the pair.
        merged: dict[str, dict[str, Any]] = {}
        for exchange_id in successful_sources:
            for symbol, row in source_rows[exchange_id].items():
                current = merged.get(symbol)
                if current is None or (exchange_id == primary_exchange_id and current["exchange_source"] != primary_exchange_id):
                    merged[symbol] = dict(row)
                elif current["quote_volume_24h_usdt"] is None or (
                    row["quote_volume_24h_usdt"] is not None and row["quote_volume_24h_usdt"] > current["quote_volume_24h_usdt"]
                ):
                    # Keep the better-liquidity source for a duplicate unless the
                    # primary is explicitly preferred and usable.
                    if current["exchange_source"] != primary_exchange_id:
                        merged[symbol] = dict(row)

        market_rows = list(merged.values())
        market_rows.sort(key=lambda r: r["quote_volume_24h_usdt"] if r["quote_volume_24h_usdt"] is not None else -1, reverse=True)

        history_rows: list[dict[str, Any]] = []
        if os.environ.get("SPOT_QUALITY_SKIP_HISTORY") != "1":
            # Optional history checks remain bounded and use each row's source.
            for row in select_stratified_sample(market_rows, int(quality.get("ohlcv_sample_size", 60))):
                try:
                    ex = make_exchange(row["exchange_source"])
                    frame = pd.DataFrame(ex.fetch_ohlcv(row["symbol"], timeframe="1h", limit=80),
                                         columns=["ts","open","high","low","close","volume"])
                    history_rows.append({"symbol":row["symbol"],"exchange_source":row["exchange_source"],"rows":len(frame)})
                except Exception as exc:
                    errors.append({"symbol":row["symbol"],"error":f"{type(exc).__name__}: {exc}"})
                finally:
                    try: ex.close()
                    except Exception: pass
    except Exception as exc:
        errors.append({"symbol":"*","error":f"{type(exc).__name__}: {exc}"})
        market_rows=[]; history_rows=[]
        print(f"FATAL: {errors[-1]['error']}", file=sys.stderr)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "project": config["project_name"], "exchange": primary_exchange_id,
        "primary_exchange": primary_exchange_id, "fallback_exchange": fallback_exchange_id,
        "active_sources": successful_sources, "quote_currency": config["quote_currency"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "eligible_pair_count": len(market_rows), "market_rows": market_rows,
        "excluded_pair_count": len(excluded_rows), "excluded_rows": excluded_rows,
        "history_rows": history_rows, "errors": errors,
    }
    (REPORT_DIR/"spot_quality_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    fieldnames=["symbol","exchange_source","quote_volume_24h_usdt","change_24h_pct","change_7d_pct","peak_from_trough_7d_pct","rebound_from_24h_low_pct","priority_score","priority_scan","discovery_score","discovery_scan","spread_pct","volume_class","spread_class","quality_class"]
    with (REPORT_DIR/"spot_quality_universe.csv").open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=fieldnames); writer.writeheader(); writer.writerows(market_rows)
    exclusion_fields=["symbol","exchange_source","base","quote","market_id","market_type","market_name","market_description","exclusion_reason"]
    with (REPORT_DIR/"spot_quality_exclusions.csv").open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=exclusion_fields,extrasaction="ignore"); writer.writeheader(); writer.writerows(excluded_rows)
    print(f"ACTIVE_EXCHANGE_SOURCES={','.join(successful_sources)}")
    print(f"MERGED_CRYPTO_UNIVERSE={len(market_rows)}")
    print(f"EXCLUDED_NON_CRYPTO_OR_LEVERAGED_PAIRS={len(excluded_rows)}")
    print(f"ERROR_COUNT={len(errors)}")
    print("COVERAGE_NOTE=Both exchanges supply metadata; later OHLCV scan remains capped by max_symbols.")
    print("REPORTS=reports/spot_quality_report.json,reports/spot_quality_universe.csv,reports/spot_quality_exclusions.csv")
    return 1 if not market_rows else 0

if __name__ == "__main__":
    raise SystemExit(main())
