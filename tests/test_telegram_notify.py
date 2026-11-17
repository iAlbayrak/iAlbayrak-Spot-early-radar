import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "telegram_notify", ROOT / "scripts" / "telegram_notify.py"
)
NOTIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NOTIFIER)


def confirmed(symbol="BTC/USDT", **overrides):
    row = {
        "symbol": symbol,
        "target_20_potential_eligible": True,
        "breakout_state": "confirmed",
        "breakout_stage_confirmed": True,
        "setup_tier": "B",
        "quality_class": "watchlist",
        "spread_pct": 0.08,
        "structural_risk_pct": 4.0,
        "price_last_closed_1h": 10.0,
        "entry_reference_low": 9.8,
        "entry_reference_high": 10.2,
        "structural_invalidation_reference": 9.7,
        "take_profit_plan": {"tp1_reference": 12.0},
        "research_rank_percentile": 82.5,
        "top10_rank": 3,
    }
    row.update(overrides)
    return row


def early_watch(symbol="PROPS/USDT", **overrides):
    row = {
        "symbol": symbol,
        "early_watch_candidate": True,
        "early_watch_score": 33,
        "alert_phase": "ACCUMULATION_COMPRESSION_WATCH",
        "quality_class": "watchlist",
        "spread_pct": 0.1,
        "structural_risk_pct": 3.0,
        "price_last_closed_1h": 10.0,
        "entry_reference_low": 9.8,
        "entry_reference_high": 10.2,
        "structural_invalidation_reference": 9.0,
        "research_rank_percentile": 71.0,
        "target_20_potential_eligible": True,
        "take_profit_plan": {"tp1_reference": 12.1, "tp1_upside_pct": 21.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED"},
    }
    row.update(overrides)
    return row


def test_confirmed_alert_does_not_require_liquidity_ok_exact_class_or_top10_rank():
    report = {"candidates": [confirmed(top10_rank=None)], "all_results": []}
    selected = NOTIFIER.build_alert_rows(report, {"early_watch_min_score": 30})
    assert selected["BTC/USDT"]["_alert_kind"] == "CONFIRMED_ENTRY_SETUP"


def test_early_watch_stays_in_research_only_and_never_sends_telegram():
    report = {"candidates": [], "all_results": [early_watch()]}
    assert NOTIFIER.build_alert_rows(report, {}) == {}


def test_early_watch_near_trigger_is_suppressed_even_with_tp():
    report = {
        "candidates": [],
        "all_results": [
            early_watch("NEAR/USDT", alert_phase="TRIGGER_NEAR", breakout_state="approaching"),
            early_watch("BASE/USDT", alert_phase="ACCUMULATION_COMPRESSION_WATCH"),
        ],
    }
    assert NOTIFIER.build_alert_rows(report, {}) == {}


def test_equity_linked_and_commodity_tokens_are_not_sent_as_altcoin_alerts():
    report = {
        "candidates": [confirmed("GOOGLON/USDT")],
        "all_results": [early_watch("ABNBON/USDT"), early_watch("GOLD(PAXG)/USDT")],
    }
    assert NOTIFIER.build_alert_rows(report, {"early_watch_min_score": 30}) == {}


def test_unconfirmed_alerts_with_only_tiny_resistance_room_are_suppressed():
    early_tiny = early_watch("TINY/USDT", resistance_room_pct=2.0, breakout_state="approaching")
    early_ok = early_watch("ROOM/USDT", resistance_room_pct=9.0, breakout_state="approaching")
    selected = NOTIFIER.build_alert_rows(
        {"candidates": [], "all_results": [early_tiny, early_ok]},
        {"early_watch_min_score": 30, "early_alert_min_resistance_room_pct": 5.0},
    )
    assert selected == {}


def test_early_watch_still_respects_spread_stop_and_entry_location_gates():
    report = {
        "candidates": [],
        "all_results": [
            early_watch("WIDE/USDT", spread_pct=0.8),
            early_watch("RISK/USDT", structural_risk_pct=13.0),
            early_watch("CHASE/USDT", price_last_closed_1h=11.0),
            early_watch("SAFE/USDT"),
        ],
    }
    selected = NOTIFIER.build_alert_rows(report, {})
    assert selected == {}


def test_wrapped_gold_tokens_never_become_telegram_alerts():
    report = {"candidates": [confirmed("GOLD(XAUT)/USDT")],
              "all_results": [early_watch("GOLD(XAUT)/USDT")]}
    selected = NOTIFIER.build_alert_rows(report, {"early_watch_min_score": 30})
    assert selected == {}


def test_confirmed_breakout_requires_supported_tp1_and_minimum_1_5r():
    weak_target = confirmed("WEAK_TP/USDT", take_profit_plan={"tp1_reference": None})
    weak_rr = confirmed("WEAK_RR/USDT", take_profit_plan={"tp1_reference": 11.0},
                        structural_risk_pct=6.0)
    good = confirmed("GOOD_RR/USDT", take_profit_plan={"tp1_reference": 11.0})
    poor_rr = confirmed("POOR_RR/USDT", take_profit_plan={"tp1_reference": 10.3})
    selected = NOTIFIER.build_alert_rows({"candidates": [weak_target, weak_rr, good, poor_rr], "all_results": []}, {})
    assert set(selected) == {"WEAK_RR/USDT", "GOOD_RR/USDT"}


def test_confirmed_setup_no_longer_requires_arbitrary_twenty_percent_target():
    row = confirmed("REALISTIC_TP/USDT", take_profit_plan={"tp1_reference": 11.0})
    selected = NOTIFIER.build_alert_rows({"candidates": [row], "all_results": []},
        {"confirmed_min_tp1_upside_pct": 8, "confirmed_min_reward_risk": 2})
    assert selected["REALISTIC_TP/USDT"]["_alert_kind"] == "CONFIRMED_ENTRY_SETUP"



def test_confirmed_breakout_stage_can_bypass_early_watch_cooldown():
    assert NOTIFIER.should_send_alert(
        is_new=True, cooldown_active=True,
        current_kind="CONFIRMED_ENTRY_SETUP", previous_kind="EARLY_WATCH",
    ) is True


def test_same_or_lower_alert_stage_respects_cooldown():
    assert NOTIFIER.should_send_alert(
        is_new=True, cooldown_active=True,
        current_kind="EARLY_WATCH", previous_kind="EARLY_WATCH",
    ) is False
    assert NOTIFIER.should_send_alert(
        is_new=True, cooldown_active=True,
        current_kind="EARLY_WATCH", previous_kind="CONFIRMED_ENTRY_SETUP",
    ) is False
    assert NOTIFIER.should_send_alert(
        is_new=False, cooldown_active=False,
        current_kind="CONFIRMED_ENTRY_SETUP", previous_kind="EARLY_WATCH",
    ) is False



def test_missing_telegram_secrets_are_a_visible_failure(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert NOTIFIER.main() == 2


def test_early_watch_notification_uses_the_standard_turkish_image_card(monkeypatch):
    calls = []
    monkeypatch.setattr(
        NOTIFIER, "send_card",
        lambda token, chat_id, row, reason, regimes, caption=None:
            calls.append((token, chat_id, row, reason, regimes, caption)),
    )
    row = early_watch("CARD/USDT", early_watch_reasons=(
        "successive_higher_highs;positive_obv_style_flow_with_contained_price"
    ))
    regimes = {"BTC/USDT": {"1h": {"state": "bullish"}}}

    NOTIFIER.send_early_watch_card("token", "chat", row, regimes)

    assert len(calls) == 1
    token, chat_id, card_row, reason, passed_regimes, caption = calls[0]
    assert (token, chat_id) == ("token", "chat")
    assert card_row["_alert_kind"] == "EARLY_WATCH"
    assert reason == "ERKEN İZLEME · KIRILIM ÖNCESİ YAPI"
    assert caption == "🟡 CARD/USDT · ERKEN İZLEME · BİRİKİM / SIKIŞMA TAKİBİ"
    assert passed_regimes == regimes


def test_legacy_plain_text_early_watch_is_reissued_once_as_a_card():
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    legacy = {"last_sent_utc": (now - timedelta(minutes=10)).isoformat()}
    migrated = {
        "last_sent_utc": (now - timedelta(minutes=10)).isoformat(),
        "delivery_format": "turkish_image_card_v1",
    }

    assert NOTIFIER.early_watch_cooldown_active(legacy, now) is False
    assert NOTIFIER.early_watch_cooldown_active(migrated, now) is True
