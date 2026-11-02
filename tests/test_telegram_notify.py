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


def test_early_watch_candidate_can_alert_without_breakout_confirmation():
    report = {"candidates": [], "all_results": [early_watch()]}
    selected = NOTIFIER.build_alert_rows(report, {})
    assert selected["PROPS/USDT"]["_alert_kind"] == "EARLY_WATCH"


def test_early_watch_is_not_silently_suppressed_by_missing_plus_20_target():
    report = {
        "candidates": [],
        "all_results": [
            early_watch("NO_TOP/USDT", target_20_potential_eligible=False,
                        take_profit_plan={"tp1_reference": None, "tp1_status": "TREND_NOT_SUPPORTIVE_FOR_PLUS_20"}),
            early_watch("TOO_CLOSE/USDT", take_profit_plan={"tp1_reference": 10.8, "tp1_upside_pct": 8.0,
                                                             "tp1_status": "STRUCTURE_TARGET_CONFIRMED"}),
            early_watch("GOOD/USDT"),
        ],
    }
    selected = NOTIFIER.build_alert_rows(report, {"early_watch_min_score": 30})
    assert set(selected) == {"NO_TOP/USDT", "TOO_CLOSE/USDT", "GOOD/USDT"}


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
    assert set(selected) == {"TINY/USDT", "ROOM/USDT"}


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
    assert set(selected) == {"SAFE/USDT"}


def test_wrapped_gold_tokens_never_become_telegram_alerts():
    report = {"candidates": [confirmed("GOLD(XAUT)/USDT")],
              "all_results": [early_watch("GOLD(XAUT)/USDT")]}
    selected = NOTIFIER.build_alert_rows(report, {"early_watch_min_score": 30})
    assert selected == {}


def test_confirmed_breakout_alert_does_not_require_a_forced_tp1_or_reward_ratio():
    weak_target = confirmed("WEAK_TP/USDT", take_profit_plan={"tp1_reference": None})
    weak_rr = confirmed("WEAK_RR/USDT", take_profit_plan={"tp1_reference": 11.0},
                        structural_invalidation_reference=9.4)
    good = confirmed("GOOD_RR/USDT", take_profit_plan={"tp1_reference": 11.0})
    selected = NOTIFIER.build_alert_rows({"candidates": [weak_target, weak_rr, good], "all_results": []}, {})
    assert set(selected) == {"WEAK_TP/USDT", "WEAK_RR/USDT", "GOOD_RR/USDT"}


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
