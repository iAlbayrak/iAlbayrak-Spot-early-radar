"""Track forward spot-alert outcomes on the exchange that produced each alert."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import ccxt

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "config" / "telegram_alert_outcomes.json"
HORIZONS = {"1d": 24, "3d": 72, "7d": 168, "14d": 336, "30d": 720}
CANDLE_MS = 3_600_000
EXCHANGE_ALIASES = {"gateio": "gate"}


def _alert_timestamp(alert):
    stamp = alert.get("alerted_at_utc")
    if not stamp:
        return None
    try:
        return int(datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _exchange_id(alert):
    # Old records did not persist the source venue. Never silently price them
    # on an unrelated exchange: keep them explicitly unmeasured.
    source = str(alert.get("exchange_source") or "").strip().lower()
    return source if source else None


def first_target_or_stop_event(candles, entry_price, stop_price=None, tp1_price=None,
                              round_trip_cost_pct=0.4):
    """Evaluate hourly event order; same-candle stop/target touches are explicitly ambiguous."""
    try:
        entry = float(entry_price)
        stop = float(stop_price) if stop_price is not None else None
        target = float(tp1_price) if tp1_price is not None else None
        cost = float(round_trip_cost_pct)
        if not (entry > 0 and cost >= 0):
            return {"event": "invalid_levels", "bar_index": None, "net_return_pct": None}
        if stop is not None and not (0 < stop < entry):
            return {"event": "invalid_levels", "bar_index": None, "net_return_pct": None}
        if target is not None and target <= entry:
            return {"event": "invalid_levels", "bar_index": None, "net_return_pct": None}
    except (TypeError, ValueError):
        return {"event": "invalid_levels", "bar_index": None, "net_return_pct": None}
    valid_candles = []
    for candle in candles or []:
        try:
            timestamp, high, low = int(candle[0]), float(candle[2]), float(candle[3])
            if high >= low > 0:
                valid_candles.append((timestamp, high, low))
        except (TypeError, ValueError, IndexError):
            continue
    valid_candles.sort(key=lambda item: item[0])
    for index, (_, high, low) in enumerate(valid_candles):
        stop_hit = stop is not None and low <= stop
        target_hit = target is not None and high >= target
        if stop is None and target_hit:
            return {"event": "tp1_hit_stop_unknown", "bar_index": index, "net_return_pct": None}
        if stop_hit and target_hit:
            return {"event": "ambiguous_same_candle", "bar_index": index, "net_return_pct": None}
        if stop_hit:
            return {"event": "stop_first", "bar_index": index,
                    "net_return_pct": round((stop / entry - 1.0) * 100.0 - cost, 4)}
        if target_hit:
            return {"event": "tp1_first", "bar_index": index,
                    "net_return_pct": round((target / entry - 1.0) * 100.0 - cost, 4)}
    if stop is None:
        return {"event": "stop_level_missing_no_target_hit", "bar_index": None, "net_return_pct": None}
    return {"event": "no_level_hit", "bar_index": None, "net_return_pct": None}


def main():
    if not PATH.exists():
        print("OUTCOME_LOG_EMPTY=true")
        return 0
    payload = json.loads(PATH.read_text(encoding="utf-8"))
    alerts = payload.get("alerts", [])
    if not isinstance(alerts, list) or not alerts:
        print("OUTCOME_LOG_EMPTY=true")
        return 0

    now = datetime.now(timezone.utc)
    now_ms = int(now.timestamp() * 1000)
    pending = {}
    legacy_unmatched = 0
    for alert in alerts:
        price = alert.get("entry_reference_price")
        symbol = alert.get("symbol")
        stamp_ms = _alert_timestamp(alert)
        if not (symbol and isinstance(price, (int, float)) and price > 0 and stamp_ms):
            continue
        outcomes = alert.setdefault("outcomes", {})
        elapsed_hours = (now_ms - stamp_ms) / CANDLE_MS
        due = [
            (label, bars) for label, bars in HORIZONS.items()
            if elapsed_hours >= bars and (
                label not in outcomes
                or not isinstance(outcomes.get(label), dict)
                or "first_level_event" not in outcomes[label]
            )
        ]
        if not due:
            continue
        exchange_id = _exchange_id(alert)
        if not exchange_id:
            alert["outcome_source_status"] = "unknown_legacy_source_not_measured"
            legacy_unmatched += 1
            continue
        first_full_candle_ms = ((stamp_ms + CANDLE_MS - 1) // CANDLE_MS) * CANDLE_MS
        pending.setdefault((exchange_id, symbol), []).append(
            (alert, first_full_candle_ms, due)
        )

    if not pending and not legacy_unmatched:
        print("OUTCOME_HORIZONS_DUE=0")
        return 0

    exchanges = {}
    changed = 0
    fetch_errors = 0
    state_changed = bool(legacy_unmatched)
    try:
        for (exchange_id, symbol), items in pending.items():
            try:
                ccxt_id = EXCHANGE_ALIASES.get(exchange_id, exchange_id)
                exchange_class = getattr(ccxt, ccxt_id)
                exchange = exchanges.get(exchange_id)
                if exchange is None:
                    exchange = exchange_class({
                        "enableRateLimit": True,
                        "timeout": 30000,
                        "options": {"defaultType": "spot"},
                    })
                    exchanges[exchange_id] = exchange
                earliest = min(item[1] for item in items)
                candles = exchange.fetch_ohlcv(
                    symbol, timeframe="1h", since=earliest, limit=1000
                )
                closed = [c for c in candles
                          if int(c[0]) >= earliest and int(c[0]) + CANDLE_MS <= now_ms]
            except Exception as exc:
                fetch_errors += 1
                for alert, _, _ in items:
                    alert["outcome_fetch_error"] = f"{type(exc).__name__}: {exc}"
                    alert["outcome_source_status"] = f"fetch_failed:{exchange_id}"
                    state_changed = True
                continue

            for alert, first_full_candle_ms, due in items:
                window_candles = [c for c in closed if int(c[0]) >= first_full_candle_ms]
                price = float(alert["entry_reference_price"])
                target_plan = alert.get("take_profit_plan") or {}
                stop_reference = alert.get("structural_invalidation_reference")
                tp1_reference = target_plan.get("tp1_reference")
                round_trip_cost = 2.0 * (
                    float(alert.get("fee_pct_per_side", 0.1))
                    + float(alert.get("slippage_pct_per_side", 0.1))
                )
                for label, bars in due:
                    if len(window_candles) < bars:
                        continue
                    window = window_candles[:bars]
                    last_close = float(window[-1][4])
                    max_high = max(float(c[2]) for c in window)
                    min_low = min(float(c[3]) for c in window)
                    target_hits = {}
                    for target_name in ("tp1", "tp2", "tp3"):
                        target_price = target_plan.get(f"{target_name}_reference")
                        if isinstance(target_price, (int, float)) and target_price > 0:
                            target_hits[target_name] = {
                                "target_price": float(target_price),
                                "target_upside_pct": target_plan.get(f"{target_name}_upside_pct"),
                                "hit_by_high_within_horizon": bool(max_high >= float(target_price)),
                            }
                    event_order = first_target_or_stop_event(
                        window, price, stop_reference, tp1_reference, round_trip_cost
                    )
                    alert.setdefault("outcomes", {})[label] = {
                        "exchange_source": exchange_id,
                        "first_level_event": event_order["event"],
                        "first_level_event_bar_index": event_order["bar_index"],
                        "first_level_net_return_pct": event_order["net_return_pct"],
                        "round_trip_cost_pct_assumed": round_trip_cost,
                        "observed_bars": len(window),
                        "end_close_return_pct": round((last_close / price - 1) * 100, 4),
                        "mfe_pct": round((max_high / price - 1) * 100, 4),
                        "mae_pct": round((min_low / price - 1) * 100, 4),
                        "structural_tp_hits": target_hits,
                        "measured_at_utc": now.isoformat(),
                    }
                    changed += 1
                    state_changed = True
                if alert.pop("outcome_fetch_error", None) is not None:
                    state_changed = True
                if alert.get("outcomes"):
                    alert["outcome_source_status"] = f"measured_on:{exchange_id}"
    finally:
        for exchange in exchanges.values():
            try:
                exchange.close()
            except Exception:
                pass

    if state_changed:
        payload["updated_at_utc"] = now.isoformat()
        PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        print("OUTCOME_LOG_UNCHANGED=true")
    due_count = sum(len(due) for items in pending.values() for _, _, due in items)
    print(f"OUTCOME_HORIZONS_DUE={due_count}")
    print(f"OUTCOME_HORIZON_MEASUREMENTS_UPDATED={changed}")
    print(f"OUTCOME_SYMBOL_FETCHES={len(pending)}")
    print(f"OUTCOME_FETCH_ERRORS={fetch_errors}")
    print(f"OUTCOME_LEGACY_SOURCE_UNMATCHED={legacy_unmatched}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
