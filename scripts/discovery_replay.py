"""Point-in-time discovery replay primitives; no exchange or Telegram side effects."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import math
import pandas as pd

TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def rolling_change_pct(current_price, history, now_ms: int, lookback_days: float = 7.0,
                       min_lookback_days: float = 5.0, max_lookback_days: float = 8.0):
    """Calculate a point-in-time multi-day return from previously archived daily closes."""
    try:
        current = float(current_price)
        if not math.isfinite(current) or current <= 0:
            return None
    except (TypeError, ValueError):
        return None
    target_ms = int(now_ms) - int(float(lookback_days) * TF_MS["1d"])
    oldest_ms = int(now_ms) - int(float(max_lookback_days) * TF_MS["1d"])
    newest_ms = int(now_ms) - int(float(min_lookback_days) * TF_MS["1d"])
    candidates = []
    for item in history or []:
        try:
            ts = int(item.get("timestamp_ms"))
            close = float(item.get("close"))
            if oldest_ms <= ts <= newest_ms and math.isfinite(close) and close > 0:
                candidates.append((abs(ts - target_ms), ts, close))
        except (AttributeError, TypeError, ValueError):
            continue
    if not candidates:
        return None
    _, _, reference = min(candidates, key=lambda row: (row[0], row[1]))
    return round((current / reference - 1.0) * 100.0, 4)


def rolling_peak_from_trough_pct(history, now_ms: int, lookback_days: float = 7.0,
                                min_coverage_days: float = 5.0, current_high=None):
    """Measure a conservative sequential low-to-later-high excursion for pump-and-fade discovery.

    Daily OHLCV does not reveal whether the same candle's low preceded its high,
    so each daily high is compared only with lows from earlier closed days.
    """
    cutoff = int(now_ms) - int(float(lookback_days) * TF_MS["1d"])
    records = []
    for item in history or []:
        try:
            ts = int(item.get("timestamp_ms"))
            high = float(item.get("high"))
            low = float(item.get("low"))
            if ts >= cutoff and ts <= int(now_ms) and math.isfinite(high) and math.isfinite(low) and high >= low > 0:
                records.append((ts, high, low))
        except (AttributeError, TypeError, ValueError):
            continue
    records.sort(key=lambda row: row[0])
    if (len(records) < 2
            or records[0][0] > int(now_ms) - int(float(min_coverage_days) * TF_MS["1d"])):
        return None
    running_low = None
    best_excursion = 0.0
    for _, high, low in records:
        if running_low is not None:
            best_excursion = max(best_excursion, (high / running_low - 1.0) * 100.0)
        running_low = low if running_low is None else min(running_low, low)
    try:
        live_high = float(current_high)
        if running_low is not None and math.isfinite(live_high) and live_high > 0:
            best_excursion = max(best_excursion, (live_high / running_low - 1.0) * 100.0)
    except (TypeError, ValueError):
        pass
    return round(best_excursion, 4) if best_excursion > 0 else None


def update_symbol_price_history(existing, results, now_ms: int, max_age_days: float = 10.0):
    """Append latest closed daily prices for scanned symbols; retain a bounded rolling window."""
    history = {}
    cutoff = int(now_ms) - int(float(max_age_days) * TF_MS["1d"])
    if isinstance(existing, Mapping):
        for key, samples in existing.items():
            kept = []
            for sample in samples if isinstance(samples, list) else []:
                try:
                    ts = int(sample.get("timestamp_ms"))
                    close = float(sample.get("close"))
                    if ts >= cutoff and math.isfinite(close) and close > 0:
                        row = {"timestamp_ms": ts, "close": close}
                        high = float(sample.get("high", close))
                        low = float(sample.get("low", close))
                        if math.isfinite(high) and math.isfinite(low) and high >= low > 0:
                            row.update({"high": high, "low": low})
                        kept.append(row)
                except (AttributeError, TypeError, ValueError):
                    continue
            if kept:
                history[str(key)] = sorted(kept, key=lambda row: row["timestamp_ms"])[-10:]
    for sample in results or []:
        try:
            symbol = str(sample.get("symbol") or "").strip()
            exchange = str(sample.get("exchange_source") or "").strip()
            ts = int(sample.get("timestamp_ms", sample.get("last_closed_1d_at_ms")))
            close = float(sample.get("close", sample.get("price_last_closed_1d")))
            high = float(sample.get("high", sample.get("high_last_closed_1d", close)))
            low = float(sample.get("low", sample.get("low_last_closed_1d", close)))
            if not symbol or not exchange or ts < cutoff or not math.isfinite(close) or close <= 0:
                continue
        except (AttributeError, TypeError, ValueError):
            continue
        key = f"{exchange}:{symbol}"
        samples = history.setdefault(key, [])
        replacement = {"timestamp_ms": ts, "close": close}
        if math.isfinite(high) and math.isfinite(low) and high >= low > 0:
            replacement.update({"high": high, "low": low})
        existing_index = next((i for i, row in enumerate(samples) if row["timestamp_ms"] == ts), None)
        if existing_index is None:
            samples.append(replacement)
        else:
            samples[existing_index] = replacement
        history[key] = sorted(samples, key=lambda row: row["timestamp_ms"])[-10:]
    return history


def build_scan_universe_audit(
    rows, selected, slot: int, priority_limit: int = 0, discovery_limit: int = 0,
):
    """Return one auditable row per eligible ticker without changing selection."""
    selected_ids = {id(row) for row in selected}
    ordered = list(rows)
    priority = [r for r in ordered if str(r.get("priority_scan", "")).lower() in {"1", "true", "yes"}]
    priority.sort(key=lambda r: (
        float(r.get("priority_score") or r.get("change_24h_pct") or 0),
        float(r.get("quote_volume_24h_usdt") or 0),
    ), reverse=True)
    priority_ids = {id(r) for r in priority[:max(0, int(priority_limit))]}
    discovery = [
        r for r in ordered
        if id(r) not in priority_ids
        and str(r.get("discovery_scan", "")).lower() in {"1", "true", "yes"}
    ]
    discovery.sort(key=lambda r: (
        float(r.get("discovery_score") or r.get("change_24h_pct") or 0),
        float(r.get("quote_volume_24h_usdt") or 0),
    ), reverse=True)
    discovery_ids = {id(r) for r in discovery[:max(0, int(discovery_limit))]}
    selected_priority_ids = priority_ids & selected_ids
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
        return {"observations": 0, "close_return_pct": None, "mfe_pct": None, "mae_pct": None}
    entry = float(entry_price)
    last_close = float(future.iloc[-1]["close"])
    return {
        "observations": int(len(future)),
        "close_return_pct": round((last_close / entry - 1) * 100, 4),
        "mfe_pct": round((float(future["high"].max()) / entry - 1) * 100, 4),
        "mae_pct": round((float(future["low"].min()) / entry - 1) * 100, 4),
    }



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

    # Research-only alternative to the fixed 8% preparation resistance ceiling.
    # A 8-12% target is considered only when it still offers >=1.5R, the
    # structural stop is valid and <=10%, structure is not broken, spread is
    # <=0.5%, and at least two independent preparation families are present.
    structure = result.get("structure_health") or {}
    structure_state = structure.get("state") if isinstance(structure, Mapping) else None
    hard_break = bool(structure.get("hard_break")) if isinstance(structure, Mapping) else False
    def finite_number(value):
        try:
            number = float(value)
            return number if math.isfinite(number) else None
        except (TypeError, ValueError):
            return None
    stop_risk = finite_number(result.get("structural_risk_pct"))
    resistance_room = finite_number(result.get("nearest_overhead_resistance_room_pct"))
    spread = finite_number(result.get("spread_pct"))
    preparation_count = finite_number(result.get("preparation_evidence_count"))
    tp_plan = result.get("take_profit_plan") or {}
    tp1_r = finite_number(tp_plan.get("tp1_r_multiple_gross")) if isinstance(tp_plan, Mapping) else None
    rr_aware_room = bool(
        common
        and trend_1d in {"bullish", "mixed", "unknown"}
        and math.isfinite(rsi) and 40.0 <= rsi <= 68.0
        and (not math.isfinite(ret_4h) or ret_4h > -8.0)
        and preparation_count is not None and preparation_count >= 2
        and structure_state in {"healthy", "caution"} and not hard_break
        and stop_risk is not None and 0 < stop_risk <= 10.0
        and spread is not None and spread <= 0.5
        and resistance_room is not None and 8.0 < resistance_room <= 12.0
        and tp1_r is not None and tp1_r >= 1.5
    )
    return {
        "research_gate_current_reconstructed": current_gate,
        "research_gate_daily_relaxed": daily_relaxed,
        "research_gate_wider_momentum": wider_momentum,
        "research_gate_rr_aware_room_expanded": rr_aware_room,
        "research_gate_daily_only_blocked": bool(daily_relaxed and not current_gate),
        "research_gate_wider_only_added": bool(wider_momentum and not daily_relaxed),
    }


def summarize_discovery_variants(rows, horizons=(24, 72, 168), mfe_threshold_pct=10.0):
    """Aggregate offline discovery variants; no-threshold-hit is not a trade FP.

    Rows are point-in-time replay decisions. Overlapping decisions are retained
    as observations; callers should not interpret them as independent trades.
    """
    variants = (
        "research_gate_current_reconstructed",
        "research_gate_daily_relaxed",
        "research_gate_wider_momentum",
        "research_gate_rr_aware_room_expanded",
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
                if observations > 0 and all(math.isfinite(v) for v in (close_return, mfe, mae)):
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
                "interpretation_note": "Overlapping replay decisions are not independent trades; no-threshold-hit rate is a screening metric, not a calibrated false-positive rate.",
            })
    return summary

def replay_symbol_frames(symbol: str, frames: Mapping[str, pd.DataFrame],
                         analyze_fn: Callable, ticker_fn: Callable,
                         regimes_fn: Callable | None = None,
                         quality_class: str = "unknown",
                         step_hours: int = 3,
                         horizons=(24, 72, 168)) -> list[dict]:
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
                "early_watch_candidate": bool(result.get("early_watch_candidate")),
                "early_discovery_watch": bool(result.get("early_discovery_watch")),
                # Preserve the underlying point-in-time evidence so missed-mover
                # reviews can distinguish a missing clue from a restrictive gate.
                "early_watch_score": result.get("early_watch_score"),
                "early_watch_reasons": result.get("early_watch_reasons"),
                "preparation_stage_ready": bool(result.get("preparation_stage_ready")),
                "preparation_evidence_count": result.get("preparation_evidence_count"),
                "structure_health_state": (result.get("structure_health") or {}).get("state"),
                "structure_health_hard_break": bool((result.get("structure_health") or {}).get("hard_break")),
                "structural_risk_pct": result.get("structural_risk_pct"),
                "nearest_overhead_resistance_room_pct": result.get("nearest_overhead_resistance_room_pct"),
                "spread_pct": result.get("spread_pct"),
                "tp1_r_multiple_gross": (result.get("take_profit_plan") or {}).get("tp1_r_multiple_gross"),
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



def build_snapshot_archive_replay_inputs(rows, horizons=(24, 72, 168)):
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
