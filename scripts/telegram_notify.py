"""Send deduplicated early-watch alerts to Telegram; never executes trades."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "early_radar_report.json"
STATE_PATH = ROOT / "config" / "telegram_alert_state.json"
MIN_SCORE = 15
UPGRADE_POINTS = 5


def send_message(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
    request = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Telegram request failed: {exc}") from exc
    if not data.get("ok"):
        raise RuntimeError("Telegram API returned ok=false; verify bot token and chat ID.")


def main() -> int:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    test_mode = "--test" in sys.argv

    if not token or not chat_id:
        print("TELEGRAM_SKIPPED: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID repository secrets.")
        return 0
    if test_mode:
        send_message(token, chat_id,
                     "🧪 SPOT EARLY RADAR\n"
                     "Telegram bağlantısı başarılı ✓")
        print("TELEGRAM_TEST_SENT=true")
        return 0

    if not REPORT.exists():
        print("TELEGRAM_SKIPPED: scan report not found.")
        return 0
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {"symbols": {}}
    previous = state.get("symbols", {})
    now = datetime.now(timezone.utc)
    current = {}
    alerts = []

    for row in report.get("early_watchlist", []):
        symbol = str(row.get("symbol", ""))
        score = int(row.get("early_watch_score") or 0)
        if not symbol or score < MIN_SCORE:
            continue
        old = previous.get(symbol, {})
        last_score = int(old.get("score") or 0)
        active_before = bool(old.get("active", False))
        is_new = not active_before
        upgraded = active_before and score >= last_score + UPGRADE_POINTS
        if is_new or upgraded:
            alerts.append((row, "Yeni erken izleme" if is_new else f"Skor güçlendi (+{score-last_score})"))
        current[symbol] = {
            "score": score,
            "active": True,
            "last_seen_utc": now.isoformat(),
            "last_alert_utc": old.get("last_alert_utc") if not (is_new or upgraded) else now.isoformat(),
        }

    # Preserve missing symbols as inactive so a later re-entry can be noticed.
    for symbol, old in previous.items():
        if symbol not in current:
            current[symbol] = {
                **old,
                "active": False,
                "last_seen_utc": old.get("last_seen_utc"),
            }

    if alerts:
        regimes = report.get("regimes", {})
        def trend_label(symbol: str, tf: str) -> str:
            state = regimes.get(symbol, {}).get(tf, {}).get("state", "unknown")
            return {"bullish": "YUKARI", "bearish": "AŞAĞI", "mixed": "KARMA", "unknown": "BELİRSİZ"}.get(state, "BELİRSİZ")

        sent = 0
        for row, reason in sorted(alerts, key=lambda item: item[0].get("early_watch_score", 0), reverse=True)[:12]:
            symbol = str(row.get("symbol", "?"))
            score = row.get("early_watch_score", 0)
            price = row.get("price_last_closed_1h")
            def fmt(value, digits=8):
                return f"{value:.{digits}g}" if isinstance(value, (int, float)) else "—"
            def pct(value):
                return f"{value:+.2f}%" if isinstance(value, (int, float)) else "—"
            reasons = str(row.get("early_watch_reasons") or "").replace("range_compression", "Fiyat sıkışması").replace(
                "positive_obv_style_flow_with_contained_price", "Pozitif hacim akışı").replace(
                "multiweek_relative_strength", "Çok haftalık göreceli güç").replace(
                "short_term_relative_strength", "Kısa vadeli göreceli güç").replace(
                "volume_expansion_before_price_spike", "Fiyat sıçramadan hacim artışı").replace(
                "price_near_1h_ema20", "1s EMA20 yakınında").replace(
                "momentum_not_extreme", "Aşırı olmayan momentum").replace("; ", " · ")
            entry_low, entry_high = row.get("entry_reference_low"), row.get("entry_reference_high")
            support, resistance = row.get("support_recent_48h"), row.get("resistance_recent_48h")
            stop_low, stop_high = row.get("atr_stop_zone_low"), row.get("atr_stop_zone_high")
            invalidation = row.get("structural_invalidation_reference")
            volume_ratio = row.get("relative_volume_20h")
            text = (
                f"╭━━━━━━━━━━━━━━━━━━\n"
                f"│ 🔎 {symbol}\n"
                f"│ SPOT · ERKEN İZLEME   PUAN {score}\n"
                f"├━━━━━━━━━━━━━━━━━━\n"
                f"│ Son fiyat: {fmt(price)} USDT\n"
                f"│ BTC 1s/4s: {trend_label('BTC/USDT','1h')} / {trend_label('BTC/USDT','4h')}\n"
                f"│ ETH 1s/4s: {trend_label('ETH/USDT','1h')} / {trend_label('ETH/USDT','4h')}\n"
                f"│ Hacim (20s ort.): {fmt(volume_ratio,4)}x\n"
                f"│ 1s değişim: {pct(row.get('return_1h_pct'))}  ·  4s: {pct(row.get('return_4h_pct'))}\n"
                f"├━━━━━━━━━━━━━━━━━━\n"
                f"│ Takip aralığı: {fmt(entry_low)} – {fmt(entry_high)}\n"
                f"│ Destek: {fmt(support)}\n"
                f"│ Direnç: {fmt(resistance)}\n"
                f"│ ATR stop bölgesi: {fmt(stop_low)} – {fmt(stop_high)}\n"
                f"│ Yapı bozulma seviyesi: {fmt(invalidation)}\n"
                f"├━━━━━━━━━━━━━━━━━━\n"
                f"│ Sinyal nedenleri: {reasons or '—'}\n"
                f"│ Durum: {reason}\n"
                f"╰━━━━━━━━━━━━━━━━━━"
            )
            send_message(token, chat_id, text[:3900])
            sent += 1
        if len(alerts) > 12:
            print(f"TELEGRAM_ALERTS_OMITTED={len(alerts)-12}")
        print(f"TELEGRAM_ALERTS_SENT={sent}")
    else:
        print("TELEGRAM_ALERTS_SENT=0")

    state_out = {
        "updated_at_utc": now.isoformat(),
        "last_scan_at_utc": report.get("generated_at_utc"),
        "symbols": current,
    }
    STATE_PATH.write_text(json.dumps(state_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("TELEGRAM_STATE_UPDATED=true")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"TELEGRAM_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
