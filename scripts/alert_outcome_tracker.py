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
        due = [(label, bars) for label, bars in HORIZONS.items()
               if elapsed_hours >= bars and label not in outcomes]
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
                    alert.setdefault("outcomes", {})[label] = {
                        "exchange_source": exchange_id,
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
