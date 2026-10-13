"""Track forward spot-alert outcomes (1/3/7/14/30d returns, MFE and MAE)."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
import ccxt

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "config" / "telegram_alert_outcomes.json"
HORIZONS = {"1d": 24, "3d": 72, "7d": 168, "14d": 336, "30d": 720}

def main():
    if not PATH.exists():
        print("OUTCOME_LOG_EMPTY=true")
        return 0
    payload = json.loads(PATH.read_text(encoding="utf-8"))
    exchange = ccxt.mexc({"enableRateLimit": True, "timeout": 30000, "options": {"defaultType": "spot"}})
    changed = 0
    try:
        for alert in payload.get("alerts", []):
            price = alert.get("entry_reference_price")
            stamp = alert.get("alerted_at_utc")
            symbol = alert.get("symbol")
            if not (symbol and isinstance(price, (int, float)) and price > 0 and stamp):
                continue
            since = int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1000)
            try:
                candles = exchange.fetch_ohlcv(symbol, timeframe="1h", since=since, limit=1000)
            except Exception as exc:
                alert["outcome_fetch_error"] = type(exc).__name__
                continue
            closed = [c for c in candles if int(c[0]) + 3_600_000 <= exchange.milliseconds()]
            target_plan = alert.get("take_profit_plan") or {}
            for label, bars in HORIZONS.items():
                if len(closed) < bars:
                    continue
                window = closed[:bars]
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
                    "observed_bars": len(window),
                    "end_close_return_pct": round((last_close / float(price) - 1) * 100, 4),
                    "mfe_pct": round((max_high / float(price) - 1) * 100, 4),
                    "mae_pct": round((min_low / float(price) - 1) * 100, 4),
                    "structural_tp_hits": target_hits,
                    "measured_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                changed += 1
    finally:
        try: exchange.close()
        except Exception: pass
    payload["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
    PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OUTCOME_HORIZON_MEASUREMENTS_UPDATED={changed}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
