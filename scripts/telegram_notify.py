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

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "early_radar_report.json"
STATE_PATH = ROOT / "config" / "telegram_alert_state.json"
OUTCOME_PATH = ROOT / "config" / "telegram_alert_outcomes.json"
# Display a unified 70-100 potential/quality ranking; not a calibrated probability.
UPGRADE_POINTS = 5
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


def potential_score_70plus(row: dict) -> int:
    """Return explicit top-ten rank; never manufacture a score or probability."""
    try:
        return int(row.get("top10_rank") or 0)
    except (TypeError, ValueError):
        return 0

def trend_label(regimes, symbol, tf):
    state = regimes.get(symbol, {}).get(tf, {}).get("state", "unknown")
    return {"bullish": "YUKARI", "bearish": "AŞAĞI", "mixed": "KARMA", "unknown": "BELİRSİZ"}.get(state, "BELİRSİZ")


# MEXC lists tokenized equities alongside crypto spot pairs. They are not part
# of this altcoin early-move radar and can otherwise dominate the top-ten ranking.
EQUITY_LINKED_BASES = {
    "GOOGLON", "MSFTON", "PLTRON", "AAPLON", "METAON", "CRMON",
    "AMZNON", "DISON", "CVXON", "GMEON", "ABNBON", "METAX",
    "TSLAON", "NVDAON", "NFLXON", "MSTRON", "COINON", "HOODON",
    "ORCLON", "AVGOON", "INTCON", "JPMON", "VON", "MAON",
    "SHARE", "PBRON", "COSTON", "WMTON", "XOMON",
    # Commodity-backed tokens are not directional altcoin momentum candidates.
    "PAXG", "XAUT", "GOLD(PAXG)",
}


def is_equity_linked_symbol(symbol: str) -> bool:
    base = str(symbol or "").split("/")[0].upper()
    return base in EQUITY_LINKED_BASES


def is_commodity_linked_symbol(symbol: str) -> bool:
    # Catch wrapped exchange symbols like GOLD(XAUT)/USDT as well as XAUT/USDT.
    base = str(symbol or "").split("/")[0].upper()
    return any(token in base for token in ("XAUT", "PAXG", "GOLD"))


def _positive_number(value) -> bool:
    return isinstance(value, (int, float)) and value > 0


