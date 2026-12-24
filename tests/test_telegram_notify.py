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
        "take_profit_plan": {"tp1_reference": 12.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED", "tp1_source": "RESISTANCE_4H"},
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
        "take_profit_plan": {"tp1_reference": 12.1, "tp1_upside_pct": 21.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED", "tp1_source": "RESISTANCE_4H"},
    }
    row.update(overrides)
    return row


def test_confirmed_alert_does_not_require_liquidity_ok_exact_class_or_top10_rank():
    report = {"candidates": [confirmed(top10_rank=None)], "all_results": []}
    selected = NOTIFIER.build_alert_rows(report, {"early_watch_min_score": 30})
    assert selected["BTC/USDT"]["_alert_kind"] == "SPOT_ENTRY_PLAN"


def test_alert_rejection_log_explains_quality_and_execution_vetoes():
    unknown = confirmed("UNKNOWN_QUALITY/USDT", quality_class="unknown")
    wide = confirmed("WIDE_SPREAD/USDT", spread_pct=0.8)
    rejected = []
    selected = NOTIFIER.build_alert_rows(
        {"candidates": [unknown, wide], "regimes": {}},
        rejection_log=rejected,
    )
    assert selected == {}
    assert rejected == [
        {"symbol": "UNKNOWN_QUALITY/USDT", "reason": "quality_class_unknown"},
        {"symbol": "WIDE_SPREAD/USDT", "reason": "spread_missing_or_above_0_5_pct"},
    ]


def test_early_watch_stays_in_research_only_and_never_sends_telegram():
    report = {"candidates": [], "all_results": [early_watch()]}
    assert NOTIFIER.build_alert_rows(report, {}) == {}


def test_strict_early_entry_ready_can_send_before_breakout_trigger():
    row = early_watch(
        "EARLY/USDT", early_entry_ready=True, alert_phase="EARLY_ENTRY_READY",
        breakout_state="not_ready", entry_ready_prebreakout=False,
    )
    selected = NOTIFIER.build_alert_rows({"candidates": [row], "all_results": []}, {})
    assert selected["EARLY/USDT"]["_alert_kind"] == "SPOT_ENTRY_PLAN"


def test_routine_early_watch_still_does_not_send_without_strict_entry_ready():
    row = early_watch("WATCH_ONLY/USDT", breakout_state="not_ready", early_entry_ready=False)
    assert NOTIFIER.build_alert_rows({"candidates": [row], "all_results": []}, {}) == {}


def test_qualified_trigger_or_retest_setup_gets_one_unified_entry_plan():
    row = early_watch(
        "TRIGGER/USDT", entry_ready_prebreakout=True,
        alert_phase="TRIGGER_NEAR", breakout_state="approaching",
    )
    selected = NOTIFIER.build_alert_rows({"candidates": [row], "all_results": []}, {})
    assert selected["TRIGGER/USDT"]["_alert_kind"] == "SPOT_ENTRY_PLAN"


def test_early_entry_card_uses_entry_language_not_watch_language():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert '"SPOT GİRİŞ PLANI"' in source
    assert '"GİRİŞ ARALIĞI"' in source
    assert '"TAKİP ARALIĞI"' not in source


def test_stage_upgrade_does_not_send_a_second_card_during_same_setup():
    assert NOTIFIER.should_send_alert(
        is_new=False, cooldown_active=True,
        current_kind="SPOT_ENTRY_PLAN", previous_kind="SPOT_ENTRY_PLAN",
    ) is False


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
    weak_rr = confirmed("WEAK_RR/USDT", take_profit_plan={"tp1_reference": 11.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED", "tp1_source": "RESISTANCE_4H"},
                        structural_risk_pct=6.0)
    good = confirmed("GOOD_RR/USDT", take_profit_plan={"tp1_reference": 11.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED", "tp1_source": "RESISTANCE_4H"})
    poor_rr = confirmed("POOR_RR/USDT", take_profit_plan={"tp1_reference": 10.3, "tp1_status": "STRUCTURE_TARGET_CONFIRMED", "tp1_source": "RESISTANCE_4H"})
    selected = NOTIFIER.build_alert_rows({"candidates": [weak_target, weak_rr, good, poor_rr], "all_results": []}, {})
    assert set(selected) == {"WEAK_RR/USDT", "GOOD_RR/USDT"}


def test_confirmed_setup_no_longer_requires_arbitrary_twenty_percent_target():
    row = confirmed("REALISTIC_TP/USDT", take_profit_plan={"tp1_reference": 11.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED", "tp1_source": "RESISTANCE_4H"})
    selected = NOTIFIER.build_alert_rows({"candidates": [row], "all_results": []},
        {"confirmed_min_tp1_upside_pct": 8, "confirmed_min_reward_risk": 2})
    assert selected["REALISTIC_TP/USDT"]["_alert_kind"] == "SPOT_ENTRY_PLAN"



def test_tp1_must_offer_at_least_ten_percent_from_observed_structural_resistance():
    nine_pct = confirmed("NINE/USDT", take_profit_plan={
        "tp1_reference": 10.9, "tp1_status": "STRUCTURE_TARGET_CONFIRMED",
        "tp1_source": "RESISTANCE_4H",
    })
    ten_pct = confirmed("TEN/USDT", take_profit_plan={
        "tp1_reference": 11.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED",
        "tp1_source": "RESISTANCE_4H",
    })
    selected = NOTIFIER.build_alert_rows(
        {"candidates": [nine_pct, ten_pct], "regimes": {}}, {}
    )
    assert set(selected) == {"TEN/USDT"}
    assert selected["TEN/USDT"]["_tp1_upside_pct"] == 10.0


def test_fixed_or_atr_target_cannot_be_promoted_to_structural_tp1():
    fixed = confirmed("FIXED/USDT", take_profit_plan={
        "tp1_reference": 12.0, "tp1_status": "STRUCTURE_TARGET_CONFIRMED",
        "tp1_source": "FIXED_PERCENTAGE_RESEARCH_REFERENCE",
    })
    atr = confirmed("ATR/USDT", take_profit_plan={
        "tp1_reference": 12.0, "tp1_status": "ATR_BREAKOUT_EXTENSION",
        "tp1_source": "ATR_BREAKOUT_EXTENSION",
    })
    assert NOTIFIER.build_alert_rows({"candidates": [fixed, atr], "regimes": {}}, {}) == {}


def test_confirmed_breakout_cannot_create_second_card_after_entry_plan():
    assert NOTIFIER.should_send_alert(
        is_new=False, cooldown_active=True,
        current_kind="SPOT_ENTRY_PLAN", previous_kind="SPOT_ENTRY_PLAN",
    ) is False


def test_same_or_lower_alert_stage_respects_cooldown():
    assert NOTIFIER.should_send_alert(
        is_new=True, cooldown_active=True,
        current_kind="SPOT_ENTRY_PLAN", previous_kind="SPOT_ENTRY_PLAN",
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


def test_early_watch_is_report_only_and_never_becomes_a_telegram_alert():
    report = {"candidates": [], "all_results": [early_watch("BASE/USDT")],
              "early_watchlist": [early_watch("BASE/USDT")]}
    assert NOTIFIER.build_alert_rows(report, {}) == {}


def test_qualified_momentum_ignition_can_send_only_with_controlled_continuation_metrics():
    row = confirmed(
        "MOMO/USDT", momentum_ignition=True, breakout_state="confirmed_extended",
        breakout_stage_confirmed=False, relative_volume_20h=3.5,
        return_1h_pct=8.0, return_4h_pct=12.0,
        relative_strength_vs_btc_pct_points={"4h": 5.0},
    )
    selected = NOTIFIER.build_alert_rows({"candidates": [row], "regimes": {}}, {})
    assert selected["MOMO/USDT"]["_alert_kind"] == "SPOT_ENTRY_PLAN"


def test_momentum_ignition_is_rejected_when_move_is_too_extended():
    row = confirmed(
        "CHASE/USDT", momentum_ignition=True, breakout_state="confirmed_extended",
        breakout_stage_confirmed=False, relative_volume_20h=4.0,
        return_1h_pct=18.0, return_4h_pct=20.0,
        relative_strength_vs_btc_pct_points={"4h": 5.0},
    )
    assert NOTIFIER.build_alert_rows({"candidates": [row], "regimes": {}}, {}) == {}


def test_synchronized_btc_eth_bear_market_requires_coin_specific_bullish_divergence():
    regimes = {
        "BTC/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
        "ETH/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
    }
    weak = confirmed("WEAK/USDT", trend_4h="bearish", trend_1d="bearish")
    divergent = confirmed("DIVERGENT/USDT", trend_4h="bullish", trend_1d="mixed", relative_strength_vs_btc_pct_points={"4h": 2.0})
    selected = NOTIFIER.build_alert_rows({"candidates": [weak, divergent], "regimes": regimes}, {})
    assert set(selected) == {"DIVERGENT/USDT"}


def test_btc_eth_regime_is_not_a_global_veto_when_benchmarks_are_not_both_bearish():
    regimes = {
        "BTC/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
        "ETH/USDT": {"4h": {"state": "mixed"}, "1d": {"state": "bearish"}},
    }
    row = confirmed("ALT/USDT", trend_4h="mixed", trend_1d="bearish")
    selected = NOTIFIER.build_alert_rows({"candidates": [row], "regimes": regimes}, {})
    assert set(selected) == {"ALT/USDT"}


def test_synchronized_bear_market_allows_mixed_coin_with_positive_relative_strength():
    regimes = {
        "BTC/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
        "ETH/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
    }
    mixed_leader = early_watch(
        "EVAA/USDT", early_entry_ready=True, breakout_state="not_ready",
        trend_4h="mixed", trend_1d="mixed",
        relative_strength_vs_btc_pct_points={"4h": 3.4},
    )
    selected = NOTIFIER.build_alert_rows({"candidates": [mixed_leader], "regimes": regimes}, {})
    assert set(selected) == {"EVAA/USDT"}


def test_synchronized_bear_market_still_rejects_mixed_coin_without_relative_strength():
    regimes = {
        "BTC/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
        "ETH/USDT": {"4h": {"state": "bearish"}, "1d": {"state": "bearish"}},
    }
    mixed = confirmed("NO_RS/USDT", trend_4h="mixed", trend_1d="mixed")
    assert NOTIFIER.build_alert_rows({"candidates": [mixed], "regimes": regimes}, {}) == {}
