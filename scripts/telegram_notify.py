"""Send compact image-card spot early-watch alerts to Telegram; read-only research."""
from __future__ import annotations

import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from market_universe import is_non_crypto_wrapped_symbol

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "early_radar_report.json"
STATE_PATH = ROOT / "config" / "telegram_alert_state.json"
OUTCOME_PATH = ROOT / "config" / "telegram_alert_outcomes.json"
EARLY_STATE_PATH = ROOT / "config" / "telegram_early_watch_state.json"
# Alert eligibility is stage-based; scores are retained only as diagnostic report fields.
W, H = 1080, 1250
BG = "#0b101a"
PANEL = "#151f2e"
PANEL2 = "#1b2939"
BORDER = "#2a3a4d"
WHITE = "#eef4fb"
MUTED = "#9eacbd"
GREEN = "#23bd83"
RED = "#e45d75"
AMBER = "#f0bf58"


def font(size: int, bold: bool = False):
    path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def fmt(value, digits=8):
    return f"{value:.{digits}g}" if isinstance(value, (int, float)) else "—"


def pct(value):
    return f"{value:+.2f}%" if isinstance(value, (int, float)) else "—"


def trend_label(regimes, symbol, tf):
    state = regimes.get(symbol, {}).get(tf, {}).get("state", "unknown")
    return {"bullish": "YUKARI", "bearish": "AŞAĞI", "mixed": "KARMA", "unknown": "BELİRSİZ"}.get(state, "BELİRSİZ")


def _positive_number(value) -> bool:
    return isinstance(value, (int, float)) and value > 0


def should_send_alert(*, is_new: bool, cooldown_active: bool,
                      current_kind: str, previous_kind: str | None) -> bool:
    """Allow a higher-confirmation stage through the cooldown; suppress same/lower stages."""
    if not is_new:
        return False
    stage_rank = {"EARLY_WATCH": 1, "MOMENTUM_IGNITION": 2, "ENTRY_READY_SETUP": 3, "CONFIRMED_ENTRY_SETUP": 4}
    current_rank = stage_rank.get(current_kind, 0)
    previous_rank = stage_rank.get(previous_kind or "", 0)
    return not cooldown_active or current_rank > previous_rank


def build_alert_rows(report: dict, rules: dict | None = None) -> dict:
    """Return only execution-screened confirmed or strict entry-ready setups.

    Routine accumulation remains report-only. A trigger-near/retest setup can
    reach Telegram only when the scanner has already established a strict
    entry-ready state with structure, relative strength, execution quality and
    a supported >=1.5R structural target.
    """
    alert_rows = {}
    for row in report.get("candidates", []):
        symbol = str(row.get("symbol", ""))
        if not symbol or is_non_crypto_wrapped_symbol(symbol):
            continue
        confirmed = bool(row.get("breakout_state") == "confirmed" and row.get("breakout_stage_confirmed"))
        momentum = bool(row.get("momentum_ignition"))
        prebreakout = bool(
            row.get("entry_ready_prebreakout")
            and row.get("breakout_state") in {"approaching", "retest_watch"}
        )
        if not (confirmed or prebreakout or momentum):
            continue
        if row.get("quality_class") in {"high_execution_risk", "needs_data_review", "unknown"}:
            continue
        spread_value, stop_risk = row.get("spread_pct"), row.get("structural_risk_pct")
        if not isinstance(spread_value, (int, float)) or spread_value > 0.5:
            continue
        if not isinstance(stop_risk, (int, float)) or stop_risk <= 0 or stop_risk > (12 if (confirmed or momentum) else 10):
            continue
        price = row.get("price_last_closed_1h")
        invalidation = row.get("structural_invalidation_reference")
        if not _positive_number(price) or not _positive_number(invalidation) or invalidation >= price:
            continue
        tp1 = (row.get("take_profit_plan") or {}).get("tp1_reference")
        if not _positive_number(tp1) or tp1 <= price:
            continue
        reward_pct = (float(tp1) / float(price) - 1.0) * 100.0
        reward_risk = reward_pct / float(stop_risk)
        if reward_risk < 1.5:
            continue
        kind = "CONFIRMED_ENTRY_SETUP" if confirmed else "MOMENTUM_IGNITION" if momentum else "ENTRY_READY_SETUP"
        alert_rows[symbol] = {**row, "_alert_kind": kind,
                              "_reward_risk_reference": round(reward_risk, 2)}
    return alert_rows

