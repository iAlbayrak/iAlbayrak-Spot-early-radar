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

from market_universe import is_leveraged_product, is_non_crypto_wrapped_symbol

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "early_radar_report.json"
STATE_PATH = ROOT / "config" / "telegram_alert_state.json"
OUTCOME_PATH = ROOT / "config" / "telegram_alert_outcomes.json"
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
    """Send once per symbol setup lifecycle; stage upgrades never create a second card."""
    return bool(is_new and not cooldown_active)


def build_alert_rows(report: dict, rules: dict | None = None, rejection_log: list | None = None) -> dict:
    """Return one unified, execution-screened spot entry plan per eligible symbol.

    Routine early-watch stays report-only. A strict early-entry setup may alert
    before the breakout trigger; momentum ignition may alert only while its
    continuation limits and the same stop/target/execution checks remain valid.
    """
    alert_rows = {}

    def reject(symbol: str, reason: str) -> None:
        if rejection_log is not None:
            rejection_log.append({"symbol": symbol, "reason": reason})

    regimes = report.get("regimes", {})
    btc = regimes.get("BTC/USDT", {})
    eth = regimes.get("ETH/USDT", {})
    broad_risk_off = all(
        benchmark.get(tf, {}).get("state") == "bearish"
        for benchmark in (btc, eth) for tf in ("4h", "1d")
    )
    for row in report.get("candidates", []):
        symbol = str(row.get("symbol", ""))
        if not symbol:
            reject("UNKNOWN", "missing_symbol")
            continue
        if is_non_crypto_wrapped_symbol(symbol) or is_leveraged_product(symbol):
            reject(symbol, "non_crypto_or_leveraged_filter")
            continue
        breakout_state = row.get("breakout_state")
        confirmed = bool(breakout_state == "confirmed" and row.get("breakout_stage_confirmed"))
        prebreakout = bool(
            row.get("entry_ready_prebreakout")
            and breakout_state in {"approaching", "retest_watch"}
        )
        # This is not the loose early-watch lane: early_entry_ready already
        # requires structure, context, spread, stop and >=1.5R in the scanner.
        early_entry = bool(row.get("early_entry_ready") and breakout_state == "not_ready")
        # Momentum ignition is only eligible as a controlled continuation entry,
        # not as permission to chase an arbitrary vertical candle.
        try:
            momentum_volume = float(row.get("relative_volume_20h") or 0)
            momentum_return_1h = float(row.get("return_1h_pct") or 0)
            momentum_return_4h = float(row.get("return_4h_pct") or 0)
            momentum_rs_4h = float((row.get("relative_strength_vs_btc_pct_points") or {}).get("4h") or 0)
        except (TypeError, ValueError):
            momentum_volume = momentum_return_1h = momentum_return_4h = momentum_rs_4h = 0
        momentum = bool(
            row.get("momentum_ignition")
            and breakout_state in {"confirmed", "confirmed_extended"}
            and momentum_volume >= 3.0
            and momentum_return_4h >= 6.0
            and momentum_return_1h <= 12.0
            and momentum_return_4h <= 25.0
            and momentum_rs_4h > 0
        )
        if not (confirmed or prebreakout or early_entry or momentum):
            reject(symbol, "no_actionable_entry_stage")
            continue
        # In synchronized BTC+ETH weakness, require coin-specific bullish divergence.
        try:
            relative_strength_4h = float((row.get("relative_strength_vs_btc_pct_points") or {}).get("4h") or 0)
        except (TypeError, ValueError):
            relative_strength_4h = 0.0
        # The scanner already requires non-bearish 4h/daily context and positive
        # 4h relative strength for strict entries. Do not add a second, stricter
        # bullish-only veto here: mixed-but-leading coins were being suppressed.
        if broad_risk_off and not (
            row.get("trend_4h") in {"bullish", "mixed"}
            and row.get("trend_1d") in {"bullish", "mixed"}
            and relative_strength_4h > 0
        ):
            reject(symbol, "btc_eth_risk_off_without_coin_divergence")
            continue
        if row.get("quality_class") in {"high_execution_risk", "needs_data_review", "unknown"}:
            reject(symbol, f"quality_class_{row.get('quality_class')}")
            continue
        spread_value, stop_risk = row.get("spread_pct"), row.get("structural_risk_pct")
        if not isinstance(spread_value, (int, float)) or spread_value > 0.5:
            reject(symbol, "spread_missing_or_above_0_5_pct")
            continue
        if not isinstance(stop_risk, (int, float)) or stop_risk <= 0 or stop_risk > (12 if (confirmed or momentum) else 10):
            reject(symbol, "structural_stop_risk_missing_or_above_limit")
            continue
        price = row.get("price_last_closed_1h")
        invalidation = row.get("structural_invalidation_reference")
        if not _positive_number(price) or not _positive_number(invalidation) or invalidation >= price:
            reject(symbol, "invalid_or_missing_structural_invalidation")
            continue
        tp1 = (row.get("take_profit_plan") or {}).get("tp1_reference")
        if not _positive_number(tp1) or tp1 <= price:
            reject(symbol, "missing_or_non_upside_tp1")
            continue
        reward_pct = (float(tp1) / float(price) - 1.0) * 100.0
        # A Telegram TP1 must be a genuinely reachable, observed structural
        # resistance target with at least the configured upside. Never promote
        # an arbitrary +10% scenario or ATR projection into a structural target.
        min_tp1_upside = float((rules or {}).get("telegram_min_tp1_upside_pct", 10.0))
        tp1_plan = row.get("take_profit_plan") or {}
        tp1_status = tp1_plan.get("tp1_status")
        tp1_source = str(tp1_plan.get("tp1_source") or "")
        structural_target = (
            tp1_status in {"STRUCTURE_TARGET_CONFIRMED", "STRUCTURE_TARGET_WITH_INTERMEDIATE_RESISTANCE"}
            and tp1_source in {"RESISTANCE_1H", "RESISTANCE_4H", "RESISTANCE_1D"}
        )
        if not structural_target:
            reject(symbol, "tp1_not_supported_by_observed_structure")
            continue
        if reward_pct < min_tp1_upside:
            reject(symbol, "tp1_below_configured_minimum_upside")
            continue
        reward_risk = reward_pct / float(stop_risk)
        if reward_risk < 1.5:
            reject(symbol, "reward_risk_below_1_5")
            continue
        kind = "SPOT_ENTRY_PLAN"
        alert_rows[symbol] = {**row, "_alert_kind": kind,
                              "_tp1_upside_pct": round(reward_pct, 2),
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
    text(52, 282, "4S", 20, MUTED); text(130, 277, trend_label(regimes, "BTC/USDT", "4h"), 25, GREEN if trend_label(regimes, "BTC/USDT", "4h") == "YUKARI" else RED if trend_label(regimes, "BTC/USDT", "4h") == "AŞAĞI" else WHITE, True)
    text(52, 312, "1G", 20, MUTED); text(130, 307, trend_label(regimes, "BTC/USDT", "1d"), 25, GREEN if trend_label(regimes, "BTC/USDT", "1d") == "YUKARI" else RED if trend_label(regimes, "BTC/USDT", "1d") == "AŞAĞI" else WHITE, True)
    text(580, 244, "ETH", 23, MUTED, True)
    text(580, 282, "4S", 20, MUTED); text(658, 277, trend_label(regimes, "ETH/USDT", "4h"), 25, GREEN if trend_label(regimes, "ETH/USDT", "4h") == "YUKARI" else RED if trend_label(regimes, "ETH/USDT", "4h") == "AŞAĞI" else WHITE, True)
    text(580, 312, "1G", 20, MUTED); text(658, 307, trend_label(regimes, "ETH/USDT", "1d"), 25, GREEN if trend_label(regimes, "ETH/USDT", "1d") == "YUKARI" else RED if trend_label(regimes, "ETH/USDT", "1d") == "AŞAĞI" else WHITE, True)

    section(365, "SİNYAL AŞAMASI / TEYİT")
    rounded((28, 408, W-28, 580))
    phase_label = ("KIRILIM SEVİYESİ TUTULUYOR" if row.get("breakout_state") == "confirmed"
                   else "GİRİŞ BÖLGESİ UYGUN")
    text(55, 416, phase_label, 34, GREEN, True)
    text(55, 458, reason.upper(), 23, AMBER, True)
    # Removed overlapping legacy score disclaimer.
    # "Puan eşiği kullanılmaz · yapısal teyit ve risk kontrolleri kullanılır", 19, MUTED, True)
    breakout_label = {"approaching": "KIRILIM YAKIN", "confirmed": "KIRILIM ONAYLI", "retest_watch": "KIRILIM RETESTİ", "not_ready": "KIRILIM TEYİDİ YOK", "unknown": "KIRILIM VERİSİ EKSİK"}.get(str(row.get("breakout_state", "unknown")), "KIRILIM BELİRSİZ")
    text(55, 488, f"{breakout_label} · 1S hacim: {fmt(row.get('relative_volume_20h'), 3)}x", 19, GREEN if row.get("breakout_state") in {"approaching", "confirmed", "retest_watch"} else AMBER, True)
    signal_kind = "TEKİL SPOT İŞLEM PLANI"
    rr_label = fmt(row.get("_reward_risk_reference"), 2)
    text(55, 516, f"SİNYAL: {signal_kind} · R/R: {rr_label}R", 18, WHITE, True)
    text(55, 542, f"Hacim: {fmt(row.get('relative_volume_20h'), 4)}x · 1S: {pct(row.get('return_1h_pct'))} · 4S: {pct(row.get('return_4h_pct'))}", 18, MUTED)
    confirmation_text = ("TEYİT: 1S kapanış direnç üstü · hacim ≥1,5x · BTC'ye göre 4S güç pozitif"
                         if row.get("breakout_state") == "confirmed"
                         else "TEYİT: 4S yapı · günlük bağlam · direnç bölgesi · stop/hedef/RR uygun")
    text(55, 565, confirmation_text, 16, GREEN, True)

    section(590, "SPOT GİRİŞ PLANI")
    rounded((28, 632, W-28, 890))
    rows = [
        ("GİRİŞ ARALIĞI", f"{fmt(entry_low)}  –  {fmt(entry_high)}", WHITE),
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
        print("TELEGRAM_ERROR: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID repository secret is missing.", file=sys.stderr)
        return 2
    if test_mode:
        demo = {
            "symbol": "TEST/USDT", "_alert_kind": "SPOT_ENTRY_PLAN", "_reward_risk_reference": 2.4,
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
    early_watch_count = sum(bool(row.get("early_watch_candidate")) for row in report.get("all_results", []))
    for symbol, row in alert_rows.items():
        old = previous.get(symbol, {})
        active_before = bool(old.get("active", False))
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
            reason = "YENİ SPOT İŞLEM FIRSATI"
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
    # Keep notification volume deliberately low; choose the strongest actionable plans.
    def alert_priority(item):
        row = item[0]
        # Prefer a qualified trigger/retest location over a post-breakout entry
        # when both compete for the limited card slots; extended breaks are
        # already filtered by the scanner.
        timing_priority = (
            2 if row.get("early_entry_ready")
            else 1 if row.get("breakout_state") in {"approaching", "retest_watch"}
            else 0
        )
        reward_risk = float(row.get("_reward_risk_reference") or 0)
        relative_strength = float((row.get("relative_strength_vs_btc_pct_points") or {}).get("4h") or 0)
        volume_ratio = float(row.get("relative_volume_20h") or 0)
        return timing_priority, reward_risk, relative_strength, volume_ratio
    alert_budget = max(0, int(rules.get("alert_budget_per_scan", 3)))
    ranked_alerts = sorted(alerts, key=alert_priority, reverse=True)[:alert_budget]
    persisted_symbols = dict(previous)
    delivered_symbols = set()
    for row, reason in ranked_alerts:
        symbol = str(row.get("symbol", ""))
        caption = f"🟢 {symbol} · SPOT İŞLEM PLANI · GİRİŞ / STOP / HEDEF KOŞULLARI UYGUN"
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
        outcome_data.setdefault("alerts", []).append({"alert_id": f"{symbol}|{now.isoformat()}", "symbol": symbol, "alerted_at_utc": now.isoformat(), "alert_kind": row.get("_alert_kind"), "exchange_source": row.get("exchange_source"), "entry_reference_price": row.get("price_last_closed_1h"), "phase": row.get("alert_phase"), "breakout_state": row.get("breakout_state"), "tradability_label": row.get("tradability_label"), "structural_invalidation_reference": row.get("structural_invalidation_reference"), "take_profit_plan": row.get("take_profit_plan", {}), "outcomes": {}})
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

    # Accumulation/early-preparation stays in research reports only.
    print(f"TELEGRAM_RESEARCH_EARLY_WATCH_NOT_SENT={early_watch_count}")
    print(f"TELEGRAM_ALERTS_SENT={sent}")
    print(f"TELEGRAM_ACTIONABLE_CANDIDATES={len(alert_rows)}")
    print(f"TELEGRAM_ENTRY_PLAN_CANDIDATES={len(alert_rows)}")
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
