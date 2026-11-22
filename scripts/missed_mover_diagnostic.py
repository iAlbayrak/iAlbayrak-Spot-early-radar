#!/usr/bin/env python3
"""Read-only point-in-time replay to diagnose missed spot movers.

Examples:
  python scripts/missed_mover_diagnostic.py --symbols PEPE/USDT,WIF/USDT
  python scripts/missed_mover_diagnostic.py --auto-top-gainers 15
No exchange credentials or orders are used. Historical bid/ask is approximated.
"""
from __future__ import annotations
import argparse, csv, sys
from collections import Counter
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import early_radar_scan as S
from market_universe import is_non_crypto_wrapped_symbol
import telegram_notify as N

TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
MAIN_BO = ("approaching", "confirmed", "retest_watch")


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
    p = S.ROOT / "reports/spot_quality_universe.csv"
    if not p.exists():
        return {}
    with p.open(encoding="utf-8") as f:
        rows = sorted(csv.DictReader(f), key=lambda r: float(r.get("quote_volume_24h_usdt") or 0), reverse=True)
    return {r["symbol"]: (i + 1, r.get("quality_class", "unknown"), r.get("quote_volume_24h_usdt")) for i, r in enumerate(rows)}


def diagnose(ex, symbol, args, btc, eth, universe, now_ms):
    print("=" * 88, symbol)
    info = universe.get(symbol)
    if info:
        rank, qclass, vol = info
        print(f"Universe snapshot: volume rank {rank}, quality={qclass}, quoteVolume={vol}")
        print("Historical scan membership is not stored; current volume rank cannot prove whether this symbol was scanned then.")
    else:
        qclass = "unknown"
        print("Universe: not found in current quality CSV (may be new/listing/filtered)")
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
        r = S.analyse(symbol, fs, {"bid": price*(1-half_spread), "ask": price*(1+half_spread)}, qclass, regimes_at(btc, eth, t_ms))
        records.append({
            "time_utc": pd.Timestamp(t_ms, unit="ms", tz="UTC").isoformat(),
            "hours_from_trough": round((int(ts)-t0)/TF_MS["1h"], 1),
            "pct_from_trough": round(100*(price/p0-1), 2),
            "main_score": r.get("score"), "early_score": r.get("early_watch_score"),
            "breakout_state": r.get("breakout_state"), "target20_room": r.get("target_20_potential_eligible"),
            "trend_4h": r.get("trend_4h"), "trend_1d": r.get("trend_1d"),
            "rising_lows_4h": r.get("rising_lows_4h"), "rising_highs_4h": r.get("rising_highs_4h"),
            "stop_pct": r.get("structural_risk_pct"), "risk_flags": r.get("risk_flags"),
            "status": r.get("status"), "early_watch": r.get("early_watch_candidate"),
            "early_entry_ready": r.get("early_entry_ready"),
            "telegram_candidate": bool(N.build_alert_rows({"candidates": [r] if r.get("status") == "watch_candidate" else []})),
            "alert_phase": r.get("alert_phase"),
        })
    if not records:
        print("No replay rows (history too short)")
        return
    df = pd.DataFrame(records)
    for label, subset in (("before move", df[df.hours_from_trough < 0]), ("during move", df[df.hours_from_trough >= 0])):
        if subset.empty:
            continue
        print(f"{label}: points={len(subset)}, early-watch={subset.early_watch.fillna(False).mean():.0%}, TP20-room={subset.target20_room.fillna(False).mean():.0%}, main candidates={(subset.status == 'watch_candidate').mean():.0%}")
    for col, label in (("early_watch", "first internal early watch"), ("early_entry_ready", "first actionable early entry"), ("status", "first structural candidate"), ("telegram_candidate", "first Telegram-eligible setup")):
        hits = df[df[col].fillna(False)] if col in {"early_watch", "early_entry_ready", "telegram_candidate"} else df[df[col] == "watch_candidate"]
        if hits.empty:
            print(label + ": NEVER")
        else:
            row = hits.iloc[0]
            print(f"{label}: {row.hours_from_trough:+.0f}h from trough, move already +{row.pct_from_trough:.1f}%")
    flags = Counter(flag.strip() for item in df.risk_flags.fillna("") for flag in str(item).split(";") if flag.strip())
    if flags:
        print("Frequent flags:", ", ".join(f"{k}={v}" for k, v in flags.most_common(8)))
    out = S.REPORTS / f"missed_mover_replay_{symbol.replace('/', '_')}.csv"
    S.REPORTS.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print("CSV:", out)


def main(ex=None, argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbols", default="")
    ap.add_argument("--auto-top-gainers", type=int, default=0)
    ap.add_argument("--lookback-days", type=float, default=14)
    ap.add_argument("--pre-hours", type=int, default=72)
    ap.add_argument("--step-hours", type=int, default=3)
    ap.add_argument("--assume-spread-pct", type=float, default=0.1)
    args = ap.parse_args(argv)
    if ex is None:
        ex = getattr(S.ccxt, S.SETTINGS["exchange"])({"enableRateLimit": True, "timeout": 30000, "options": {"defaultType": "spot"}})
    now_ms = ex.milliseconds()
    symbols = [x.strip() for x in args.symbols.split(",") if x.strip() and not is_non_crypto_wrapped_symbol(x.strip())]
    if args.auto_top_gainers:
        tickers = ex.fetch_tickers()
        gainers = [(t.get("percentage") or -999, sym) for sym, t in tickers.items()
                   if sym.endswith("/USDT") and not is_non_crypto_wrapped_symbol(sym) and (t.get("quoteVolume") or 0) > 50_000]
        symbols.extend(sym for _, sym in sorted(gainers, reverse=True)[:args.auto_top_gainers] if sym not in symbols)
    if not symbols:
        ap.error("provide eligible crypto --symbols or --auto-top-gainers")
    btc = {tf: fetch_all(ex, "BTC/USDT", tf, args.lookback_days + (260 if tf == "1d" else 12), now_ms) for tf in S.TFS}
    eth = {tf: fetch_all(ex, "ETH/USDT", tf, args.lookback_days + (260 if tf == "1d" else 12), now_ms) for tf in S.TFS}
    universe = load_universe()
    for symbol in symbols:
        try:
            diagnose(ex, symbol, args, btc, eth, universe, now_ms)
        except Exception as exc:
            print(f"{symbol}: ERROR {type(exc).__name__}: {exc}")
    try:
        ex.close()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