def draw_card(row: dict, reason: str, regimes: dict) -> bytes:
    image = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(image)

    def rounded(box, fill=PANEL, outline=BORDER, radius=24, width=2):
        d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)

    def text(x, y, value, size=28, color=WHITE, bold=False):
        d.text((x, y), str(value), font=font(size, bold), fill=color)

    def section(y, label):
        text(42, y, label, 28, WHITE, True)

    symbol = str(row.get("symbol", "UNKNOWN"))
    price = row.get("price_last_closed_1h")
    entry_low, entry_high = row.get("entry_reference_low"), row.get("entry_reference_high")
    support, resistance = row.get("support_recent_48h"), row.get("resistance_recent_48h")
    stop_low, stop_high = row.get("atr_stop_zone_low"), row.get("atr_stop_zone_high")
    invalidation = row.get("structural_invalidation_reference")
    tp = row.get("take_profit_plan") or {}
    regimes = regimes or {}

    # Header
    rounded((28, 28, W-28, 150), fill=PANEL, outline=GREEN, radius=28, width=4)
    text(56, 48, symbol, 48, WHITE, True)
    text(58, 108, f"Son kapanış: {fmt(price)} USDT", 24, MUTED)
    rounded((770, 56, 1024, 116), fill="#0c4b3b", outline=GREEN, radius=20, width=2)
    text(805, 72, "SPOT RADAR", 24, GREEN, True)

    section(182, "BTC / ETH YÖNÜ")
    rounded((28, 225, 525, 340), fill=PANEL2)
    rounded((555, 225, W-28, 340), fill=PANEL2)
    text(52, 244, "BTC", 23, MUTED, True)
    text(52, 282, "1S", 20, MUTED); text(130, 277, trend_label(regimes, "BTC/USDT", "1h"), 25, GREEN if trend_label(regimes, "BTC/USDT", "1h") == "YUKARI" else RED if trend_label(regimes, "BTC/USDT", "1h") == "AŞAĞI" else WHITE, True)
    text(52, 312, "4S", 20, MUTED); text(130, 307, trend_label(regimes, "BTC/USDT", "4h"), 25, GREEN if trend_label(regimes, "BTC/USDT", "4h") == "YUKARI" else RED if trend_label(regimes, "BTC/USDT", "4h") == "AŞAĞI" else WHITE, True)
    text(580, 244, "ETH", 23, MUTED, True)
    text(580, 282, "1S", 20, MUTED); text(658, 277, trend_label(regimes, "ETH/USDT", "1h"), 25, GREEN if trend_label(regimes, "ETH/USDT", "1h") == "YUKARI" else RED if trend_label(regimes, "ETH/USDT", "1h") == "AŞAĞI" else WHITE, True)
    text(580, 312, "4S", 20, MUTED); text(658, 307, trend_label(regimes, "ETH/USDT", "4h"), 25, GREEN if trend_label(regimes, "ETH/USDT", "4h") == "YUKARI" else RED if trend_label(regimes, "ETH/USDT", "4h") == "AŞAĞI" else WHITE, True)

    section(365, "SİNYAL AŞAMASI / TEYİT")
    rounded((28, 408, W-28, 580))
    phase_label = {
        "ACCUMULATION_COMPRESSION_WATCH": "BİRİKİM / SIKIŞMA",
        "TRIGGER_NEAR": "KIRILIM TETİĞİ YAKIN",
        "CONFIRMED_BREAKOUT": "TEYİTLİ KIRILIM",
        "MOMENTUM_IGNITION_WATCH": "MOMENTUM HAREKETİ",
    }.get(str(row.get("alert_phase")), "YAPI İZLEMESİ")
    text(55, 416, phase_label, 34, GREEN if row.get("_alert_kind") != "EARLY_WATCH" else AMBER, True)
    text(55, 458, reason.upper(), 23, AMBER, True)
    # Removed overlapping legacy score disclaimer.
    # "Puan eşiği kullanılmaz · yapısal teyit ve risk kontrolleri kullanılır", 19, MUTED, True)
    breakout_label = {"approaching": "KIRILIM YAKIN", "confirmed": "KIRILIM ONAYLI", "retest_watch": "KIRILIM RETESTİ", "not_ready": "KIRILIM TEYİDİ YOK", "unknown": "KIRILIM VERİSİ EKSİK"}.get(str(row.get("breakout_state", "unknown")), "KIRILIM BELİRSİZ")
    text(55, 488, f"{breakout_label} · 1S hacim: {fmt(row.get('relative_volume_20h'), 3)}x", 19, GREEN if row.get("breakout_state") in {"approaching", "confirmed", "retest_watch"} else AMBER, True)
    signal_kind = {"CONFIRMED_ENTRY_SETUP": "TEYİTLİ KIRILIM", "MOMENTUM_IGNITION": "MOMENTUM TAKİP", "ENTRY_READY_SETUP": "GİRİŞE HAZIR YAPI", "EARLY_WATCH": "ERKEN HAZIRLIK"}.get(row.get("_alert_kind"), "YAPI İZLEMESİ")
    rr_label = fmt(row.get("_reward_risk_reference"), 2)
    text(55, 516, f"SİNYAL: {signal_kind} · R/R: {rr_label}R", 18, WHITE, True)
    text(55, 542, f"Hacim: {fmt(row.get('relative_volume_20h'), 4)}x · 1S: {pct(row.get('return_1h_pct'))} · 4S: {pct(row.get('return_4h_pct'))}", 18, MUTED)
    text(55, 565, "TEYİT: 1S kapanış direnç üstü · hacim ≥1,5x · BTC'ye göre 4S güç pozitif", 16, GREEN, True)

    section(590, "SPOT TAKİP PLANI")
    rounded((28, 632, W-28, 890))
    rows = [
        ("TAKİP ARALIĞI", f"{fmt(entry_low)}  –  {fmt(entry_high)}", WHITE),
        ("DESTEK", fmt(support), WHITE),
        ("DİRENÇ", fmt(resistance), WHITE),
        ("ATR STOP BÖLGESİ", f"{fmt(stop_low)}  –  {fmt(stop_high)}", RED),
        ("YAPI BOZULMA SEVİYESİ", fmt(invalidation), RED),
    ]
    y = 646
    for i, (label, value, color) in enumerate(rows):
        text(52, y, label, 21, MUTED, True)
        text(500, y-2, value, 25, color, True)
        if i < len(rows)-1:
            d.line((52, y+43, W-52, y+43), fill=BORDER, width=2)
        y += 51

    section(910, "REFERANS KÂR HEDEFLERİ")
    rounded((28, 950, W-28, 1155))
    targets = [
        ("TP1", tp.get("tp1_reference")),
        ("TP2", tp.get("tp2_reference")),
        ("TP3", tp.get("tp3_reference")),
    ]
    target_status = [
        tp.get("tp1_status", "—"),
        tp.get("tp2_status", "—"),
        tp.get("tp3_status", "—"),
    ]
    for i, (label, value) in enumerate(targets):
        y = 960 + i*61
        rounded((52, y, 150, y+42), fill="#0c4b3b" if value is not None else PANEL2,
                outline=GREEN if value is not None else BORDER, radius=12)
        text(76, y+7, label, 22, GREEN if value is not None else MUTED, True)
        text(190, y+5, (fmt(value) + (f" ({(float(value)/float(price)-1)*100:+.1f}%)" if value is not None and isinstance(price, (int, float)) and price > 0 else "")), 22, WHITE if value is not None else MUTED, True)
        status = target_status[i]
        status_text = {
            "STRUCTURE_TARGET_CONFIRMED": "Yapısal direnç hedefi",
            "STRUCTURE_TARGET_WITH_INTERMEDIATE_RESISTANCE": "Ara direnç var; aşılması gerekli",
            "STRUCTURE_TARGET_2": "Sonraki yapısal seviye",
            "STRUCTURE_TARGET_3": "İleri yapısal seviye",
            "MEASURED_MOVE_TARGET": "Kırılım ölçülü hareket hedefi",
            "ATR_BREAKOUT_EXTENSION": "ATR/risk tabanlı kırılım hedefi",
            "NO_STRUCTURAL_TARGET": "Yapısal hedef bulunamadı",
            "NO_STRUCTURAL_EXTENSION": "Desteklenen ek hedef yok",
            "TREND_NOT_SUPPORTIVE_FOR_TARGET": "4S trendi hedefi desteklemiyor",
            "BREAKOUT_CONFIRMATION_REQUIRED": "Kırılım teyidi gerekli",
            "ENTRY_EXTENDED_REASSESS_BEFORE_ALERT": "Giriş uzamış; yeniden değerlendir",
            "STRUCTURE_BASED_NEAR_RESISTANCE": "Direnç bazlı",
            "ATR_RISK_BASED_PROVISIONAL": "Geçici 1R referansı",
            "CONDITIONAL_EXTENSION_NOT_BASE_CASE": "Koşullu hedef",
            "SPECULATIVE_RUNNER_ONLY": "Spekülatif uzatma",
            "NOT_ISSUED_INSUFFICIENT_ROOM": "Yeterli alan yok",
            "NOT_ISSUED_INSUFFICIENT_CONFIRMATION_OR_ROOM": "Teyit/alan yetersiz",
            "NO_CLEAN_TP1": "Temiz TP1 yok",
            "SCENARIO_PLUS_20_ROOM_SUPPORTED": "+20% alan senaryosu uygun",
            "SCENARIO_PLUS_20_ROOM_TO_REVIEW_AGAINST_RESISTANCE": "+20% senaryosu; direnç kontrolü",
            "PLUS_20_SCENARIO_BLOCKED_BY_RESISTANCE": "+20% önünde direnç",
            "PLUS_20_SCENARIO_BLOCKED_BY_RESISTANCE_OR_UNKNOWN_DAILY_CONTEXT": "+20% direnç/veri yetersiz",
            "CONDITIONAL_PLUS_30_SCENARIO": "Koşullu +30% senaryosu",
            "SPECULATIVE_PLUS_50_EXTENSION": "Spekülatif +50% uzatma",
            "NOT_ISSUED_RESISTANCE_OR_BREAKOUT_CONFIRMATION": "Direnç/kırılım teyidi yetersiz",
        }.get(status, "Referans")
        text(650, y+9, status_text, 16, MUTED)
        if i < 2:
            d.line((52, y+51, W-52, y+51), fill=BORDER, width=2)

    # Libra is a secondary pattern hint; it never overrides the main radar score.
    libra_state = str(row.get("libra_state", "unknown")).upper()
    libra_direction = str(row.get("libra_direction") or "—").upper()
    libra_entry = row.get("libra_entry_786")
    libra_stop = row.get("libra_stop")
    libra_tp2 = row.get("libra_tp2_extension_1272")
    libra_tp3 = row.get("libra_tp3_extension_1618")
    if libra_state not in {"UNKNOWN", "NOT_DETECTED"}:
        text(48, 1165, f"LIBRA: {libra_state} · {libra_direction} · giriş {fmt(libra_entry)} · stop {fmt(libra_stop)} · hedefler {fmt(libra_tp2)}/{fmt(libra_tp3)}", 14, MUTED)
    section(1170, "BU SİNYALİ DESTEKLEYEN İŞARETLER")
    reasons = str(row.get("early_watch_reasons") or "")
    mapping = {
        "range_compression": "Fiyat sıkışması",
        "successive_higher_lows": "Yükselen dipler",
        "successive_higher_highs": "Yükselen tepeler",
        "positive_obv_style_flow_with_contained_price": "Pozitif hacim akışı",
        "multiweek_relative_strength": "Çok haftalık göreceli güç",
        "short_term_relative_strength": "Kısa vadeli göreceli güç",
        "volume_expansion_before_price_spike": "Fiyat sıçramadan hacim artışı",
        "price_near_1h_ema20": "1S EMA20 yakınında",
        "momentum_not_extreme": "Momentum aşırı değil",
        "strong_recent_4h_weakness": "Son 4S hareketi zayıf",
        "bullish_libra_inverse_head_shoulders_forming": "LIBRA ters O-B-O oluşumu",
        "bullish_libra_inverse_head_shoulders_neckline_close_break": "LIBRA boyun çizgisi kırılımı",
        "bearish_libra_head_shoulders_forming": "LIBRA O-B-O oluşumu",
        "bearish_libra_head_shoulders_neckline_close_break": "LIBRA boyun çizgisi kırılımı",
    }
    translated = [mapping.get(item.strip(), item.strip()) for item in reasons.split(";") if item.strip()]
    reason_line = " · ".join(translated[:3]) or "Yeterli açıklama verisi yok"
    # Keep the reason text inside the card; wrap to two lines.
    words, lines, current = reason_line.split(), [], ""
    for word in words:
        candidate = (current + " " + word).strip()
        if d.textlength(candidate, font=font(20)) > W-90 and current:
            lines.append(current); current = word
        else:
            current = candidate
    if current: lines.append(current)
    for i, line in enumerate(lines[:2]):
        text(48, 1190+i*22, line, 16, MUTED)
    if row.get("_alert_kind") == "EARLY_WATCH":
        text(48, 1226, "ERKEN TAKİP · İşlem sinyali değildir", 14, AMBER, True)
    # Compact footer: hide low-value raw pattern diagnostics.
    
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def telegram_request(token: str, method: str, fields: dict, photo: bytes | None = None) -> None:
    url = f"https://api.telegram.org/bot{token}/{method}"
    boundary = "----SpotRadarBoundary7MA4YWxkTrZu0gW"
    parts = []
    for key, value in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    if photo is not None:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"spot-radar.png\"\r\nContent-Type: image/png\r\n\r\n".encode() + photo + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    request = urllib.request.Request(url, data=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    # Respect Telegram HTTP 429 retry_after and retry transient network errors.
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 429 and attempt < 4:
                try:
                    retry_after = max(1, int(json.loads(body).get("parameters", {}).get("retry_after", 5)))
                except (ValueError, TypeError, json.JSONDecodeError):
                    retry_after = 5
                time.sleep(min(retry_after + 1, 60))
                continue
            raise RuntimeError(f"Telegram request failed: HTTP {exc.code}: {body[:300]}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt < 4:
                time.sleep(min(2 ** attempt, 16))
                continue
            raise RuntimeError(f"Telegram request failed after retries: {exc}") from exc
        if data.get("ok"):
            return
        parameters = data.get("parameters") or {}
        if data.get("error_code") == 429 and attempt < 4:
            time.sleep(min(max(1, int(parameters.get("retry_after", 5))) + 1, 60))
            continue
        raise RuntimeError(f"Telegram API error {data.get('error_code')}: {data.get('description', method)}")
    raise RuntimeError(f"Telegram request failed after retries for {method}")


def send_message(token: str, chat_id: str, message: str) -> None:
    telegram_request(token, "sendMessage", {"chat_id": chat_id, "text": message, "disable_web_page_preview": "true"})


def send_card(token: str, chat_id: str, row: dict, reason: str, regimes: dict, caption: str | None = None) -> None:
    image = draw_card(row, reason, regimes)
    caption = caption or f"🟢 {row.get('symbol', '?')} · SPOT RADAR"
    telegram_request(token, "sendPhoto", {"chat_id": chat_id, "caption": caption}, image)

def send_early_watch_card(token: str, chat_id: str, row: dict, regimes: dict) -> None:
    """Send informational early-watch observations using the standard Turkish image card."""
    card_row = {**row, "_alert_kind": "EARLY_WATCH"}
    caption = f"🟡 {row.get('symbol', '?')} · ERKEN İZLEME · BİRİKİM / SIKIŞMA TAKİBİ"
    send_card(
        token, chat_id, card_row,
        "ERKEN İZLEME · KIRILIM ÖNCESİ YAPI",
        regimes, caption=caption,
    )

def early_watch_cooldown_active(old: dict, now: datetime, cooldown_hours: float = 24) -> bool:
    """Only card-format deliveries count toward the early-watch cooldown.

    Legacy plain-text deliveries have no delivery_format marker and must be
    reissued once as image cards after the format migration.
    """
    if old.get("delivery_format") != "turkish_image_card_v1":
        return False
    last_sent = old.get("last_sent_utc")
    if not last_sent:
        return False
    try:
        last_dt = datetime.fromisoformat(str(last_sent).replace("Z", "+00:00"))
        return (now - last_dt).total_seconds() < cooldown_hours * 3600
    except (TypeError, ValueError):
        return False

def main() -> int:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    test_mode = "--test" in sys.argv
    if not token or not chat_id:
        print("TELEGRAM_ERROR: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID repository secret is missing.", file=sys.stderr)
        return 2
    if test_mode:
        demo = {
            "symbol": "TEST/USDT", "_alert_kind": "CONFIRMED_ENTRY_SETUP", "_reward_risk_reference": 2.4,
            "alert_phase": "CONFIRMED_BREAKOUT", "breakout_state": "confirmed",
            "price_last_closed_1h": 1.2345, "relative_volume_20h": 1.6,
            "return_1h_pct": 0.8, "return_4h_pct": 2.1,
            "entry_reference_low": 1.21, "entry_reference_high": 1.25,
            "support_recent_48h": 1.18, "resistance_recent_48h": 1.31,
            "atr_stop_zone_low": 1.14, "atr_stop_zone_high": 1.17,
            "structural_invalidation_reference": 1.13,
            "early_watch_reasons": "range_compression; positive_obv_style_flow_with_contained_price; short_term_relative_strength",
            "take_profit_plan": {"tp1_reference": 1.31, "tp2_reference": 1.38, "tp3_reference": 1.46},
        }
        send_card(token, chat_id, demo, "TEYİTLİ KIRILIM KART TESTİ", {
            "BTC/USDT": {"1h": {"state": "mixed"}, "4h": {"state": "bullish"}},
            "ETH/USDT": {"1h": {"state": "bullish"}, "4h": {"state": "mixed"}},
        }, caption="🧪 KART TASARIM TESTİ · ÖRNEK VERİ, GERÇEK SİNYAL DEĞİL")
        print("TELEGRAM_TEST_CARD_SENT=true")
        return 0

    if not REPORT.exists():
        print("TELEGRAM_SKIPPED: scan report not found.")
        return 0

    report = json.loads(REPORT.read_text(encoding="utf-8"))
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {"symbols": {}}
    previous = state.get("symbols", {})
    now = datetime.now(timezone.utc)
    current, alerts = {}, []

    rules = json.loads((ROOT / "config" / "early_radar_rules.json").read_text(encoding="utf-8"))
    alert_rows = build_alert_rows(report, rules)
    confirmed_count = sum(row.get("_alert_kind") == "CONFIRMED_ENTRY_SETUP" for row in alert_rows.values())
    early_watch_count = sum(bool(row.get("early_watch_candidate")) for row in report.get("all_results", []))
    for symbol, row in alert_rows.items():
        old = previous.get(symbol, {})
        active_before = bool(old.get("active", False)) and old.get("alert_kind") == row.get("_alert_kind")
        is_new = not active_before
        last_alert = old.get("last_alert_utc")
        cooldown_active = False
        if last_alert:
            try:
                last_alert_dt = datetime.fromisoformat(str(last_alert).replace("Z", "+00:00"))
                cooldown_active = (now - last_alert_dt).total_seconds() < float(rules.get("alert_cooldown_hours", 24)) * 3600
            except (TypeError, ValueError):
                cooldown_active = False
        send_now = should_send_alert(
            is_new=is_new,
            cooldown_active=cooldown_active,
            current_kind=str(row.get("_alert_kind") or ""),
            previous_kind=old.get("alert_kind"),
        )
        if send_now:
            if row.get("_alert_kind") == "MOMENTUM_IGNITION":
                reason = "YENİ MOMENTUM HAREKETİ · GEÇ KALMA RİSKİYLE TAKİP"
            elif row.get("_alert_kind") == "ENTRY_READY_SETUP":
                reason = "YENİ GİRİŞE HAZIR YAPI"
            elif row.get("_alert_kind") == "EARLY_WATCH":
                reason = "YENİ ERKEN İZLEME"
            else:
                reason = "YENİ TEYİTLİ KIRILIM"
            alerts.append((row, reason))
        current[symbol] = {
            "active": True, "alert_kind": row.get("_alert_kind"),
            "last_seen_utc": now.isoformat(),
            # Update last_alert_utc only after Telegram confirms successful delivery.
            "last_alert_utc": old.get("last_alert_utc"),
        }

    for symbol, old in previous.items():
        if symbol not in current:
            current[symbol] = {**old, "active": False}

    sent = 0
    delivery_failed = False
    # All Telegram cards are confirmed; rank by structural reward/risk then volume.
    def alert_priority(item):
        row = item[0]
        reward_risk = float(row.get("_reward_risk_reference") or 0)
        volume_ratio = float(row.get("relative_volume_20h") or 0)
        return reward_risk, volume_ratio
    alert_budget = max(0, int(rules.get("alert_budget_per_scan", 3)))
    ranked_alerts = sorted(alerts, key=alert_priority, reverse=True)[:alert_budget]
    persisted_symbols = dict(previous)
    delivered_symbols = set()
    for row, reason in ranked_alerts:
        symbol = str(row.get("symbol", ""))
        if row.get("_alert_kind") == "MOMENTUM_IGNITION":
            caption = f"🟣 {symbol} · MOMENTUM TAKİP · GÜÇLÜ HAREKET, GEÇ KALMA RİSKİ VAR"
        elif row.get("_alert_kind") == "ENTRY_READY_SETUP":
            caption = f"🟠 {symbol} · GİRİŞE HAZIR YAPI · KIRILIM/RETEST BÖLGESİ VE RİSK PLANI UYGUN"
        elif row.get("_alert_kind") == "EARLY_WATCH":
            caption = f"🟡 {symbol} · SADECE ERKEN İZLEME · TEYİT OLMADAN İŞLEM YOK"
        else:
            caption = f"✅ {symbol} · TEYİTLİ SPOT KIRILIM · KAPANIŞ / HACİM TEYİDİ"
        try:
            send_card(token, chat_id, row, reason, report.get("regimes", {}), caption=caption)
        except Exception as exc:
            print(f"TELEGRAM_DELIVERY_STOPPED: {type(exc).__name__}: {exc}", file=sys.stderr)
            delivery_failed = True
            break
        sent += 1
        delivered_symbols.add(symbol)
        current[symbol]["last_alert_utc"] = now.isoformat()
        outcome_data = json.loads(OUTCOME_PATH.read_text(encoding="utf-8")) if OUTCOME_PATH.exists() else {"alerts": []}
        outcome_data.setdefault("alerts", []).append({"alert_id": f"{symbol}|{now.isoformat()}", "symbol": symbol, "alerted_at_utc": now.isoformat(), "alert_kind": row.get("_alert_kind"), "exchange_source": row.get("exchange_source"), "entry_reference_price": row.get("price_last_closed_1h"), "phase": row.get("alert_phase"), "breakout_state": row.get("breakout_state"), "tradability_label": row.get("tradability_label"), "take_profit_plan": row.get("take_profit_plan", {}), "outcomes": {}})
        OUTCOME_PATH.write_text(json.dumps(outcome_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Persist each successful delivery immediately so later failures cannot resend it.
        persisted_symbols[symbol] = current[symbol]
        STATE_PATH.write_text(json.dumps({
            "updated_at_utc": now.isoformat(), "last_scan_at_utc": report.get("generated_at_utc"),
            "symbols": persisted_symbols
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Candidates omitted by the per-scan delivery cap must remain retryable next scan.
    for row, _reason in alerts:
        symbol = str(row.get("symbol", ""))
        if symbol not in delivered_symbols and symbol in current:
            current[symbol]["active"] = False
            current[symbol]["last_alert_utc"] = previous.get(symbol, {}).get("last_alert_utc")

    # Separate, informational early-watch lane: it surfaces developing bases
    # without weakening the strict actionable-alert gates above.
    early_state = json.loads(EARLY_STATE_PATH.read_text(encoding="utf-8")) if EARLY_STATE_PATH.exists() else {"symbols": {}}
    early_previous = early_state.get("symbols", {})
    early_current = dict(early_previous)
    early_rows = []
    actionable_symbols = set(alert_rows)
    for row in report.get("early_watchlist", []):
        symbol = str(row.get("symbol", ""))
        if not symbol or symbol in actionable_symbols or not row.get("early_watch_candidate"):
            continue
        if row.get("quality_class") in {"high_execution_risk", "needs_data_review", "unknown"}:
            continue
        spread = row.get("spread_pct")
        if not isinstance(spread, (int, float)) or spread > 0.75:
            continue
        price = row.get("price_last_closed_1h")
        if not _positive_number(price):
            continue
        old = early_previous.get(symbol, {})
        last_sent = old.get("last_sent_utc")
        cooling = early_watch_cooldown_active(old, now)
        early_current[symbol] = {
            "last_seen_utc": now.isoformat(),
            "last_sent_utc": last_sent,
            "delivery_format": old.get("delivery_format"),
        }
        if not cooling:
            early_rows.append(row)
    early_rows.sort(key=lambda r: (float(r.get("early_watch_score") or 0),
                                   float(r.get("relative_volume_20h") or 0)), reverse=True)
    early_sent = 0
    for row in early_rows[:3]:
        symbol = str(row.get("symbol"))
        try:
            # The early-watch lane is informational, but its delivery format must
            # match the established Spot Radar image card, never raw English text.
            send_early_watch_card(token, chat_id, row, report.get("regimes", {}))
        except Exception as exc:
            print(f"TELEGRAM_EARLY_WATCH_DELIVERY_FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            delivery_failed = True
            break
        early_sent += 1
        early_current[symbol]["last_sent_utc"] = now.isoformat()
        early_current[symbol]["delivery_format"] = "turkish_image_card_v1"
        # Include informational early-watch alerts in the same forward-outcome
        # dataset as actionable cards, preserving the originating exchange.
        outcome_data = json.loads(OUTCOME_PATH.read_text(encoding="utf-8")) if OUTCOME_PATH.exists() else {"alerts": []}
        outcome_data.setdefault("alerts", []).append({
            "alert_id": f"{symbol}|{now.isoformat()}",
            "symbol": symbol,
            "alerted_at_utc": now.isoformat(),
            "alert_kind": "EARLY_WATCH",
            "exchange_source": row.get("exchange_source"),
            "entry_reference_price": row.get("price_last_closed_1h"),
            "phase": row.get("alert_phase"),
            "breakout_state": row.get("breakout_state"),
            "tradability_label": row.get("tradability_label"),
            "take_profit_plan": row.get("take_profit_plan", {}),
            "outcomes": {},
        })
        OUTCOME_PATH.write_text(json.dumps(outcome_data, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
        EARLY_STATE_PATH.write_text(json.dumps({
            "updated_at_utc": now.isoformat(), "symbols": early_current
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"TELEGRAM_EARLY_WATCH_SENT={early_sent}")
    print(f"TELEGRAM_EARLY_WATCH_QUEUED={len(early_rows)}")

    print(f"TELEGRAM_ALERTS_SENT={sent}")
    print(f"TELEGRAM_ACTIONABLE_CANDIDATES={len(alert_rows)}")
    print(f"TELEGRAM_CONFIRMED_CANDIDATES={confirmed_count}")
    print(f"RESEARCH_EARLY_WATCH_CANDIDATES_NOT_SENT={early_watch_count}")

    if delivery_failed:
        return 1
    STATE_PATH.write_text(json.dumps({
        "updated_at_utc": now.isoformat(), "last_scan_at_utc": report.get("generated_at_utc"), "symbols": current
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("TELEGRAM_STATE_UPDATED=true")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"TELEGRAM_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
