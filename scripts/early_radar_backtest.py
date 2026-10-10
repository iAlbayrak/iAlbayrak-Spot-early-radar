"""Read-only historical evaluation of a deliberately simple early-move setup.

This is research, not a trading engine. It never submits orders. Signals use only
closed candles; entry is the next candle open. Results are descriptive and are
not evidence of future profitability.
"""
from __future__ import annotations

import csv
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path

import ccxt
import numpy as np
import pandas as pd
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from early_radar_shared import base_momentum_signal, obv_flow_columns

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = json.loads((ROOT / "config/settings.json").read_text(encoding="utf-8"))
RULES = json.loads((ROOT / "config/early_radar_rules.json").read_text(encoding="utf-8"))
REPORTS = ROOT / "reports"


def valid(value):
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def add_features(frame: pd.DataFrame) -> pd.DataFrame:
    d = frame.copy().reset_index(drop=True)
    close = d["close"]
    previous = close.shift(1)
    true_range = pd.concat(
        [d["high"] - d["low"], (d["high"] - previous).abs(), (d["low"] - previous).abs()],
        axis=1,
    ).max(axis=1)
    d["atr"] = true_range.rolling(14, min_periods=14).mean()
    d["ema20"] = close.ewm(span=20, adjust=False).mean()
    d["ema50"] = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    d["rsi"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    # Handle edge cases explicitly so monotonic rises do not become NaN/neutral.
    d.loc[(loss == 0) & (gain > 0), "rsi"] = 100
    d.loc[(gain == 0) & (loss > 0), "rsi"] = 0
    d.loc[(gain == 0) & (loss == 0), "rsi"] = 50
    # Exclude the signal candle from its own baseline to avoid diluting spikes.
    d["vol_avg"] = d["volume"].shift(1).rolling(20, min_periods=20).mean()
    d["rel_volume"] = d["volume"] / d["vol_avg"].replace(0, np.nan)
    # Prior resistance excludes the current candle to avoid look-ahead.
    d["prior_high"] = d["high"].shift(1).rolling(20, min_periods=20).max()
    obv = obv_flow_columns(d, 20)
    d["obv_flow_ratio"] = obv["obv_flow_ratio"]
    d["obv_price_return_pct"] = obv["obv_price_return_pct"]
    d["obv_accumulation_watch"] = obv["obv_accumulation_watch"]
    d["signal"] = [
        base_momentum_signal(row.close, row.ema20, row.ema50, row.rsi,
                             row.rel_volume, row.open, row.prior_high)
        for row in d.itertuples()
    ]
    return d



def fetch_paginated_ohlcv(exchange, symbol, timeframe, days, limit=1000):
    """Fetch bounded historical candles by since-pagination, deduplicate and sort."""
    timeframe_ms = int(exchange.parse_timeframe(timeframe) * 1000)
    end_ms = int(exchange.milliseconds())
    since = end_ms - int(days) * 24 * 60 * 60 * 1000
    rows = []
    cursor = since
    max_pages = max(1, math.ceil(days * 24 * 60 * 60 * 1000 / timeframe_ms / limit) + 2)
    for _ in range(max_pages):
        batch = exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=cursor, limit=limit)
        if not batch:
            break
        rows.extend(batch)
        newest = max(int(row[0]) for row in batch)
        next_cursor = newest + timeframe_ms
        if next_cursor <= cursor or newest + timeframe_ms >= end_ms or len(batch) < 2:
            break
        cursor = next_cursor
    unique = {int(row[0]): row for row in rows}
    return [unique[key] for key in sorted(unique) if key + timeframe_ms <= end_ms]


