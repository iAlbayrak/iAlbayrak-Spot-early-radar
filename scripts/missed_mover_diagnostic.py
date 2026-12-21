#!/usr/bin/env python3
"""Read-only point-in-time replay to diagnose missed spot movers across both exchanges.

Examples:
  python scripts/missed_mover_diagnostic.py --symbols VANA/USDT,EVAA/USDT
  python scripts/missed_mover_diagnostic.py --auto-top-gainers 20
No exchange credentials, orders, or Telegram sends are used. Historical bid/ask is approximated.
"""
from __future__ import annotations
import argparse, csv, sys
from collections import Counter
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import early_radar_scan as S
from market_universe import is_leveraged_product, is_non_crypto_wrapped_symbol
import telegram_notify as N
from discovery_replay import research_discovery_variants, forward_outcome, select_independent_gate_episodes

TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def make_exchange(exchange_id):
    ccxt_id = {"gateio": "gate"}.get(exchange_id, exchange_id)
    return getattr(S.ccxt, ccxt_id)({
        "enableRateLimit": True, "timeout": 30000,
        "options": {"defaultType": "spot"},
    })


def fetch_all(ex, symbol, tf, days, now_ms):
    cursor, out = now_ms - int(days * 86_400_000), []
    for _ in range(60):
        rows = ex.fetch_ohlcv(symbol, timeframe=tf, since=cursor, limit=1000)
        if not rows:
            break
        out.extend(rows)
        last = rows[-1][0]
        if last <= cursor or last + TF_MS[tf] >= now_ms:
            break
        cursor = last + 1
    d = pd.DataFrame(out, columns=["ts", "open", "high", "low", "close", "volume"])
    for c in d.columns[1:]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.dropna().drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def closed(d, tf, t_ms, limit=200):
    return d[d.ts + TF_MS[tf] <= t_ms].tail(limit).reset_index(drop=True)


def regimes_at(btc, eth, t_ms):
    out = {}
    for name, fr in (("BTC/USDT", btc), ("ETH/USDT", eth)):
        out[name] = {}
        for tf in S.TFS:
            d = closed(fr[tf], tf, t_ms)
            r = S.regime(d)
            if len(d) > 1:
                r["return_pct"] = round((float(d.iloc[-1].close) / float(d.iloc[-2].close) - 1) * 100, 4)
            if tf == "1d":
                for bars, label in [(30, "30d"), (60, "60d"), (90, "90d")]:
                    if len(d) > bars:
                        r[f"return_{label}_pct"] = round((float(d.iloc[-1].close) / float(d.iloc[-1-bars].close) - 1) * 100, 4)
            out[name][tf] = r
    return out


def load_universe():
    """Keep venue identity: the same ticker can have different listing/quality per exchange."""
    p = S.ROOT / "reports/spot_quality_universe.csv"
    if not p.exists():
        return {}
    with p.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lambda r: float(r.get("quote_volume_24h_usdt") or 0), reverse=True)
    result = {}
    ranks = {}
    for row in rows:
        source, symbol = row.get("exchange_source", ""), row.get("symbol", "")
        if not source or not symbol:
            continue
        ranks[source] = ranks.get(source, 0) + 1
        result[(source, symbol)] = (
            ranks[source], row.get("quality_class", "unknown"),
            row.get("quote_volume_24h_usdt"),
        )
    return result


