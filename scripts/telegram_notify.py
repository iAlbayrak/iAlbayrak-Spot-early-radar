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
                     "🧪 Spot Early Radar Telegram bağlantı testi başarılı.\n"
                     "Bu kanal yalnızca spot araştırma uyarıları alır; otomatik alım-satım yoktur.")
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
        lines = ["🔎 SPOT EARLY RADAR — ERKEN İZLEME", ""]
        for row, reason in sorted(alerts, key=lambda item: item[0].get("early_watch_score", 0), reverse=True)[:12]:
            symbol = row.get("symbol", "?")
            score = row.get("early_watch_score", 0)
            price = row.get("price_last_closed_1h")
            price_text = f"{price:.8g}" if isinstance(price, (int, float)) else "n/a"
            why = row.get("early_watch_reasons") or "erken izleme puanı eşiği"
            lines.append(f"• {symbol} | erken izleme puanı {score} | {reason}\n  Son kapanış: {price_text}\n  İşaretler: {why}")
        if len(alerts) > 12:
            lines.append(f"\n+ {len(alerts)-12} ek coin durum dosyasına kaydedildi; mesajda gösterilmedi.")
        lines.extend([
            "",
            f"Tarama: {report.get('generated_at_utc', 'UTC zamanı bilinmiyor')}",
            "Bu bir araştırma uyarısıdır; alım sinyali veya başarı olasılığı değildir.",
            "Spot Early Radar otomatik emir vermez. Coini, likiditeyi ve grafiği manuel incele.",
        ])
        send_message(token, chat_id, "\n".join(lines)[:3900])
        print(f"TELEGRAM_ALERTS_SENT={min(len(alerts), 12)}")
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