def evaluate_signal(d: pd.DataFrame, i: int, horizons: dict[str, int], fee_pct: float, slippage_pct: float):
    """Evaluate at next open. Same-candle stop/target ambiguity is counted as stop first."""
    entry_i = i + 1
    if entry_i >= len(d) or not valid(d.iloc[i]["atr"]) or float(d.iloc[i]["atr"]) <= 0:
        return []
    entry = float(d.iloc[entry_i]["open"])
    if entry <= 0:
        return []
    atr = float(d.iloc[i]["atr"])
    stop = entry - 1.5 * atr
    risk = entry - stop
    target = entry + 2.0 * risk
    if stop <= 0:
        return []
    cost_pct = 2.0 * (fee_pct + slippage_pct)
    rows = []
    for label, bars in horizons.items():
        end = min(entry_i + bars - 1, len(d) - 1)
        if end < entry_i:
            continue
        path = d.iloc[entry_i : end + 1]
        high_max = float(path["high"].max())
        low_min = float(path["low"].min())
        raw_close_return = (float(path.iloc[-1]["close"]) / entry - 1) * 100
        net_close_return = raw_close_return - cost_pct
        mfe = (high_max / entry - 1) * 100
        mae = (low_min / entry - 1) * 100
        # Large-upside research targets: evaluate the first high-touch and the
        # maximum adverse excursion before that touch (not a probability estimate).
        large_targets = {}
        for target_pct in (20, 30, 50):
            level = entry * (1 + target_pct / 100)
            hit_offset = next((offset for offset, candle in enumerate(path.itertuples(index=False), start=0)
                               if float(candle.high) >= level), None)
            if hit_offset is None:
                adverse = (float(path["low"].min()) / entry - 1) * 100
            else:
                adverse = (float(path.iloc[:hit_offset + 1]["low"].min()) / entry - 1) * 100
            large_targets[f"target_{target_pct}pct_hit"] = hit_offset is not None
            large_targets[f"target_{target_pct}pct_bars_to_hit"] = (hit_offset + 1) if hit_offset is not None else None
            large_targets[f"target_{target_pct}pct_mae_before_hit_pct"] = round(adverse, 4) if hit_offset is not None else None

        outcome = "neither"
        first_hit_bars = None
        for offset, candle in enumerate(path.itertuples(index=False), start=0):
            hit_stop = float(candle.low) <= stop
            hit_target = float(candle.high) >= target
            if hit_stop and hit_target:
                outcome, first_hit_bars = "stop_first_ambiguous", offset + 1
                break
            if hit_stop:
                outcome, first_hit_bars = "stop", offset + 1
                break
            if hit_target:
                outcome, first_hit_bars = "target", offset + 1
                break
        rows.append({
            "horizon": label,
            "entry_time_utc": datetime.fromtimestamp(int(d.iloc[entry_i]["ts"]) / 1000, tz=timezone.utc).isoformat(),
            "entry_price_next_open": entry,
            "stop_price_atr_1_5": stop,
            "target_price_2r": target,
            "raw_close_return_pct": round(raw_close_return, 4),
            "estimated_net_close_return_pct": round(net_close_return, 4),
            "mfe_pct": round(mfe, 4),
            "mae_pct": round(mae, 4),
            "target_stop_outcome": outcome,
            "bars_to_first_hit": first_hit_bars,
            "bars_available": len(path),
            "complete_horizon": len(path) == bars,
            **large_targets,
        })
    return rows


