"""Point-in-time discovery replay primitives; no exchange or Telegram side effects."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import math
import pandas as pd

TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}

def rolling_change_pct(current_price, history, now_ms: int, lookback_days: float = 7.0,
                       min_lookback_days: float = 5.0, max_lookback_days: float = 8.0):
    """Point-in-time return versus a closed daily close 5-8 days old."""
    try:
        current = float(current_price)
        if not math.isfinite(current) or current <= 0:
            return None
        now_ms = int(now_ms)
    except (TypeError, ValueError):
        return None
    target = now_ms - int(float(lookback_days) * TF_MS["1d"])
    oldest = now_ms - int(float(max_lookback_days) * TF_MS["1d"])
    newest = now_ms - int(float(min_lookback_days) * TF_MS["1d"])
    candidates = []
    for item in history or []:
        try:
            ts, close = int(item["timestamp_ms"]), float(item["close"])
            if oldest <= ts <= newest and math.isfinite(close) and close > 0:
                candidates.append((abs(ts - target), ts, close))
        except (KeyError, TypeError, ValueError):
            continue
    if not candidates:
        return None
    reference = min(candidates, key=lambda row: (row[0], row[1]))[2]
    return round((current / reference - 1.0) * 100.0, 4)


def rolling_peak_from_trough_pct(history, now_ms: int, lookback_days: float = 7.0,
                                 min_coverage_days: float = 5.0):
    """Conservative sequential low-to-later-high excursion; avoids same-candle ordering bias."""
    try:
        now_ms = int(now_ms)
        cutoff = now_ms - int(float(lookback_days) * TF_MS["1d"])
        min_start = now_ms - int(float(min_coverage_days) * TF_MS["1d"])
    except (TypeError, ValueError):
        return None
    records = []
    for item in history or []:
        try:
            ts, high, low = int(item["timestamp_ms"]), float(item["high"]), float(item["low"])
            if cutoff <= ts <= now_ms and math.isfinite(high) and math.isfinite(low) and high >= low > 0:
                records.append((ts, high, low))
        except (KeyError, TypeError, ValueError):
            continue
    records.sort(key=lambda row: row[0])
    if len(records) < 6 or records[0][0] > min_start:
        return None
    running_low = None
    best = 0.0
    for _, high, low in records:
        if running_low is not None:
            best = max(best, (high / running_low - 1.0) * 100.0)
        running_low = low if running_low is None else min(running_low, low)
    return round(best, 4) if best > 0 else None


def update_symbol_price_history(existing, samples, now_ms: int, max_age_days: float = 10.0):
    """Merge closed daily OHLC samples into a bounded per-exchange, per-symbol archive."""
    cutoff = int(now_ms) - int(float(max_age_days) * TF_MS["1d"])
    history = {}
    if isinstance(existing, Mapping):
        for key, values in existing.items():
            kept = []
            for item in values if isinstance(values, list) else []:
                try:
                    ts, close = int(item["timestamp_ms"]), float(item["close"])
                    high, low = float(item.get("high", close)), float(item.get("low", close))
                    if ts >= cutoff and math.isfinite(close) and close > 0 and math.isfinite(high) and math.isfinite(low) and high >= low > 0:
                        kept.append({"timestamp_ms": ts, "close": close, "high": high, "low": low})
                except (KeyError, TypeError, ValueError):
                    continue
            if kept:
                history[str(key)] = kept
    for item in samples or []:
        try:
            symbol = str(item["symbol"]).strip()
            source = str(item["exchange_source"]).strip()
            ts, close = int(item["timestamp_ms"]), float(item["close"])
            high, low = float(item["high"]), float(item["low"])
            if not symbol or not source or ts < cutoff or not all(math.isfinite(v) for v in (close, high, low)) or close <= 0 or high < low or low <= 0:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        key = f"{source}:{symbol}"
        rows = history.setdefault(key, [])
        row = {"timestamp_ms": ts, "close": close, "high": high, "low": low}
        rows = [old for old in rows if int(old["timestamp_ms"]) != ts]
        rows.append(row)
        history[key] = sorted(rows, key=lambda value: value["timestamp_ms"])[-10:]
    return history



def build_scan_universe_audit(rows, selected, slot: int, priority_limit: int = 0, discovery_limit: int = 0):
    """Return one auditable row per eligible ticker without changing selection."""
    selected_ids = {id(row) for row in selected}
    ordered = list(rows)
    priority = [r for r in ordered if str(r.get("priority_scan", "")).lower() in {"1", "true", "yes"}]
    priority.sort(key=lambda r: (
        float(r.get("priority_score") or r.get("change_24h_pct") or 0),
        float(r.get("quote_volume_24h_usdt") or 0),
    ), reverse=True)
    priority_ids = {id(r) for r in priority[:max(0, int(priority_limit))]}
    selected_priority_ids = priority_ids & selected_ids
    discovery = [r for r in ordered if id(r) not in priority_ids and str(r.get("discovery_scan", "")).lower() in {"1", "true", "yes"}]
    discovery.sort(key=lambda r: (float(r.get("discovery_score") or 0), float(r.get("quote_volume_24h_usdt") or 0)), reverse=True)
    discovery_ids = {id(r) for r in discovery[:max(0, int(discovery_limit))]}
    selected_discovery_ids = discovery_ids & selected_ids
    audit = []
    for rank, row in enumerate(ordered, 1):
        chosen = id(row) in selected_ids
        is_priority = id(row) in selected_priority_ids
        is_discovery = id(row) in selected_discovery_ids
        audit.append({
            "symbol": row.get("symbol"),
            "exchange_source": row.get("exchange_source"),
            "universe_rank_by_quote_volume": rank,
            "quote_volume_24h_usdt": row.get("quote_volume_24h_usdt"),
            "change_24h_pct": row.get("change_24h_pct"),
            "change_7d_pct": row.get("change_7d_pct"),
            "peak_from_trough_7d_pct": row.get("peak_from_trough_7d_pct"),
            "rebound_from_24h_low_pct": row.get("rebound_from_24h_low_pct"),
            "priority_scan": row.get("priority_scan"),
            "priority_score": row.get("priority_score"),
            "discovery_scan": row.get("discovery_scan"),
            "discovery_score": row.get("discovery_score"),
            "scan_rotation_slot": int(slot),
            "selected_for_ohlcv": chosen,
            "selection_bucket": (
                "priority" if is_priority else
                "discovery_mover" if is_discovery else
                "core_or_rotation" if chosen else
                "outside_250_budget"
            ),
        })
    return audit



def build_ohlcv_snapshot_rows(symbol: str, exchange_source: str,
                              frames: Mapping[str, pd.DataFrame],
                              snapshot_slot_utc: int) -> list[dict]:
    """Serialize already-fetched closed OHLCV candles for daily research archives."""
    rows = []
    for timeframe in ("1h", "4h", "1d"):
        frame = frames.get(timeframe)
        if frame is None or frame.empty:
            continue
        for candle in frame.itertuples(index=False):
            rows.append({
                "snapshot_slot_utc": int(snapshot_slot_utc),
                "symbol": symbol,
                "exchange_source": exchange_source,
                "timeframe": timeframe,
                "ts": int(candle.ts),
                "open": float(candle.open),
                "high": float(candle.high),
                "low": float(candle.low),
                "close": float(candle.close),
                "volume": float(candle.volume),
            })
    return rows

def _closed_at(frame: pd.DataFrame, timeframe: str, timestamp_ms: int) -> pd.DataFrame:
    """Only expose candles whose close time is at or before the decision time."""
    if timeframe not in TF_MS or frame is None or frame.empty:
        return pd.DataFrame(columns=getattr(frame, "columns", []))
    return frame.loc[frame["ts"].astype("int64") + TF_MS[timeframe] <= int(timestamp_ms)].copy().reset_index(drop=True)


def forward_outcome(hourly: pd.DataFrame, decision_ms: int, entry_price: float,
                    horizon_hours: int) -> dict:
    """Measure close return, MFE and MAE strictly after the decision timestamp."""
    end_ms = int(decision_ms) + int(horizon_hours) * TF_MS["1h"]
    future = hourly.loc[
        (hourly["ts"].astype("int64") >= int(decision_ms))
        & (hourly["ts"].astype("int64") + TF_MS["1h"] <= end_ms)
    ]
    if future.empty or not math.isfinite(float(entry_price)) or float(entry_price) <= 0:
        return {"observations": 0, "horizon_complete": False,
                "close_return_pct": None, "mfe_pct": None, "mae_pct": None}
    future = future.sort_values("ts", kind="stable")
    entry = float(entry_price)
    # Do not treat a truncated archive as a completed 7/14/30-day outcome.
    horizon_complete = bool(
        len(future) >= int(horizon_hours)
        and int(future.iloc[0]["ts"]) <= int(decision_ms) + TF_MS["1h"]
        and int(future.iloc[-1]["ts"]) + TF_MS["1h"] >= end_ms
    )
    last_close = float(future.iloc[-1]["close"])
    result = {
        "observations": int(len(future)),
        "horizon_complete": horizon_complete,
        "close_return_pct": round((last_close / entry - 1) * 100, 4),
        "mfe_pct": round((float(future["high"].max()) / entry - 1) * 100, 4),
        "mae_pct": round((float(future["low"].min()) / entry - 1) * 100, 4),
    }
    # Label each upside objective separately and record how early it was reached.
    # The adverse excursion is measured only up to the first target-touch candle.
    ordered = future.sort_values("ts", kind="stable")
    for threshold in (18, 20, 45, 50, 100, 200):
        target_price = entry * (1.0 + threshold / 100.0)
        hits = ordered.loc[pd.to_numeric(ordered["high"], errors="coerce") >= target_price]
        prefix = f"target_{threshold}"
        if hits.empty:
            result[f"{prefix}_hit"] = False
            result[f"{prefix}_first_hit_hours"] = None
            result[f"{prefix}_mae_before_hit_pct"] = None
        else:
            first = hits.iloc[0]
            through_hit = ordered.loc[ordered["ts"] <= first["ts"]]
            result[f"{prefix}_hit"] = True
            result[f"{prefix}_first_hit_hours"] = max(
                1, int((int(first["ts"]) + TF_MS["1h"] - int(decision_ms)) / TF_MS["1h"])
            )
            result[f"{prefix}_mae_before_hit_pct"] = round(
                (float(through_hit["low"].min()) / entry - 1.0) * 100.0, 4
            )
    return result



def select_independent_gate_episodes(
    frame: pd.DataFrame,
    gate_column: str,
    min_gap_hours: float = 168.0,
    time_column: str = "time_utc",
    symbol_column: str = "symbol",
    exchange_column: str = "exchange_source",
) -> pd.DataFrame:
    """Select the first qualifying decision in each non-overlapping symbol episode.

    Episodes are separated by a minimum elapsed-time gap, independently for each
    exchange/symbol pair. This is a reporting aid: it does not alter scanner gates
    or imply that episodes are statistically independent market observations.
    """
    required = {gate_column, time_column, symbol_column, exchange_column}
    if frame is None or frame.empty or not required.issubset(frame.columns):
        return frame.iloc[0:0].copy() if isinstance(frame, pd.DataFrame) else pd.DataFrame()
    try:
        gap_ms = float(min_gap_hours) * TF_MS["1h"]
    except (TypeError, ValueError):
        raise ValueError("min_gap_hours must be a positive finite number")
    if not math.isfinite(gap_ms) or gap_ms <= 0:
        raise ValueError("min_gap_hours must be a positive finite number")
    candidates = frame.loc[frame[gate_column].fillna(False).astype(bool)].copy()
    if candidates.empty:
        return candidates
    candidates["_episode_time"] = pd.to_datetime(candidates[time_column], utc=True, errors="coerce")
    candidates = candidates.dropna(subset=["_episode_time"])
    selected = []
    for _, group in candidates.groupby([exchange_column, symbol_column], dropna=False, sort=True):
        group = group.sort_values("_episode_time", kind="stable")
        last_selected_ms = None
        for index, row in group.iterrows():
            current_ms = int(row["_episode_time"].value // 1_000_000)
            if last_selected_ms is None or current_ms - last_selected_ms >= gap_ms:
                selected.append(index)
                last_selected_ms = current_ms
    return frame.loc[selected].copy() if selected else frame.iloc[0:0].copy()


def research_discovery_variants(result: Mapping) -> dict:
    """Evaluate one-factor research variants without changing live scanner gates.

    The daily-relaxed variant removes only the daily-trend veto. The broad
    variant separately tests a modestly wider RSI/4h-return envelope. Both
    retain the 4h trend, non-extension and execution-quality exclusions.
    These are discovery labels for offline evaluation, never entry signals.
    """
    score = result.get("early_watch_score")
    try:
        score_ok = score is not None and float(score) >= 12
    except (TypeError, ValueError):
        score_ok = False
    trend_4h = result.get("trend_4h")
    trend_1d = result.get("trend_1d")
    rsi = result.get("rsi_1h")
    ret_1h = result.get("return_1h_pct")
    ret_4h = result.get("return_4h_pct")
    quality = result.get("quality_class", "unknown")
    breakout_state = result.get("breakout_state")
    try:
        rsi = float(rsi)
    except (TypeError, ValueError):
        rsi = float("nan")
    try:
        ret_1h = float(ret_1h)
    except (TypeError, ValueError):
        ret_1h = float("nan")
    try:
        ret_4h = float(ret_4h)
    except (TypeError, ValueError):
        ret_4h = float("nan")
    quality_ok = quality not in {"high_execution_risk", "needs_data_review", "unknown"}
    not_extended = (
        breakout_state != "confirmed_extended"
        and not (math.isfinite(ret_1h) and abs(ret_1h) > 12.0)
        and not (math.isfinite(ret_4h) and ret_4h >= 20.0)
    )
    common = bool(score_ok and trend_4h in {"bullish", "mixed"} and quality_ok and not_extended)
    current_gate = bool(
        common and trend_1d in {"bullish", "mixed", "unknown"}
        and math.isfinite(rsi) and 40.0 <= rsi <= 68.0
        and (not math.isfinite(ret_4h) or ret_4h > -8.0)
    )
    daily_relaxed = bool(
        common and math.isfinite(rsi) and 40.0 <= rsi <= 68.0
        and (not math.isfinite(ret_4h) or ret_4h > -8.0)
    )
    wider_momentum = bool(
        common and trend_1d in {"bullish", "mixed", "unknown"}
        and math.isfinite(rsi) and 35.0 <= rsi <= 72.0
        and (not math.isfinite(ret_4h) or ret_4h > -12.0)
    )
    room = result.get("nearest_overhead_resistance_room_pct")
    stop_risk = result.get("structural_risk_pct")
    spread = result.get("spread_pct")
    entry_price = result.get("price_last_closed_1h")
    tp1 = (result.get("take_profit_plan") or {}).get("tp1_reference")
    evidence_count = result.get("preparation_evidence_count")
    structure = result.get("structure_health") or {}
    structure_state = structure.get("state") if isinstance(structure, Mapping) else None
    try:
        room, stop_risk, spread = float(room), float(stop_risk), float(spread)
        entry_price, tp1 = float(entry_price), float(tp1)
        evidence_count = int(evidence_count)
        room_rr = ((tp1 / entry_price - 1.0) * 100.0 / stop_risk
                   if entry_price > 0 and tp1 > entry_price and stop_risk > 0 else float("nan"))
    except (TypeError, ValueError, ZeroDivisionError):
        room, stop_risk, spread, room_rr, evidence_count = (
            float("nan"), float("nan"), float("nan"), float("nan"), 0
        )
    resistance_room_8_12 = bool(
        score_ok and trend_4h in {"bullish", "mixed"} and quality_ok and not_extended
        and (not math.isfinite(ret_4h) or ret_4h > -8.0)
        and math.isfinite(room) and 8.0 < room <= 12.0
        and evidence_count >= 2
        and math.isfinite(stop_risk) and 0 < stop_risk <= 10.0
        and math.isfinite(spread) and spread <= 0.5
        and structure_state in {"healthy", "caution"}
        and math.isfinite(room_rr) and room_rr >= 1.5
    )
    # Research-only quiet-base variant: deliberately looks for a calmer
    # pre-ignition profile instead of chasing already expanding 1h/4h candles.
    # It is evaluated offline and never changes live alert or entry gates.
    early_base_reclaim = bool(
        score_ok and trend_4h in {"bullish", "mixed"} and quality_ok and not_extended
        and math.isfinite(rsi) and 38.0 <= rsi <= 62.0
        and math.isfinite(ret_1h) and -2.0 <= ret_1h <= 1.5
        and math.isfinite(ret_4h) and -6.0 <= ret_4h <= 4.0
        and evidence_count >= 2
        and structure_state in {"healthy", "caution"}
        and math.isfinite(spread) and spread <= 0.75
        and math.isfinite(stop_risk) and 0 < stop_risk <= 12.0
        and math.isfinite(room) and 2.0 <= room <= 15.0
    )
    return {
        "research_gate_spot_bottoming": bool(result.get("spot_bottoming_candidate")),
        "research_gate_current_reconstructed": current_gate,
        "research_gate_daily_relaxed": daily_relaxed,
        "research_gate_wider_momentum": wider_momentum,
        "research_gate_resistance_room_8_12": resistance_room_8_12,
        "research_gate_early_base_reclaim": early_base_reclaim,
        "research_gate_daily_only_blocked": bool(daily_relaxed and not current_gate),
        "research_gate_wider_only_added": bool(wider_momentum and not daily_relaxed),
    }


def summarize_discovery_variants(rows, horizons=(24, 72, 168), mfe_threshold_pct=10.0):
    """Aggregate offline discovery variants; no-threshold-hit is not a trade FP.

    Rows are point-in-time replay decisions. Overlapping decisions are retained
    as observations; callers should not interpret them as independent trades.
    """
    variants = (
        "research_gate_spot_bottoming",
        "research_gate_current_reconstructed",
        "research_gate_daily_relaxed",
        "research_gate_wider_momentum",
        "research_gate_resistance_room_8_12",
    )
    summary = []
    for variant in variants:
        selected = [row for row in rows if bool(row.get(variant))]
        for horizon in horizons:
            prefix = f"{int(horizon)}h_"
            covered = []
            for row in selected:
                try:
                    observations = int(row.get(prefix + "observations") or 0)
                    close_return = float(row.get(prefix + "close_return_pct"))
                    mfe = float(row.get(prefix + "mfe_pct"))
                    mae = float(row.get(prefix + "mae_pct"))
                except (TypeError, ValueError):
                    continue
                horizon_complete = bool(row.get(prefix + "horizon_complete", observations > 0))
                if observations > 0 and horizon_complete and all(math.isfinite(v) for v in (close_return, mfe, mae)):
                    covered.append((close_return, mfe, mae))
            closes = [item[0] for item in covered]
            mfes = [item[1] for item in covered]
            maes = [item[2] for item in covered]
            count = len(covered)
            summary.append({
                "variant": variant,
                "horizon_hours": int(horizon),
                "candidate_decisions": len(selected),
                "outcome_covered_decisions": count,
                "outcome_coverage_pct": round(100.0 * count / len(selected), 2) if selected else None,
                "mean_close_return_pct": round(sum(closes) / count, 4) if count else None,
                "median_close_return_pct": round(float(pd.Series(closes).median()), 4) if count else None,
                "mean_mfe_pct": round(sum(mfes) / count, 4) if count else None,
                "mean_mae_pct": round(sum(maes) / count, 4) if count else None,
                "positive_close_rate_pct": round(100.0 * sum(v > 0 for v in closes) / count, 2) if count else None,
                "mfe_threshold_hit_rate_pct": round(100.0 * sum(v >= float(mfe_threshold_pct) for v in mfes) / count, 2) if count else None,
                "no_mfe_threshold_hit_rate_pct": round(100.0 * sum(v < float(mfe_threshold_pct) for v in mfes) / count, 2) if count else None,
                "mfe_threshold_pct": float(mfe_threshold_pct),
                "target_hit_rates_pct": {
                    str(target): round(100.0 * sum(
                        bool(row.get(f"target_{target}_hit")) for row in selected
                        if int(row.get(prefix + "observations") or 0) > 0
                        and bool(row.get(prefix + "horizon_complete", int(row.get(prefix + "observations") or 0) > 0))
                    ) / sum(
                        1 for row in selected
                        if int(row.get(prefix + "observations") or 0) > 0
                        and bool(row.get(prefix + "horizon_complete", int(row.get(prefix + "observations") or 0) > 0))
                    ), 2) if any(
                        int(row.get(prefix + "observations") or 0) > 0
                        and bool(row.get(prefix + "horizon_complete", int(row.get(prefix + "observations") or 0) > 0))
                        for row in selected
                    ) else None
                    for target in (18, 20, 45, 50, 100, 200)
                },
                "median_target_first_hit_hours": {
                    str(target): round(float(pd.Series([
                        float(row[f"target_{target}_first_hit_hours"])
                        for row in selected
                        if int(row.get(prefix + "observations") or 0) > 0
                        and bool(row.get(prefix + "horizon_complete", int(row.get(prefix + "observations") or 0) > 0))
                        and row.get(f"target_{target}_hit")
                        and row.get(f"target_{target}_first_hit_hours") is not None
                    ]).median()), 2) if any(
                        int(row.get(prefix + "observations") or 0) > 0
                        and bool(row.get(prefix + "horizon_complete", int(row.get(prefix + "observations") or 0) > 0))
                        and row.get(f"target_{target}_hit")
                        and row.get(f"target_{target}_first_hit_hours") is not None
                        for row in selected
                    ) else None
                    for target in (18, 20, 45, 50, 100, 200)
                },
                "interpretation_note": "Overlapping replay decisions are not independent trades. Target-hit rates are empirical historical frequencies, not forward probabilities until calibrated and validated out of sample.",
                "target_measurement_note": "Includes +18%, +20%, +45%, +50%, +100%, +200%; first-hit time and MAE before target are measured only within a complete forward horizon.",
            })
    return summary

def replay_symbol_frames(symbol: str, frames: Mapping[str, pd.DataFrame],
                         analyze_fn: Callable, ticker_fn: Callable,
                         regimes_fn: Callable | None = None,
                         quality_class: str = "unknown",
                         step_hours: int = 3,
                         horizons=(24, 72, 168, 336, 720)) -> list[dict]:
    """Replay scanner decisions on historical closed candles with no lookahead.

    analyze_fn has the same signature as early_radar_scan.analyse. ticker_fn
    receives (symbol, last_closed_price, decision_timestamp_ms). This makes
    spread/market metadata an explicit input instead of silently assuming it.
    """
    if step_hours < 1:
        raise ValueError("step_hours must be >= 1")
    hourly = frames.get("1h")
    if hourly is None or hourly.empty:
        return []
    hourly = hourly.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    decision_rows = []
    first_ts = int(hourly.iloc[0]["ts"])
    last_ts = int(hourly.iloc[-1]["ts"]) + TF_MS["1h"]
    step_ms = step_hours * TF_MS["1h"]
    decision_ms = first_ts + TF_MS["1h"]
    while decision_ms <= last_ts:
        sliced = {tf: _closed_at(frames.get(tf), tf, decision_ms) for tf in ("1h", "4h", "1d")}
        if len(sliced["1h"]) and len(sliced["4h"]):
            price = float(sliced["1h"].iloc[-1]["close"])
            ticker = ticker_fn(symbol, price, decision_ms)
            regimes = regimes_fn(decision_ms) if regimes_fn else {}
            result = analyze_fn(symbol, sliced, ticker, quality_class, regimes)
            row = {
                "symbol": symbol,
                "decision_time_ms": decision_ms,
                "decision_price": price,
                "status": result.get("status"),
                "alert_phase": result.get("alert_phase"),
                "spot_market_phase": result.get("spot_market_phase"),
                "spot_bottoming_candidate": bool(result.get("spot_bottoming_candidate")),
                "spot_double_bottom_candidate": bool(result.get("spot_double_bottom_candidate")),
                "spot_bottoming_data_quality_caution": bool(result.get("spot_bottoming_data_quality_caution")),
                "spot_bottoming_evidence_count": result.get("spot_bottoming_evidence_count"),
                "spot_bottoming_evidence_families": result.get("spot_bottoming_evidence_families"),
                "spot_structural_target_scenarios": result.get("spot_structural_target_scenarios"),
                "daily_trend_label_tr": result.get("daily_trend_label_tr"),
                "four_hour_trend_label_tr": result.get("four_hour_trend_label_tr"),
                "weekly_trend_label_tr": result.get("weekly_trend_label_tr"),
                "downside_risk_pct": result.get("downside_risk_pct"),
                "scenario_horizon_hours": result.get("scenario_horizon_hours"),
                "tp1_upside_pct": result.get("tp1_upside_pct"),
                "tp1_status": result.get("tp1_status"),
                "tp1_source": result.get("tp1_source"),
                "early_watch_candidate": bool(result.get("early_watch_candidate")),
                "early_discovery_watch": bool(result.get("early_discovery_watch")),
                # Preserve the underlying point-in-time evidence so missed-mover
                # reviews can distinguish a missing clue from a restrictive gate.
                "early_watch_score": result.get("early_watch_score"),
                "early_watch_reasons": result.get("early_watch_reasons"),
                "preparation_evidence_count": result.get("preparation_evidence_count"),
                "preparation_stage_ready": bool(result.get("preparation_stage_ready")),
                "rising_lows": bool(result.get("rising_lows")),
                "rising_highs": bool(result.get("rising_highs")),
                "range_compression_watch": bool(result.get("range_compression_watch")),
                "obv_accumulation_watch": bool(result.get("obv_accumulation_watch")),
                "obv_flow_ratio_20h": result.get("obv_flow_ratio_20h"),
                "relative_strength_vs_btc_pct_points": result.get("relative_strength_vs_btc_pct_points"),
                "breakout_distance_to_resistance_pct": result.get("breakout_distance_to_resistance_pct"),
                "risk_score_heuristic_0_100": result.get("risk_score_heuristic_0_100"),
                "entry_ready_prebreakout": bool(result.get("entry_ready_prebreakout")),
                "early_entry_ready": bool(result.get("early_entry_ready")),
                "risk_flags": result.get("risk_flags"),
                "breakout_state": result.get("breakout_state"),
                "trend_4h": result.get("trend_4h"),
                "trend_1d": result.get("trend_1d"),
                "rsi_1h": result.get("rsi_1h"),
                "return_1h_pct": result.get("return_1h_pct"),
                "return_4h_pct": result.get("return_4h_pct"),
                "quality_class": result.get("quality_class"),
                "spread_pct": result.get("spread_pct"),
                **research_discovery_variants(result),
            }
            for horizon in horizons:
                outcome = forward_outcome(hourly, decision_ms, price, int(horizon))
                for key, value in outcome.items():
                    row[f"{horizon}h_{key}"] = value
            decision_rows.append(row)
        decision_ms += step_ms
    return decision_rows


def point_in_time_snapshot_frame(rows, symbol: str, timeframe: str,
                                 decision_slot_utc: int,
                                 exchange_source: str | None = None) -> pd.DataFrame:
    """Build a no-lookahead OHLCV frame from daily snapshots available at a decision slot.

    A candle is usable only if a snapshot containing it had already been archived
    by the decision slot and the candle itself had closed by that slot. When the
    same candle appears in multiple daily snapshots, retain its earliest
    point-in-time appearance; later snapshots must never backfill earlier
    decisions.
    """
    columns = ["ts", "open", "high", "low", "close", "volume"]
    if timeframe not in TF_MS:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    if rows is None:
        return pd.DataFrame(columns=columns)
    frame = pd.DataFrame(rows)
    required = {"snapshot_slot_utc", "symbol", "timeframe", *columns}
    if frame.empty or not required.issubset(frame.columns):
        return pd.DataFrame(columns=columns)
    decision_slot = int(decision_slot_utc)
    decision_ms = decision_slot * 3 * TF_MS["1h"]
    mask = (
        (frame["symbol"].astype(str) == str(symbol))
        & (frame["timeframe"].astype(str) == timeframe)
        & (pd.to_numeric(frame["snapshot_slot_utc"], errors="coerce") <= decision_slot)
    )
    if exchange_source is not None:
        if "exchange_source" not in frame.columns:
            return pd.DataFrame(columns=columns)
        mask &= frame["exchange_source"].astype(str) == str(exchange_source)
    selected = frame.loc[mask].copy()
    if selected.empty:
        return pd.DataFrame(columns=columns)
    selected["ts"] = pd.to_numeric(selected["ts"], errors="coerce")
    selected = selected.dropna(subset=["ts"])
    selected = selected.loc[selected["ts"] + TF_MS[timeframe] <= decision_ms]
    if selected.empty:
        return pd.DataFrame(columns=columns)
    selected["snapshot_slot_utc"] = pd.to_numeric(selected["snapshot_slot_utc"], errors="coerce")
    selected = selected.sort_values(["snapshot_slot_utc", "ts"])
    selected = selected.drop_duplicates("ts", keep="first")
    for column in columns[1:]:
        selected[column] = pd.to_numeric(selected[column], errors="coerce")
    return (selected.dropna(subset=columns)
            .sort_values("ts")[columns].reset_index(drop=True))



def build_snapshot_archive_replay_inputs(rows, horizons=(24, 72, 168, 336, 720)):
    """Build one point-in-time feature frame per archived daily decision slot.

    Feature frames use only candles present in snapshots available by the
    decision slot and closed by that slot. Forward outcomes are calculated
    separately from the union of later archived hourly candles. Ticker/spread
    and historical quality metadata are deliberately marked unavailable:
    OHLCV-only archives cannot reproduce those execution gates.
    """
    if rows is None:
        return []
    archive = pd.DataFrame(rows)
    required = {"snapshot_slot_utc", "symbol", "timeframe", "ts",
                "open", "high", "low", "close", "volume"}
    if archive.empty or not required.issubset(archive.columns):
        return []
    archive["snapshot_slot_utc"] = pd.to_numeric(
        archive["snapshot_slot_utc"], errors="coerce"
    )
    archive["ts"] = pd.to_numeric(archive["ts"], errors="coerce")
    archive = archive.dropna(subset=["snapshot_slot_utc", "ts"]).copy()
    if archive.empty:
        return []

    has_exchange = "exchange_source" in archive.columns
    group_columns = ["symbol"] + (["exchange_source"] if has_exchange else [])
    archive_records = archive.to_dict("records")
    decisions = archive[["snapshot_slot_utc", *group_columns]].drop_duplicates()
    decisions = decisions.sort_values(["snapshot_slot_utc", *group_columns])
    output = []

    for decision in decisions.itertuples(index=False, name=None):
        slot = int(decision[0])
        symbol = str(decision[1])
        exchange = str(decision[2]) if has_exchange else None
        frames = {
            tf: point_in_time_snapshot_frame(
                archive_records, symbol, tf, slot,
                exchange_source=exchange
            )
            for tf in ("1h", "4h", "1d")
        }
        hourly = frames["1h"]
        if hourly.empty or frames["4h"].empty:
            continue
        decision_ms = slot * 3 * TF_MS["1h"]
        eligible = hourly.loc[
            hourly["ts"] + TF_MS["1h"] <= decision_ms
        ]
        if eligible.empty:
            continue
        price = float(eligible.iloc[-1]["close"])

        # Outcome-only series may include candles first archived after the
        # decision. Keep the earliest archived version of each candle and
        # never feed this series into the feature/analyse callback.
        future_mask = (
            (archive["symbol"].astype(str) == symbol)
            & (archive["timeframe"].astype(str) == "1h")
        )
        if exchange is not None:
            future_mask &= archive["exchange_source"].astype(str) == exchange
        outcome_rows = archive.loc[future_mask].copy()
        outcome_rows = outcome_rows.sort_values(["snapshot_slot_utc", "ts"])
        outcome_rows = outcome_rows.drop_duplicates("ts", keep="first")
        for column in ("open", "high", "low", "close", "volume"):
            outcome_rows[column] = pd.to_numeric(outcome_rows[column], errors="coerce")
        outcome_hourly = (outcome_rows.dropna(subset=["ts", "open", "high", "low", "close", "volume"])
                          .sort_values("ts").reset_index(drop=True))

        item = {
            "symbol": symbol,
            "exchange_source": exchange,
            "decision_slot_utc": slot,
            "decision_time_ms": decision_ms,
            "decision_price": price,
            "frames": frames,
            "ticker_context_available": False,
            "quality_context_available": False,
            "quality_class": "unknown",
        }
        for horizon in horizons:
            outcome = forward_outcome(outcome_hourly, decision_ms, price, int(horizon))
            for key, value in outcome.items():
                item[f"{int(horizon)}h_{key}"] = value
        output.append(item)
    return output