def diagnose(ex, source, symbol, args, btc, eth, universe, now_ms):
    print("=" * 88, f"{source}:{symbol}")
    info = universe.get((source, symbol))
    if info:
        rank, qclass, vol = info
        print(f"Venue-specific universe snapshot: {source} volume rank {rank}, quality={qclass}, quoteVolume={vol}")
        print("Historical scan membership is not stored; this current rank does not prove past OHLCV selection.")
    else:
        qclass = "unknown"
        print("Universe: not found in current venue-specific quality CSV (may be new/listing/filtered)")
    coin = {tf: fetch_all(ex, symbol, tf, args.lookback_days + (260 if tf == "1d" else 12), now_ms) for tf in S.TFS}
    h = coin["1h"]
    h = h[h.ts + TF_MS["1h"] <= now_ms].reset_index(drop=True)
    win = h[h.ts >= now_ms - args.lookback_days * 86_400_000].reset_index(drop=True)
    if len(win) < 48:
        print("Not enough closed hourly candles")
        return
    peak_idx = int(win.high.idxmax())
    trough_idx = int(win.low.iloc[:peak_idx + 1].idxmin()) if peak_idx > 0 else 0
    p0, peak = float(win.low.iloc[trough_idx]), float(win.high.iloc[peak_idx])
    t0, tpeak = int(win.ts.iloc[trough_idx]), int(win.ts.iloc[peak_idx])
    print(f"Move trough-to-peak: +{100*(peak/p0-1):.1f}% over {(tpeak-t0)/3_600_000:.0f} hours")
    records = []
    start = t0 - args.pre_hours * TF_MS["1h"]
    for ts in win.ts[(win.ts >= start) & (win.ts <= tpeak)].iloc[::args.step_hours]:
        t_ms = int(ts) + TF_MS["1h"]
        fs = {tf: closed(coin[tf], tf, t_ms) for tf in S.TFS}
        if len(fs["1h"]) < S.RULES["minimum_closed_candles"]["1h"] or len(fs["4h"]) < S.RULES["minimum_closed_candles"]["4h"]:
            continue
        price = float(fs["1h"].iloc[-1].close)
        half_spread = args.assume_spread_pct / 200
        regimes = regimes_at(btc, eth, t_ms)
        r = S.analyse(symbol, fs, {"bid": price*(1-half_spread), "ask": price*(1+half_spread)}, qclass, regimes)
        telegram_rejections = []
        if r.get("status") == "watch_candidate":
            entry_rows = N.build_alert_rows(
                {"candidates": [r], "regimes": regimes},
                rejection_log=telegram_rejections,
            )
        else:
            entry_rows = {}
            telegram_rejections.append({"symbol": symbol, "reason": "scanner_not_watch_candidate"})
        structure_health = r.get("structure_health") or {}
        relative_strength = r.get("relative_strength_vs_btc_pct_points") or {}
        research_variants = research_discovery_variants(r)
        future_outcomes = {
            f"{horizon}h": forward_outcome(h, t_ms, price, horizon)
            for horizon in (24, 72, 168)
        }
        records.append({
            "exchange_source": source,
            "symbol": symbol,
            "time_utc": pd.Timestamp(t_ms, unit="ms", tz="UTC").isoformat(),
            "hours_from_trough": round((int(ts)-t0)/TF_MS["1h"], 1),
            "pct_from_trough": round(100*(price/p0-1), 2),
            "main_score": r.get("score"), "early_score": r.get("early_watch_score"),
            "breakout_state": r.get("breakout_state"), "target20_room": r.get("target_20_potential_eligible"),
            "trend_4h": r.get("trend_4h"), "trend_1d": r.get("trend_1d"),
            "rising_lows_4h": r.get("rising_lows_4h"), "rising_highs_4h": r.get("rising_highs_4h"),
            "stop_pct": r.get("structural_risk_pct"), "risk_flags": r.get("risk_flags"),
            "quality_class": r.get("quality_class"), "spread_pct": r.get("spread_pct"),
            "relative_strength_4h": relative_strength.get("4h"),
            "relative_strength_1d": relative_strength.get("1d"),
            "relative_volume_20h": r.get("relative_volume_20h"),
            "return_1h_pct": r.get("return_1h_pct"), "return_4h_pct": r.get("return_4h_pct"),
            "rsi_1h": r.get("rsi_1h"), "resistance_room_pct": r.get("resistance_room_pct"),
            "nearest_overhead_resistance_room_pct": r.get("nearest_overhead_resistance_room_pct"),
            "structure_health_state": structure_health.get("state"),
            "structure_health_hard_break": structure_health.get("hard_break"),
            "structure_health_warnings": "; ".join(structure_health.get("warnings") or []),
            "early_watch_reasons": r.get("early_watch_reasons"),
            "preparation_stage_ready": r.get("preparation_stage_ready"),
            "preparation_evidence_count": r.get("preparation_evidence_count"),
            "preparation_evidence_families": "; ".join(r.get("preparation_evidence_families") or []),
            "tp1_reference": (r.get("take_profit_plan") or {}).get("tp1_reference"),
            "scanner_candidate": r.get("status") == "watch_candidate",
            "telegram_rejection_reasons": "; ".join(item["reason"] for item in telegram_rejections),
            "status": r.get("status"), "early_watch": r.get("early_watch_candidate"),
            "early_discovery_watch": r.get("early_discovery_watch"),
            "early_entry_ready": r.get("early_entry_ready"),
            "entry_ready_prebreakout": r.get("entry_ready_prebreakout"),
            "momentum_ignition": r.get("momentum_ignition"),
            "telegram_candidate": bool(entry_rows),
            "alert_phase": r.get("alert_phase"),
            **research_variants,
            **{f"{label}_{key}": value for label, outcome in future_outcomes.items()
               for key, value in outcome.items()},
        })
    if not records:
        print("No replay rows (history too short)")
        return
    df = pd.DataFrame(records)
    for label, subset in (("before move", df[df.hours_from_trough < 0]), ("during move", df[df.hours_from_trough >= 0])):
        if subset.empty:
            continue
        print(f"{label}: points={len(subset)}, early-watch={subset.early_watch.fillna(False).mean():.0%}, early-discovery={subset.early_discovery_watch.fillna(False).mean():.0%}, main candidates={(subset.status == 'watch_candidate').mean():.0%}")
    for col, label in (
        ("early_watch", "first internal early watch"),
        ("early_discovery_watch", "first quiet discovery observation"),
        ("early_entry_ready", "first actionable early entry"),
        ("entry_ready_prebreakout", "first trigger/retest entry"),
        ("momentum_ignition", "first momentum continuation"),
        ("status", "first structural candidate"),
        ("telegram_candidate", "first Telegram-eligible setup"),
    ):
        hits = df[df[col].fillna(False)] if col not in {"status"} else df[df[col] == "watch_candidate"]
        if hits.empty:
            print(label + ": NEVER")
        else:
            row = hits.iloc[0]
            print(f"{label}: {row.hours_from_trough:+.0f}h from trough, move already +{row.pct_from_trough:.1f}%")
    # Research-only gate variants are evaluated on the same point-in-time rows.
    # A full horizon requires full hourly coverage; partial recent windows are excluded.
    for variant in ("research_gate_current_reconstructed", "research_gate_daily_relaxed",
                    "research_gate_wider_momentum", "research_gate_resistance_room_8_12",
                    "research_gate_early_base_reclaim"):
        subset = df[df[variant].fillna(False)]
        episodes = select_independent_gate_episodes(subset, variant, min_gap_hours=168)
        for horizon in (24, 72, 168):
            label = f"{horizon}h"
            covered = subset[subset[f"{label}_observations"].fillna(0) >= horizon]
            episode_covered = episodes[episodes[f"{label}_observations"].fillna(0) >= horizon]
            if covered.empty:
                print(f"RESEARCH_VARIANT={variant} HORIZON={horizon}h DECISIONS={len(subset)} EPISODES={len(episodes)} COVERED=0")
                continue
            print(
                f"RESEARCH_VARIANT={variant} HORIZON={horizon}h DECISIONS={len(subset)} "
                f"COVERED={len(covered)} POSITIVE_CLOSE={100*(covered[f'{label}_close_return_pct']>0).mean():.1f}% "
                f"MEAN_CLOSE={covered[f'{label}_close_return_pct'].mean():.2f}% "
                f"MEAN_MFE={covered[f'{label}_mfe_pct'].mean():.2f}% "
                f"MEAN_MAE={covered[f'{label}_mae_pct'].mean():.2f}% "
                f"MFE_GE_10={100*(covered[f'{label}_mfe_pct']>=10).mean():.1f}% "
                f"INDEPENDENT_EPISODES={len(episodes)} EPISODE_COVERED={len(episode_covered)} "
                f"EPISODE_POSITIVE_CLOSE={100*(episode_covered[f'{label}_close_return_pct']>0).mean():.1f}% "
                f"EPISODE_MEAN_CLOSE={episode_covered[f'{label}_close_return_pct'].mean():.2f}%"
                if not episode_covered.empty else
                f"RESEARCH_VARIANT={variant} HORIZON={horizon}h DECISIONS={len(subset)} "
                f"COVERED={len(covered)} POSITIVE_CLOSE={100*(covered[f'{label}_close_return_pct']>0).mean():.1f}% "
                f"MEAN_CLOSE={covered[f'{label}_close_return_pct'].mean():.2f}% "
                f"MEAN_MFE={covered[f'{label}_mfe_pct'].mean():.2f}% "
                f"MEAN_MAE={covered[f'{label}_mae_pct'].mean():.2f}% "
                f"MFE_GE_10={100*(covered[f'{label}_mfe_pct']>=10).mean():.1f}% "
                f"INDEPENDENT_EPISODES={len(episodes)} EPISODE_COVERED=0"
            )
    print("RESEARCH_VARIANT_NOTE=decisions overlap; 168h episode samples reduce repeated counting but are not statistically independent; variants are not entry signals")
    flags = Counter(flag.strip() for item in df.risk_flags.fillna("") for flag in str(item).split(";") if flag.strip())
    if flags:
        print("Frequent flags:", ", ".join(f"{k}={v}" for k, v in flags.most_common(8)))
    S.REPORTS.mkdir(parents=True, exist_ok=True)
    out = S.REPORTS / f"missed_mover_replay_{source}_{symbol.replace('/', '_')}.csv"
    df.to_csv(out, index=False)
    print("CSV:", out)