def alert_tracking_score(row: dict) -> int:
    """Track the relevant raw score for deduplication; scores are not probabilities."""
    if row.get("_alert_kind") == "EARLY_WATCH":
        value = row.get("early_watch_score")
    elif row.get("_alert_kind") == "MOMENTUM_IGNITION":
        value = row.get("momentum_ignition_score")
    else:
        value = row.get("research_rank_percentile")
    try:
        return int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def build_alert_rows(report: dict, rules: dict | None = None) -> dict:
    """Build distinct confirmed-entry and early-watch alerts with explicit safety gates."""
    rules = rules or {}
    alert_rows = {}
    for row in report.get("candidates", []):
        symbol = str(row.get("symbol", ""))
        if not symbol or is_equity_linked_symbol(symbol) or is_commodity_linked_symbol(symbol):
            continue
        if row.get("breakout_state") != "confirmed":
            continue
        if row.get("setup_tier") in {"C_HIGH_RISK_OR_UNCONFIRMED", "REJECT_OR_LOW_SETUP_QUALITY"}:
            continue
        if row.get("quality_class") in {"high_execution_risk", "needs_data_review", "unknown"}:
            continue
        spread_value, stop_risk = row.get("spread_pct"), row.get("structural_risk_pct")
        if not isinstance(spread_value, (int, float)) or spread_value > 0.5:
            continue
        if not isinstance(stop_risk, (int, float)) or stop_risk > 12:
            continue
        price = row.get("price_last_closed_1h")
        entry_low, entry_high = row.get("entry_reference_low"), row.get("entry_reference_high")
        invalidation = row.get("structural_invalidation_reference")
        tp1 = (row.get("take_profit_plan") or {}).get("tp1_reference")
        if not all(_positive_number(v) for v in (price, entry_low, entry_high, invalidation, tp1)):
            continue
                min_tp1_pct = float(rules.get("confirmed_min_tp1_upside_pct", 8.0))
        min_reward_risk = float(rules.get("confirmed_min_reward_risk", 2.0))
        target_upside_pct = (tp1 / price - 1.0) * 100.0
        stop_risk_pct = (price - invalidation) / price * 100.0
        reward_risk = target_upside_pct / stop_risk_pct if stop_risk_pct > 0 else 0.0
        if not (entry_low <= price <= entry_high and invalidation < price
                and target_upside_pct >= min_tp1_pct and reward_risk >= min_reward_risk):
            continue
        alert_rows[symbol] = {**row, "_alert_kind": "CONFIRMED_ENTRY_SETUP"}

    min_early_score = int(rules.get("early_watch_min_score", 30))
    for row in report.get("all_results", []):
        symbol = str(row.get("symbol", ""))
        if not symbol or symbol in alert_rows or is_equity_linked_symbol(symbol) or is_commodity_linked_symbol(symbol):
            continue
        momentum_candidate = bool(row.get("momentum_ignition_candidate")) and row.get("alert_phase") == "MOMENTUM_IGNITION"
        early_candidate = bool(row.get("early_watch_candidate")) and row.get("alert_phase") in {
            "ACCUMULATION_COMPRESSION_WATCH", "TRIGGER_NEAR"
        }
        # Keep preparation-only candidates in reports; Telegram is for meaningful triggers.
        if not momentum_candidate:
            continue
        if row.get("breakout_state") not in {"approaching", "confirmed"}:
            continue
        min_momentum_score = int(rules.get("momentum_ignition_min_score", 8))
        if momentum_score < min_momentum_score:
            continue
        try:
            early_score = int(row.get("early_watch_score") or 0)
            momentum_score = int(row.get("momentum_ignition_score") or 0)
        except (TypeError, ValueError):
            continue
        if early_candidate and not momentum_candidate and early_score < min_early_score:
            continue
        if row.get("quality_class") in {"high_execution_risk", "needs_data_review", "unknown"}:
            continue
        # Do not push an unconfirmed discovery alert when the first 48h resistance
        # leaves only a tiny immediate upside. Keep it in the scan report for review.
        room = row.get("nearest_overhead_resistance_room_pct")
        if room is None:
            room = row.get("resistance_room_pct")
        min_room = float(rules.get("early_alert_min_resistance_room_pct", 5.0))
        if (row.get("breakout_state") != "confirmed" and isinstance(room, (int, float))
                and 0 < room < min_room):
            continue
        # Early discovery is not an execution approval. Do not suppress it solely
        # because a distant +20% structural target is absent.
        price = row.get("price_last_closed_15m") if momentum_candidate else row.get("price_last_closed_1h")
        if not _positive_number(price):
            continue
        spread_value, stop_risk = row.get("spread_pct"), row.get("structural_risk_pct")
        if not isinstance(spread_value, (int, float)) or spread_value > 0.5:
            continue
        if not isinstance(stop_risk, (int, float)) or stop_risk > 12:
            continue
        entry_low, entry_high = row.get("entry_reference_low"), row.get("entry_reference_high")
        invalidation = row.get("structural_invalidation_reference")
        if not _positive_number(invalidation) or invalidation >= price:
            continue
        if not momentum_candidate:
            if not all(_positive_number(v) for v in (entry_low, entry_high)):
                continue
            if not (entry_low <= price <= entry_high):
                continue
        alert_row = {**row, "_alert_kind": "MOMENTUM_IGNITION" if momentum_candidate else "EARLY_WATCH"}
        if momentum_candidate:
            alert_row["price_last_closed_1h"] = price
        alert_rows[symbol] = alert_row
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
    score = potential_score_70plus(row)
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

    section(365, "ERKEN İZLEME / SİNYAL GÜCÜ")
    rounded((28, 408, W-28, 550))
    if row.get("_alert_kind") == "MOMENTUM_IGNITION":
        text(55, 416, f"15D ERKEN İVME: {int(row.get('momentum_ignition_score') or 0)} PUAN", 36, GREEN, True)
    elif row.get("_alert_kind") == "EARLY_WATCH":
        text(55, 416, f"ERKEN İZLEME: {int(row.get('early_watch_score') or 0)}/44", 36, AMBER, True)
    else:
        text(55, 416, f"ARAŞTIRMA SIRASI: %{float(row.get('research_rank_percentile') or 0):.1f}", 36, GREEN, True)
    text(480, 430, reason.upper(), 23, AMBER, True)
    text(55, 458, "Puan olasılık değildir · izleme sinyali, alım emri değil", 20, AMBER, True)
    breakout_label = {"approaching": "KIRILIM YAKIN", "confirmed": "KIRILIM ONAYLI", "retest_watch": "KIRILIM RETESTİ", "not_ready": "KIRILIM TEYİDİ YOK", "unknown": "KIRILIM VERİSİ EKSİK"}.get(str(row.get("breakout_state", "unknown")), "KIRILIM BELİRSİZ")
    text(55, 484, f"{breakout_label} · 15D: {pct(row.get('return_15m_pct'))} · hacim: {fmt(row.get('relative_volume_15m'), 3)}x", 19, GREEN if row.get("_alert_kind") == "MOMENTUM_IGNITION" or row.get("breakout_state") in {"approaching", "confirmed", "retest_watch"} else AMBER, True)
    main_score = row.get("score")
    tier = str(row.get("setup_tier", ""))
    tier_label = {
        "A": "YÜKSEK KALİTE",
        "B": "KOŞULLU",
        "A_HIGH_QUALITY": "YÜKSEK KALİTE",
        "B_WATCH_OR_CONDITIONAL": "KOŞULLU",
        "C_HIGH_RISK_OR_UNCONFIRMED": "RİSKLİ / TEYİTSİZ",
        "REJECT_OR_LOW_SETUP_QUALITY": "DÜŞÜK KALİTE / ELE",
    }.get(tier, "KALİTE SINIFI BELİRSİZ")
    text(55, 507, f"İŞLEM UYGUNLUĞU: {tier_label} · LİKİDİTE: {row.get('tradability_label', 'BELİRSİZ')}", 19, WHITE, True)
    text(55, 533, f"Hacim: {fmt(row.get('relative_volume_20h'), 4)}x · 1S: {pct(row.get('return_1h_pct'))} · 4S: {pct(row.get('return_4h_pct'))}", 18, MUTED)

    section(560, "SPOT TAKİP PLANI")
    rounded((28, 604, W-28, 880))
    rows = [
        ("TAKİP ARALIĞI", f"{fmt(entry_low)}  –  {fmt(entry_high)}", WHITE),
        ("DESTEK", fmt(support), WHITE),
        ("DİRENÇ", fmt(resistance), WHITE),
        ("ATR STOP BÖLGESİ", f"{fmt(stop_low)}  –  {fmt(stop_high)}", RED),
        ("YAPI BOZULMA SEVİYESİ", fmt(invalidation), RED),
    ]
    y = 622
    for i, (label, value, color) in enumerate(rows):
        text(52, y, label, 21, MUTED, True)
        text(500, y-2, value, 25, color, True)
        if i < len(rows)-1:
            d.line((52, y+43, W-52, y+43), fill=BORDER, width=2)
        y += 51

    section(905, "REFERANS KÂR HEDEFLERİ")
    rounded((28, 949, W-28, 1155))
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
            "NO_STRUCTURAL_TARGET_AT_OR_ABOVE_MINIMUM": "Yapı +20% hedefini desteklemiyor",
            "NO_STRUCTURAL_EXTENSION": "Desteklenen ek hedef yok",
            "TREND_NOT_SUPPORTIVE_FOR_PLUS_20": "4S trendi hedefi desteklemiyor",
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
    section(1180, "BU SİNYALİ DESTEKLEYEN İŞARETLER")
    reasons = str(row.get("momentum_ignition_reasons") or "") if row.get("_alert_kind") == "MOMENTUM_IGNITION" else str(row.get("early_watch_reasons") or "")
    mapping = {
        "range_compression": "Fiyat sıkışması",
        "positive_obv_style_flow_with_contained_price": "Pozitif hacim akışı",
        "multiweek_relative_strength": "Çok haftalık göreceli güç",
        "short_term_relative_strength": "Kısa vadeli göreceli güç",
        "volume_expansion_before_price_spike": "Fiyat sıçramadan hacim artışı",
        "price_near_1h_ema20": "1S EMA20 yakınında",
        "momentum_not_extreme": "Momentum aşırı değil",
        "15m_volume_at_least_2x": "15 dk hacim 2 katın üzerinde",
        "15m_volume_expansion": "15 dk hacim artışı",
        "15m_positive_price_impulse_not_overextended": "15 dk pozitif ivme",
        "15m_positive_price_progress": "15 dk fiyat ilerlemesi",
        "15m_close_above_prior_20_bar_high": "15 dk önceki 20 mum zirvesi kırıldı",
        "15m_resistance_within_1pct": "15 dk direnç %1 yakınında",
        "15m_relative_strength_vs_btc": "BTC'ye karşı kısa vade güç",
        "1h_context_not_severely_weak_or_extended": "1 saatlik yapı aşırı zayıf değil",
        "1h_volume_confirms_15m_move": "1 saatlik hacim teyidi",
        "range_compression_before_trigger": "Kırılım öncesi sıkışma",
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
        text(48, 1195+i*24, line, 18, MUTED)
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

def main() -> int:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    test_mode = "--test" in sys.argv
    if not token or not chat_id:
        print("TELEGRAM_SKIPPED: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID repository secrets.")
        return 0
    if test_mode:
        demo = {
            "symbol": "TEST/USDT", "_alert_kind": "EARLY_WATCH", "early_watch_score": 35,
            "price_last_closed_1h": 1.2345, "relative_volume_20h": 1.6,
            "return_1h_pct": 0.8, "return_4h_pct": 2.1,
            "entry_reference_low": 1.21, "entry_reference_high": 1.25,
            "support_recent_48h": 1.18, "resistance_recent_48h": 1.31,
            "atr_stop_zone_low": 1.14, "atr_stop_zone_high": 1.17,
            "structural_invalidation_reference": 1.13,
            "early_watch_reasons": "range_compression; positive_obv_style_flow_with_contained_price; short_term_relative_strength",
            "take_profit_plan": {"tp1_reference": 1.31, "tp2_reference": 1.38, "tp3_reference": 1.46},
        }
        send_card(token, chat_id, demo, "KART TESTİ", {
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
    early_watch_count = sum(row.get("_alert_kind") == "EARLY_WATCH" for row in alert_rows.values())
    for symbol, row in alert_rows.items():
        score = alert_tracking_score(row)
        old = previous.get(symbol, {})
        last_score = int(old.get("score") or 0)
        active_before = bool(old.get("active", False)) and old.get("alert_kind") == row.get("_alert_kind")
        is_new = not active_before
        upgraded = active_before and score >= last_score + UPGRADE_POINTS
        last_alert = old.get("last_alert_utc")
        cooldown_active = False
        if last_alert:
            try:
                last_alert_dt = datetime.fromisoformat(str(last_alert).replace("Z", "+00:00"))
                cooldown_active = (now - last_alert_dt).total_seconds() < float(rules.get("alert_cooldown_hours", 24)) * 3600
            except (TypeError, ValueError):
                cooldown_active = False
        send_now = (is_new or upgraded) and not cooldown_active
        if send_now:
            if row.get("_alert_kind") == "EARLY_WATCH":
                reason = ("YENİ ERKEN İZLEME" if is_new else f"ERKEN İZLEME PUANI +{score-last_score}")
            else:
                reason = ("YENİ TEYİTLİ GİRİŞ" if is_new else f"ARAŞTIRMA SIRASI +{score-last_score}")
            alerts.append((row, reason))
        current[symbol] = {
            "score": score, "active": True, "alert_kind": row.get("_alert_kind"),
            "last_seen_utc": now.isoformat(),
            # Update last_alert_utc only after Telegram confirms successful delivery.
            "last_alert_utc": old.get("last_alert_utc"),
        }

    for symbol, old in previous.items():
        if symbol not in current:
            current[symbol] = {**old, "active": False}

    sent = 0
    delivery_failed = False
    # Prefer confirmed-entry cards, then the strongest early-watch candidates.
    def alert_priority(item):
        row = item[0]
        kind_priority = 2 if row.get("_alert_kind") == "CONFIRMED_ENTRY_SETUP" else 1 if row.get("_alert_kind") == "MOMENTUM_IGNITION" else 0
        score_value = (float(row.get("research_rank_percentile") or 0) if kind_priority == 2
                       else float(row.get("momentum_ignition_score") or 0) if kind_priority == 1
                       else float(row.get("early_watch_score") or 0))
        return kind_priority, score_value
    ranked_alerts = sorted(alerts, key=alert_priority, reverse=True)[:3]
    persisted_symbols = dict(previous)
    delivered_symbols = set()
    for row, reason in ranked_alerts:
        symbol = str(row.get("symbol", ""))
        if row.get("_alert_kind") == "MOMENTUM_IGNITION":
            caption = f"⚡ {symbol} · 15D KIRILIM İZLEMESİ · TEYİT BEKLE · ALIM EMRİ DEĞİLDİR"
        elif row.get("_alert_kind") == "EARLY_WATCH":
            caption = f"🟡 {symbol} · SADECE ERKEN İZLEME · TEYİT OLMADAN İŞLEM YOK"
        else:
            caption = f"✅ {symbol} · TEYİTLİ SPOT SETUP · ARAŞTIRMA SIRASI %{float(row.get('research_rank_percentile') or 0):.1f}"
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
        outcome_data.setdefault("alerts", []).append({"alert_id": f"{symbol}|{now.isoformat()}", "symbol": symbol, "alerted_at_utc": now.isoformat(), "alert_kind": row.get("_alert_kind"), "entry_reference_price": row.get("price_last_closed_1h"), "price_last_closed_15m": row.get("price_last_closed_15m"), "momentum_ignition_score": row.get("momentum_ignition_score"), "momentum_ignition_reasons": row.get("momentum_ignition_reasons"), "phase": row.get("alert_phase"), "breakout_state": row.get("breakout_state"), "top10_rank": row.get("top10_rank"), "research_rank_percentile": row.get("research_rank_percentile"), "early_watch_score": row.get("early_watch_score"), "score_components": row.get("score_components", {}), "tradability_label": row.get("tradability_label"), "target_20_potential_eligible": row.get("target_20_potential_eligible", False), "take_profit_plan": row.get("take_profit_plan", {}), "outcomes": {}})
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

    print(f"TELEGRAM_ALERTS_SENT={sent}")
    print(f"TELEGRAM_ACTIONABLE_CANDIDATES={len(alert_rows)}")
    print(f"TELEGRAM_CONFIRMED_CANDIDATES={confirmed_count}")
    print(f"TELEGRAM_EARLY_WATCH_CANDIDATES={early_watch_count}")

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