def realized_gross_return(row):
    """Return gross exit return for stop/target events; tolerate older summary fixtures."""
    entry = row.get("entry_price_next_open")
    if valid(entry) and float(entry) > 0:
        outcome = row.get("target_stop_outcome")
        if outcome == "target" and valid(row.get("target_price_2r")):
            return (float(row["target_price_2r"]) / float(entry) - 1) * 100
        if outcome in {"stop", "stop_first_ambiguous"} and valid(row.get("stop_price_atr_1_5")):
            return (float(row["stop_price_atr_1_5"]) / float(entry) - 1) * 100
    return float(row.get("raw_close_return_pct", row.get("estimated_net_close_return_pct", 0.0)))


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "complete_horizon_n": 0}
    # Do not let right-censored recent signals contaminate fixed-horizon returns
    # or the target/stop outcome rates for that horizon.
    complete = [r for r in rows if r["complete_horizon"]]
    result = {"n": len(rows), "complete_horizon_n": len(complete),
              "incomplete_horizon_n": len(rows) - len(complete)}
    if not complete:
        result["warning"] = "No complete observations for this horizon; metrics omitted."
        return result
    values = np.array([float(r["estimated_net_close_return_pct"]) for r in complete], dtype=float)
    outcomes = [r["target_stop_outcome"] for r in complete]
    result.update({
        "mean_net_close_return_pct": round(float(values.mean()), 4),
        "median_net_close_return_pct": round(float(np.median(values)), 4),
        "positive_net_close_return_pct": round(float((values > 0).mean() * 100), 2),
        "mean_mfe_pct": round(float(np.mean([r["mfe_pct"] for r in complete])), 4),
        "mean_mae_pct": round(float(np.mean([r["mae_pct"] for r in complete])), 4),
        "cost_sensitivity": {
            f"round_trip_cost_{2 * (fee + slip):.2f}pct": {
                "mean_net_close_return_pct": round(float(np.mean([
                    (float(r["raw_close_return_pct"]) if valid(r.get("raw_close_return_pct"))
                     else float(r["estimated_net_close_return_pct"]) + 2 * (
                         float(RULES.get("backtest_fee_pct_per_side", 0.1))
                         + float(RULES.get("backtest_slippage_pct_per_side", 0.1))
                     )) - 2 * (fee + slip)
                    for r in complete
                ])), 4),
                "positive_net_return_pct": round(100 * float(np.mean([
                    (float(r["raw_close_return_pct"]) if valid(r.get("raw_close_return_pct"))
                     else float(r["estimated_net_close_return_pct"]) + 2 * (
                         float(RULES.get("backtest_fee_pct_per_side", 0.1))
                         + float(RULES.get("backtest_slippage_pct_per_side", 0.1))
                     )) - 2 * (fee + slip) > 0
                    for r in complete
                ])), 2),
            }
            for slip in (0.1, 0.3, 0.5, 1.0)
            for fee in (float(RULES.get("backtest_fee_pct_per_side", 0.1)),)
        },
        "stop_target_cost_sensitivity": {
            f"slippage_{slip:.1f}pct_per_side": {
                "mean_net_realized_return_pct": round(float(np.mean([
                    realized_gross_return(r) - 2 * (float(RULES.get("backtest_fee_pct_per_side", 0.1)) + slip)
                    for r in complete
                ])), 4),
                "positive_net_realized_return_pct": round(100 * float(np.mean([
                    realized_gross_return(r) - 2 * (float(RULES.get("backtest_fee_pct_per_side", 0.1)) + slip) > 0
                    for r in complete
                ])), 2)
            } for slip in (0.1, 0.3, 0.5, 1.0)
        },
        "target_first_pct": round(100 * sum(x == "target" for x in outcomes) / len(complete), 2),
        "stop_first_or_ambiguous_pct": round(100 * sum(x in {"stop", "stop_first_ambiguous"} for x in outcomes) / len(complete), 2),
        "neither_hit_pct": round(100 * sum(x == "neither" for x in outcomes) / len(complete), 2),
        "large_upside_targets": {
            f"+{target_pct}%": {
                "hit_count": sum(bool(r.get(f"target_{target_pct}pct_hit")) for r in complete),
                "hit_rate_pct": round(100 * sum(bool(r.get(f"target_{target_pct}pct_hit")) for r in complete) / len(complete), 2),
                "median_bars_to_hit_when_hit": (
                    round(float(np.median([r[f"target_{target_pct}pct_bars_to_hit"] for r in complete
                                           if r.get(f"target_{target_pct}pct_hit")])), 2)
                    if any(r.get(f"target_{target_pct}pct_hit") for r in complete) else None
                ),
                "mean_mae_before_target_pct_when_hit": (
                    round(float(np.mean([r[f"target_{target_pct}pct_mae_before_hit_pct"] for r in complete
                                         if r.get(f"target_{target_pct}pct_hit")])), 4)
                    if any(r.get(f"target_{target_pct}pct_hit") for r in complete) else None
                ),
            }
            for target_pct in (20, 30, 50)
        },
        "warning": "Metrics use complete horizons only. Large-upside target touches are based on candle highs, do not imply executable fills or probability, and use conservative first-touch timing only at candle resolution. Pooled overlapping symbol observations are not independent; inspect sample size and walk-forward split.",
    })
    return result


