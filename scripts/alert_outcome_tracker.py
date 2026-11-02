"""Track forward spot-alert outcomes only when a horizon is due."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import ccxt

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "config" / "telegram_alert_outcomes.json"
HORIZONS = {"1d": 24, "3d": 72, "7d": 168, "14d": 336, "30d": 720}
CANDLE_MS = 3_600_000


def _alert_timestamp(alert):
    stamp = alert.get("alerted_at_utc")
    if not stamp:
        return None
    try:
        return int(datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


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
    pending_by_symbol = {}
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
            if elapsed_hours >= bars and label not in outcomes
        ]
        if not due:
            continue
        # Start at the first full 1h candle after the alert timestamp. This
        # avoids counting price action from a candle that began before the alert.
        first_full_candle_ms = ((stamp_ms + CANDLE_MS - 1) // CANDLE_MS) * CANDLE_MS
        pending_by_symbol.setdefault(symbol, []).append(
            (alert, first_full_candle_ms, due)
        )

    if not pending_by_symbol:
        print("OUTCOME_HORIZONS_DUE=0")
        return 0

    exchange = ccxt.mexc({
        "enableRateLimit": True,
        "timeout": 30000,
        "options": {"defaultType": "spot"},
    })
    changed = 0
    fetch_errors = 0
    state_changed = False
    try:
        for symbol, items in pending_by_symbol.items():
            earliest = min(item[1] for item in items)
            try:
                candles = exchange.fetch_ohlcv(
                    symbol, timeframe="1h", since=earliest, limit=1000
                )
                closed = [
                    c for c in candles
                    if int(c[0]) >= earliest and int(c[0]) + CANDLE_MS <= now_ms
                ]
            except Exception as exc:
                fetch_errors += 1
                for alert, _, _ in items:
                    alert["outcome_fetch_error"] = type(exc).__name__
                    state_changed = True
                continue

            for alert, first_full_candle_ms, due in items:
                window_candles = [
                    c for c in closed if int(c[0]) >= first_full_candle_ms
                ]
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
                                "target_upside_pct": target_plan.get(
                                    f"{target_name}_upside_pct"
                                ),
                                "hit_by_high_within_horizon": bool(
                                    max_high >= float(target_price)
                                ),
                            }
                    alert.setdefault("outcomes", {})[label] = {
                        "observed_bars": len(window),
                        "end_close_return_pct": round(
                            (last_close / price - 1) * 100, 4
                        ),
                        "mfe_pct": round((max_high / price - 1) * 100, 4),
                        "mae_pct": round((min_low / price - 1) * 100, 4),
                        "structural_tp_hits": target_hits,
                        "measured_at_utc": now.isoformat(),
                    }
                    changed += 1
                    state_changed = True
                if alert.pop("outcome_fetch_error", None) is not None:
                    state_changed = True
    finally:
        try:
            exchange.close()
        except Exception:
            pass

    if state_changed:
        payload["updated_at_utc"] = now.isoformat()
        PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    else:
        print("OUTCOME_LOG_UNCHANGED=true")
    due_count = sum(len(due) for items in pending_by_symbol.values() for _, _, due in items)
    print(f"OUTCOME_HORIZONS_DUE={due_count}")
    print(f"OUTCOME_HORIZON_MEASUREMENTS_UPDATED={changed}")
    print(f"OUTCOME_SYMBOL_FETCHES={len(pending_by_symbol)}")
    print(f"OUTCOME_FETCH_ERRORS={fetch_errors}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