def main(ex=None, argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbols", default="")
    ap.add_argument("--auto-top-gainers", type=int, default=0,
                    help="Replay the strongest liquid gainers and rebounds across primary and fallback exchanges")
    ap.add_argument("--lookback-days", type=float, default=14)
    ap.add_argument("--pre-hours", type=int, default=96)
    ap.add_argument("--step-hours", type=int, default=3)
    ap.add_argument("--assume-spread-pct", type=float, default=0.1)
    args = ap.parse_args(argv)

    exchange_ids = list(dict.fromkeys([
        S.SETTINGS["exchange"], S.SETTINGS.get("fallback_exchange") or "gateio"
    ]))
    exchanges = {}
    owned = set()
    try:
        if ex is not None:
            exchanges[exchange_ids[0]] = ex
            ex.load_markets()
        else:
            for source in exchange_ids:
                try:
                    exchanges[source] = make_exchange(source)
                    owned.add(source)
                    exchanges[source].load_markets()
                except Exception as exc:
                    print(f"EXCHANGE_UNAVAILABLE={source}:{type(exc).__name__}:{exc}")
        if not exchanges:
            raise RuntimeError("No configured exchange is available for mover replay")

        now_by_source = {source: exchange.milliseconds() for source, exchange in exchanges.items()}
        universe = load_universe()
        selected = []

        for raw_symbol in [x.strip() for x in args.symbols.split(",") if x.strip()]:
            if is_non_crypto_wrapped_symbol(raw_symbol) or is_leveraged_product(raw_symbol):
                print(f"SKIP_NON_CRYPTO_OR_LEVERAGED={raw_symbol}")
                continue
            matches = [
                (source, raw_symbol) for source in exchanges
                if (source, raw_symbol) in universe
                or raw_symbol in getattr(exchanges[source], "markets", {})
            ]
            if matches:
                # Prefer the venue with the highest recorded 24h quote volume.
                matches.sort(key=lambda key: float((universe.get(key) or (0, "unknown", 0))[2] or 0), reverse=True)
                selected.append(matches[0])
            else:
                print(f"SYMBOL_NOT_FOUND_ON_CONFIGURED_SOURCES={raw_symbol}")

        if args.auto_top_gainers:
            min_volume = float(S.SETTINGS.get("priority_mover_min_quote_volume_usdt", 100000))
            min_change = float(S.SETTINGS.get("priority_mover_min_change_24h_pct", 6))
            min_rebound = float(S.SETTINGS.get("priority_mover_min_rebound_pct", 4))
            auto_rows = []
            for source, exchange in exchanges.items():
                tickers = exchange.fetch_tickers()
                for symbol, ticker in tickers.items():
                    if not symbol.endswith("/USDT") or is_non_crypto_wrapped_symbol(symbol) or is_leveraged_product(symbol, exchange.markets.get(symbol)):
                        continue
                    try:
                        qv = float(ticker.get("quoteVolume") or 0)
                        change = float(ticker.get("percentage") if ticker.get("percentage") is not None else -999)
                        last, low = float(ticker.get("last") or 0), float(ticker.get("low") or 0)
                    except (TypeError, ValueError):
                        continue
                    if qv < min_volume:
                        continue
                    rebound = (last / low - 1) * 100 if last > 0 and low > 0 else -999
                    if change < min_change and rebound < min_rebound:
                        continue
                    quality = universe.get((source, symbol), (0, "unknown", qv))[1]
                    # This is a research replay, not an executable universe.
                    # Include high-spread/thin movers so we can measure discovery recall;
                    # the scanner/Telegram gates still reject them for live entries.
                    if quality == "needs_data_review":
                        continue
                    score = max(change, rebound * 0.75)
                    auto_rows.append((score, qv, source, symbol))
            auto_rows.sort(reverse=True)
            seen = set(selected)
            for _, _, source, symbol in auto_rows:
                key = (source, symbol)
                if key not in seen:
                    selected.append(key)
                    seen.add(key)
                if len(selected) >= args.auto_top_gainers:
                    break

        if not selected:
            ap.error("provide eligible listed crypto --symbols or --auto-top-gainers")
        refs_by_source = {}
        for source, symbol in selected:
            if source not in refs_by_source:
                exchange = exchanges[source]
                now_ms = now_by_source[source]
                btc = {tf: fetch_all(exchange, "BTC/USDT", tf, args.lookback_days + (260 if tf == "1d" else 12), now_ms) for tf in S.TFS}
                eth = {tf: fetch_all(exchange, "ETH/USDT", tf, args.lookback_days + (260 if tf == "1d" else 12), now_ms) for tf in S.TFS}
                refs_by_source[source] = (btc, eth)
            btc, eth = refs_by_source[source]
            try:
                diagnose(exchanges[source], source, symbol, args, btc, eth, universe, now_by_source[source])
            except Exception as exc:
                print(f"{source}:{symbol}: ERROR {type(exc).__name__}: {exc}")
    finally:
        for source in owned:
            try:
                exchanges[source].close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