def main():
    REPORTS.mkdir(parents=True, exist_ok=True)
    ex = getattr(ccxt, SETTINGS["exchange"])({
        "enableRateLimit": True, "timeout": 30000, "options": {"defaultType": "spot"}
    })
    errors, signal_rows = [], []
    try:
        markets = ex.load_markets()
        tickers = ex.fetch_tickers()
        universe_path = REPORTS / "spot_quality_universe.csv"
        if not universe_path.exists():
            raise FileNotFoundError("Run scripts/quality_screen.py first.")
        universe = list(csv.DictReader(universe_path.open(encoding="utf-8")))
        universe = [r for r in universe if r.get("symbol") in markets and r.get("symbol") in tickers]
        universe.sort(key=lambda r: float(r.get("quote_volume_24h_usdt") or 0), reverse=True)
        # Keep the first run bounded; broad coverage comes after this method is validated.
        selected = [r for r in universe if r.get("symbol") not in {"BTC/USDT", "ETH/USDT"}][
            : int(RULES.get("backtest_max_symbols", 15))
        ]
        horizons = {"6h": 6, "24h": 24, "3d": 72, "7d": 168}
        fee_pct = float(RULES.get("backtest_fee_pct_per_side", 0.1))
        slippage_pct = float(RULES.get("backtest_slippage_pct_per_side", 0.1))
        min_gap = int(RULES.get("backtest_min_signal_gap_bars", 24))
        lookback = int(RULES.get("backtest_ohlcv_limit", 1000))
        history_days = int(RULES.get("backtest_history_days", 1095))
        random_baseline_rows = []
        rng = random.Random(20261010)
        for n, item in enumerate(selected, 1):
            symbol = item["symbol"]
            try:
                raw = fetch_paginated_ohlcv(ex, symbol, "1h", history_days, limit=lookback)
                if not raw or len(raw) < 250:
                    errors.append({"symbol": symbol, "error": "insufficient_1h_history", "candles": len(raw or [])})
                    continue
                d = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
                # Drop the current, still-open candle and malformed rows.
                d = d[d["ts"] + 3_600_000 <= ex.milliseconds()].copy()
                for col in ["open", "high", "low", "close", "volume"]:
                    d[col] = pd.to_numeric(d[col], errors="coerce")
                d = d.dropna().drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
                d = add_features(d)
                indices = [int(i) for i in np.flatnonzero(d["signal"].fillna(False).to_numpy())]
                kept, last_i = [], -min_gap
                for i in indices:
                    # Match the baseline to retained events, not clustered raw trigger bars.
                    if i - last_i >= min_gap:
                        kept.append(i)
                        last_i = i
                # Matched-count random-entry baseline, spaced and with complete 7d horizon.
                # Use the same event count after signal de-clustering, not the raw trigger count.
                max_horizon = max(horizons.values())
                eligible_random = list(range(200, max(200, len(d) - max_horizon - 1)))
                rng.shuffle(eligible_random)
                random_kept = []
                for candidate_i in eligible_random:
                    if all(abs(candidate_i - prev) >= min_gap for prev in random_kept):
                        random_kept.append(candidate_i)
                    if len(random_kept) >= len(kept):
                        break
                for random_i in sorted(random_kept):
                    for row in evaluate_signal(d, random_i, horizons, fee_pct, slippage_pct):
                        row.update({
                            "symbol": symbol,
                            "signal_time_utc": datetime.fromtimestamp(int(d.iloc[random_i]["ts"]) / 1000, tz=timezone.utc).isoformat(),
                            "baseline_type": "matched_count_random_entry",
                        })
                        random_baseline_rows.append(row)
                split_idx = int(len(d) * 0.7)
                # Fixed-parameter rolling out-of-sample folds assess stability, not optimization.
                wf_start = int(len(d) * 0.40)
                wf_span = max(1, len(d) - wf_start)
                split_ts = int(d.iloc[split_idx]["ts"])
                for i in kept:
                    evaluated = evaluate_signal(d, i, horizons, fee_pct, slippage_pct)
                    for row in evaluated:
                        is_train = int(d.iloc[i]["ts"]) < split_ts
                        horizon_bars = horizons[row["horizon"]]
                        # Purge training observations whose evaluation window reaches into test data.
                        purged = bool(is_train and (i + horizon_bars) >= split_idx)
                        fold_no = min(4, max(1, int((i - wf_start) / wf_span * 4) + 1)) if i >= wf_start else 0
                        row.update({
                            "symbol": symbol,
                            "signal_time_utc": datetime.fromtimestamp(int(d.iloc[i]["ts"]) / 1000, tz=timezone.utc).isoformat(),
                            "split": "train" if is_train else "test",
                            "split_purged": purged,
                            "walk_forward_fold": f"oos_fold_{fold_no}" if fold_no else "warmup_train",
                            "obv_flow_ratio_at_signal": float(d.iloc[i]["obv_flow_ratio"]) if valid(d.iloc[i]["obv_flow_ratio"]) else None,
                            "obv_accumulation_watch_at_signal": bool(d.iloc[i]["obv_accumulation_watch"]),
                        })
                        signal_rows.append(row)
            except Exception as exc:
                errors.append({"symbol": symbol, "error": f"{type(exc).__name__}: {exc}"})
            print(f"BACKTEST_PROGRESS={n}/{len(selected)}")
    finally:
        try:
            ex.close()
        except Exception:
            pass

    metrics = {}
    for split in ["all", "train", "test"]:
        metrics[split] = {}
        for horizon in ["6h", "24h", "3d", "7d"]:
            subset = [r for r in signal_rows if r["horizon"] == horizon and (split == "all" or r["split"] == split) and not (split == "train" and r.get("split_purged", False))]
            metrics[split][horizon] = summarize(subset)
    report = {
        "project": SETTINGS["project_name"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "read_only_historical_research_no_trading",
        "exchange": SETTINGS["exchange"],
        "timeframe": "1h",
        "symbols_with_data": len(set(r["symbol"] for r in signal_rows)),
        "signal_events": len({(r["symbol"], r["signal_time_utc"]) for r in signal_rows}),
        "fee_pct_per_side": fee_pct,
        "slippage_pct_per_side": slippage_pct,
        "entry_model": "next candle open after a closed-candle signal",
        "signal_definition": "close>EMA20>EMA50; RSI 45-68; relative volume >=1.5; green candle; close within 2.5% of prior 20-candle high",
        "exit_model": "descriptive horizon returns plus first touch of 1.5 ATR stop or 2R target; same-candle both-hit is conservatively classified as stop first",
        "walk_forward_split": "first 70% of each symbol's fetched history is train; last 30% is test, by signal timestamp; training observations whose horizon crosses the split boundary are purged from train metrics",
        "train_boundary_purged_rows": sum(bool(r.get("split_purged")) for r in signal_rows),
        "cost_sensitivity_assumptions": "Reports mean/positive net close returns under 0.1% fee per side and 0.1%, 0.3%, 0.5%, 1.0% slippage per side; these are scenarios, not measured fills.",
        "metrics": metrics,
        "random_entry_baseline": {
            horizon: summarize([row for row in random_baseline_rows if row["horizon"] == horizon])
            for horizon in ["6h", "24h", "3d", "7d"]
        },
        "random_entry_baseline_events": len({(r["symbol"], r["signal_time_utc"]) for r in random_baseline_rows}),
        "historical_coverage_days_requested": history_days,
        "rolling_out_of_sample_fixed_signal_metrics": {
            f"oos_fold_{fold}": {horizon: summarize([row for row in signal_rows if row.get("walk_forward_fold") == f"oos_fold_{fold}" and row["horizon"] == horizon]) for horizon in ["6h", "24h", "3d", "7d"]}
            for fold in range(1, 5)
        },
        "obv_accumulation_research": {
            "signal_definition": "20-candle signed OHLCV volume / total volume >= 0.20 while 20-candle price return is between -2% and +4%",
            "events_on_baseline_signals": len({(row["symbol"], row["signal_time_utc"]) for row in signal_rows if row.get("obv_accumulation_watch_at_signal")}),
            "note": "OBV-style proxy only; not trade-level CVD and not proof of accumulation. Included as a reported feature, not used to change the baseline trigger."
        },
        "errors_count": len(errors),
        "errors": errors,
        "signals": signal_rows,
        "limitations": [
            "This is a first-pass, narrow-universe historical screen, not a validated strategy.",
            "The available exchange candle window and selected liquid symbols limit sample size and create survivorship/selection bias.",
            "Signals can overlap across symbols and market regimes; observations are not independent.",
            "Fees/slippage are configurable assumptions, not measured fills; spread and market impact are not reconstructed historically.",
            "Rolling out-of-sample folds report fixed-parameter stability only; no parameter optimization is performed, and this is not full walk-forward optimization.",
            "The OBV-style signed-volume feature is a proxy from candle direction and volume, not trade-level CVD or proof of accumulation.",
            "No orders are submitted and no trading credentials are used.",
        ],
        "trading_enabled": False,
        "telegram_enabled": False,
    }
    (REPORTS / "early_radar_backtest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    fields = list(signal_rows[0]) if signal_rows else ["symbol", "signal_time_utc", "split", "horizon", "estimated_net_close_return_pct"]
    with (REPORTS / "early_radar_backtest_signals.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(signal_rows)
    print(f"BACKTEST_SYMBOLS_WITH_SIGNALS={report['symbols_with_data']}")
    print(f"BACKTEST_SIGNAL_EVENTS={report['signal_events']}")
    print(f"BACKTEST_ERRORS={len(errors)}")
    print("TRADING_ENABLED=false")
    print("TELEGRAM_ENABLED=false")
    print("REPORTS=reports/early_radar_backtest.json,reports/early_radar_backtest_signals.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
