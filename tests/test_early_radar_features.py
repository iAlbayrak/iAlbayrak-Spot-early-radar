import importlib.util
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("early_radar_scan", ROOT / "scripts" / "early_radar_scan.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def sample_frame(n=260, slope=0.25):
    close = 100 + np.arange(n) * slope + np.sin(np.arange(n) / 5) * 0.5
    return pd.DataFrame({
        "ts": np.arange(n) * 3_600_000,
        "open": close - 0.1,
        "high": close + 0.6,
        "low": close - 0.6,
        "close": close,
        "volume": 1000 + (np.arange(n) % 7) * 25,
    })


def test_features_create_expected_columns():
    d = MODULE.features(sample_frame())
    for name in ["atr", "ema20", "ema50", "ema200", "rsi", "vr", "volavg", "priorhigh", "range_pct"]:
        assert name in d.columns
    assert np.isfinite(d.iloc[-1]["ema50"])


def test_regime_has_valid_state():
    result = MODULE.regime(sample_frame())
    assert result["state"] in {"bullish", "bearish", "mixed"}
    assert "last_closed_utc" in result


def test_rsi_handles_zero_loss_and_flat_series():
    rising = sample_frame(80, slope=0.5)
    rising["close"] = 100 + np.arange(80) * 0.5
    rising["open"] = rising["close"] - 0.1
    rising["high"] = rising["close"] + 0.2
    rising["low"] = rising["close"] - 0.2
    assert MODULE.features(rising).iloc[-1]["rsi"] == 100

    flat = sample_frame(80, slope=0.0)
    flat[["open", "high", "low", "close"]] = 100.0
    assert MODULE.features(flat).iloc[-1]["rsi"] == 50


def test_score_rewards_early_relative_strength_and_compression_points():
    baseline = MODULE.calculate_score(20, 7, 5, 0)
    early = MODULE.calculate_score(20, 7, 11, 0)
    assert early > baseline


def test_short_history_is_explicitly_unknown():
    result = MODULE.regime(sample_frame(30))
    assert result["state"] == "unknown"


def test_bearish_regime_reduces_setup_score():
    neutral = MODULE.calculate_score(25, 7, 6, 0)
    bearish = MODULE.calculate_score(25, 7, 6, -8)
    bullish = MODULE.calculate_score(25, 7, 6, 10)
    assert bearish < neutral < bullish


def test_volume_ratio_uses_previous_candles_not_current_volume():
    d = sample_frame(40)
    d.loc[39, "volume"] = 100_000
    result = MODULE.features(d)
    assert result.iloc[-1]["volavg"] == np.mean(d.volume.iloc[19:39])
    assert result.iloc[-1]["vr"] > 50


def test_short_daily_history_is_not_a_hard_scan_requirement():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert 'len(fs["1h"])<minimums["1h"] or len(fs["4h"])<minimums["4h"]:' in source
    assert 'or len(fs["1d"])<minimums["1d"]' not in source


def test_unknown_fundamentals_prevent_tier_a():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"fundamentals_unknown" not in flags' in source
    assert '"fundamentals_status":"unknown_not_integrated"' in source


def test_setup_potential_is_separate_from_market_regime_and_high_risk_quality_is_blocked():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"potential_score_excluding_market_regime":potential_score' in source
    assert 'severe_quality=qclass in set(RULES.get("severe_quality_veto_classes",["high_execution_risk","needs_data_review"]))' in source
    assert '"risk_score_heuristic_0_100":risk_score' in source


def test_tp_targets_are_structural_and_keep_twenty_percent_as_a_floor():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=2.0, risk=4.0,
        resistance_1h=106.0, resistance_4h=112.0, resistance_1d=125.0,
        trend_4h="bullish", flags=[], breakout_state="confirmed"
    )
    # TP1 is placed just before the actual daily resistance, not forced to 120.
    assert plan["tp1_reference"] == 124.5
    assert plan["tp1_upside_pct"] == 24.5
    assert plan["target_20_potential_eligible"] is True
    assert plan["overhead_resistance_levels"]
    assert len(plan["intermediate_resistance_levels"]) == 2
    assert "not a fixed +20% price" in plan["management_guidance"]["tp1"]


def test_no_structural_target_means_no_forced_tp1():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=2.0, risk=4.0,
        resistance_1h=106.0, resistance_4h=112.0, resistance_1d=115.0,
        trend_4h="bullish", flags=[], breakout_state="confirmed"
    )
    assert plan["tp1_reference"] is None
    assert plan["tp1_upside_pct"] is None
    assert plan["target_20_potential_eligible"] is False
    assert plan["tp1_status"] == "NO_STRUCTURAL_TARGET_AT_OR_ABOVE_MINIMUM"


def test_tp2_tp3_use_later_structural_levels_not_fixed_thirty_fifty_percent():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=1.0, risk=4.0,
        resistance_1h=130.0, resistance_4h=150.0, resistance_1d=180.0,
        trend_4h="bullish", flags=[], breakout_state="confirmed"
    )
    assert plan["tp1_reference"] == 129.75
    assert plan["tp1_upside_pct"] == 29.75
    assert plan["tp2_reference"] == 149.75
    assert plan["tp2_upside_pct"] == 49.75
    assert plan["tp3_reference"] == 179.75
    assert plan["tp3_upside_pct"] == 79.75
    assert plan["tp100_reference"] is None
    assert "not calibrated probabilities" in plan["confidence_note"]


def test_extended_entry_does_not_receive_a_fresh_tp1_target():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=1.0, risk=5.0,
        resistance_1h=125.0, resistance_4h=140.0, resistance_1d=160.0,
        trend_4h="bullish", flags=["extended_move"], breakout_state="confirmed"
    )
    assert plan["tp1_reference"] is None
    assert plan["target_20_potential_eligible"] is False
    assert plan["tp1_status"] == "ENTRY_EXTENDED_REASSESS_BEFORE_ALERT"


def test_confirmed_breakout_can_use_a_measured_move_when_resistance_is_overheadless():
    plan = MODULE.build_tp_plan(
        price=111.0, atr=1.0, risk=5.0,
        resistance_1h=110.0, resistance_4h=None, resistance_1d=None,
        trend_4h="bullish", flags=[], breakout_state="confirmed", support_1h=80.0
    )
    assert plan["tp1_reference"] == 139.75
    assert plan["tp1_source"] == "MEASURED_MOVE_1H_BREAKOUT"
    assert plan["target_20_potential_eligible"] is True


def test_breakout_classifier_distinguishes_approaching_confirmed_and_retest():
    approaching = MODULE.assess_breakout(99.0, 100.0, 99.5, 1.3, 0.4, 1.2, 1.0, 1.0)
    assert approaching["state"] == "approaching"
    assert approaching["score"] > 0
    confirmed = MODULE.assess_breakout(101.0, 100.0, 100.0, 2.0, 1.0, 2.0, 1.0, 1.0)
    assert confirmed["state"] == "confirmed"
    extended = MODULE.assess_breakout(104.0, 100.0, 100.0, 2.0, 1.0, 2.0, 1.0, 1.0)
    assert extended["state"] == "confirmed_extended"
    assert extended["score"] == 0
    retest = MODULE.assess_breakout(100.5, 100.0, 100.2, 1.0, -0.2, 1.0, 1.0, 1.0)
    assert retest["state"] == "retest_watch"



def test_comment_is_omitted_when_it_adds_no_useful_context():
    comment = MODULE.build_support_resistance_comment(
        price=100.0, support=96.0, resistance=106.0,
        trend_1h="bullish", trend_4h="bullish", room_pct=6.0,
        flags=[]
    )
    assert comment is None


def test_comment_is_short_and_only_mentions_material_cautions():
    comment = MODULE.build_support_resistance_comment(
        price=100.0, support=96.0, resistance=101.0,
        trend_1h="bullish", trend_4h="mixed", room_pct=1.0,
        flags=["btc_4h_bearish", "extended_move"]
    )
    assert "Fiyat kısa vadede uzamış" in comment
    assert "Direnç yakın" in comment
    assert len(comment.split(". ")) <= 2



def test_scanner_candidate_output_is_separated_from_full_results():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"candidates":[r for r in results if r["status"]=="watch_candidate"]' in source
    assert '"all_results":results' in source
    assert 'early_radar_all_results.csv' in source


def test_range_compression_uses_non_overlapping_comparison_window():
    d = sample_frame(100)
    result = MODULE.features(d)
    assert result.loc[40, "range_pct_prev"] == result.loc[20, "range_pct"]
    assert result.loc[40, "range_pct_prev"] != result.loc[30, "range_pct"]

def test_shared_early_setup_prefers_multiweek_relative_strength():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from early_radar_shared import early_setup_points
    persistent, reasons = early_setup_points(8.0, False, False, 4.0, 3.0, -1.0)
    short_burst, _ = early_setup_points(8.0, False, False, None, None, None)
    assert persistent == 5
    assert short_burst == 1
    assert "multiweek_relative_strength" in reasons


def test_obv_accumulation_watch_detects_positive_flow_without_large_price_move():
    from sys import path
    path.insert(0, str(ROOT / "scripts"))
    from early_radar_shared import obv_flow_metrics
    d = sample_frame(30, slope=0.0)
    d["close"] = 100.0 + np.arange(30) * 0.05
    d["volume"] = 1000.0
    result = obv_flow_metrics(d, 20)
    assert result["obv_flow_ratio"] == 1.0
    assert -2.0 <= result["obv_price_return_pct"] <= 4.0
    assert result["obv_accumulation_watch"] is True


def test_obv_helper_does_not_claim_cvd_or_accumulation_from_short_history():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from early_radar_shared import obv_flow_metrics
    result = obv_flow_metrics(sample_frame(10), 20)
    assert result["obv_flow_ratio"] is None
    assert result["obv_accumulation_watch"] is False


def test_early_watch_layer_requires_high_combined_evidence_for_alert_candidate():
    result = MODULE.early_watch_assessment(
        compression=True, obv_watch=True, relative_4h=1.4,
        relative_30d=4.0, relative_60d=2.0, relative_90d=-3.0,
        volume_ratio=1.3, return_1h=0.8, return_4h=2.0,
        rsi=54.0, close=100.0, ema20=99.0
    )
    assert result["early_watch_candidate"] is True
    assert result["early_watch_score"] >= 36
    assert "range_compression" in result["early_watch_reasons"]
    assert "volume_expansion_before_price_spike" in result["early_watch_reasons"]

def test_early_watch_does_not_flag_no_evidence_as_pre_move_setup():
    result = MODULE.early_watch_assessment(
        compression=False, obv_watch=False, relative_4h=-2.0,
        relative_30d=-5.0, relative_60d=-3.0, relative_90d=-8.0,
        volume_ratio=0.5, return_1h=-0.5, return_4h=-9.0,
        rsi=35.0, close=90.0, ema20=100.0
    )
    assert result["early_watch_candidate"] is False
    assert result["early_watch_score"] == 0


def test_early_watch_respects_tradability_inputs():
    assert MODULE.early_watch_is_eligible(score=30, min_score=30, blocked=False, spread_pct=0.2, structural_risk_pct=8.0, quality_class="liquidity_ok_for_research") is True
    assert MODULE.early_watch_is_eligible(score=29, min_score=30, blocked=False, spread_pct=0.2, structural_risk_pct=8.0, quality_class="liquidity_ok_for_research") is False
    assert MODULE.early_watch_is_eligible(score=40, min_score=30, blocked=False, spread_pct=1.2, structural_risk_pct=8.0, quality_class="liquidity_ok_for_research") is False
    assert MODULE.early_watch_is_eligible(score=40, min_score=30, blocked=False, spread_pct=0.2, structural_risk_pct=14.0, quality_class="needs_data_review") is False

def test_telegram_card_explains_raw_score_is_not_probability_and_shows_target_statuses():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert "SİNYAL AŞAMASI / TEYİT" in source
    assert "ERKEN İZLEME" in source
    assert "Puan eşiği kullanılmaz" in source
    assert "SCENARIO_PLUS_20_ROOM_SUPPORTED" in source
    assert "SCENARIO_PLUS_20_ROOM_TO_REVIEW_AGAINST_RESISTANCE" in source
    assert "KIRILIM YAKIN" in source
    assert "float(value)/float(price)-1" in source


def test_telegram_sends_stage_based_alerts_and_limits_batch():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert 'row.get("breakout_state") != "confirmed" or not row.get("breakout_stage_confirmed")' in source
    assert "if not momentum_candidate and not early_candidate:" in source
    assert 'row.get("_alert_kind") == "EARLY_WATCH"' in source
    assert 'row.get("_alert_kind") == "MOMENTUM_IGNITION"' in source
    assert "TP1 remains optional" in source
    assert "ranked_alerts = sorted(alerts, key=alert_priority, reverse=True)[:3]" in source
    assert 'current[symbol]["active"] = False' in source
    assert "for row, reason in ranked_alerts:" in source
    assert "retry_after" in source
    assert "Persist each successful delivery immediately" in source



def test_telegram_card_uses_stage_labels_instead_of_score_tiers():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert "SİNYAL TÜRÜ:" in source
    assert "ARAŞTIRMA SIRASI" not in source
    assert "İŞLEM UYGUNLUĞU" not in source


def test_confirmed_breakout_uses_structure_not_score_or_twenty_percent_target():
    rules = __import__("json").loads((ROOT / "config" / "early_radar_rules.json").read_text(encoding="utf-8"))
    assert rules["max_symbols"] == 250
    assert rules["scan_core_symbols"] == 150
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert "confirmed_structure = bool(" in source
    assert "eligible = bool(not blocked and confirmed_structure" in source
    assert 'tp_plan.get("target_20_potential_eligible", False)' not in source
    assert 'blocking_flags.discard("limited_resistance_room")' in source


def test_structural_tp_prices_are_saved_and_forward_hit_rates_are_measured():
    notifier = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    tracker = (ROOT / "scripts" / "alert_outcome_tracker.py").read_text(encoding="utf-8")
    assert '"take_profit_plan": row.get("take_profit_plan", {})' in notifier
    assert '"structural_tp_hits": target_hits' in tracker
    assert '"hit_by_high_within_horizon": bool(max_high >= float(target_price))' in tracker


def test_technical_pattern_engine_reports_fibonacci_sar_candles_and_head_shoulders():
    result = MODULE.technical_pattern_assessment(sample_frame(180))
    assert "fibonacci_levels" in result
    assert result["sar_state"] in {"bullish", "bearish", "unknown"}
    assert isinstance(result["candlestick_patterns"], list)
    assert result["head_shoulders_state"] in {"not_detected", "forming", "breakdown_confirmed", "unknown"}
    assert result["inverse_head_shoulders_state"] in {"not_detected", "forming", "breakout_confirmed", "unknown"}
    assert 0 <= result["points"] <= 5


def test_libra_bullish_breakout_uses_close_and_fibonacci_extensions():
    n = 60
    close = np.full(n, 98.5, dtype=float)
    opn = close.copy()
    high = np.full(n, 99.5, dtype=float)
    low = np.full(n, 98.0, dtype=float)
    # Three troughs: left shoulder, lower head, right shoulder.
    low[10], low[20], low[30] = 95.0, 90.0, 95.2
    high[15], high[25] = 100.0, 101.0
    close[-2], opn[-2], high[-2], low[-2] = 99.0, 98.5, 99.5, 98.0
    close[-1], opn[-1], high[-1], low[-1] = 102.0, 99.0, 103.0, 98.5
    frame = pd.DataFrame({
        "ts": np.arange(n) * 3_600_000, "open": opn, "high": high,
        "low": low, "close": close, "volume": np.full(n, 1000.0)
    })
    result = MODULE.libra_pattern_assessment(frame, atr=1.0)
    assert result["libra_state"] == "confirmed"
    assert result["libra_direction"] == "bullish"
    assert result["libra_tp1_break_candle_close"] == 102.0
    assert result["libra_tp2_extension_1272"] > result["libra_neckline"]
    assert result["libra_tp3_extension_1618"] > result["libra_tp2_extension_1272"]
    assert result["libra_stop"] < result["libra_head"]
    assert result["libra_entry_786"] > result["libra_head"]


def test_libra_report_fields_are_exposed_in_scanner_and_card():
    scanner = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    notifier = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert "libra_pattern_assessment(h, atr)" in scanner
    assert '"libra_tp2_extension_1272"' in scanner
    assert "LIBRA" in notifier
    assert "libra_tp3_extension_1618" in notifier


def test_phase_machine_checks_already_moving_before_accumulation():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert source.index('if extended_move:') < source.index('elif early_watch["early_watch_candidate"] and not extended_move:')


def test_scanner_removes_legacy_score_and_exposes_unknown_data_flags():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert "score_70_100" not in source
    assert "research_rank_percentile" in source
    assert "listing_age_status" in source
    assert "unlock_status" in source
    assert "multi_exchange_confirmation_status" in source


def test_outcome_tracker_records_forward_returns_and_excursions():
    source = (ROOT / "scripts" / "alert_outcome_tracker.py").read_text(encoding="utf-8")
    for horizon in ("1d", "3d", "7d", "14d", "30d"):
        assert horizon in source
    assert "mfe_pct" in source and "mae_pct" in source


def test_score_model_audit_separates_direct_score_inputs_from_reported_pattern_evidence():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"score_model_audit"' in source
    assert '"direct_score_inputs"' in source
    assert '"technical_pattern_points_reported_only"' in source
    assert '"analysis_evidence_groups"' in source
    assert '"structure_and_patterns"' in source
    assert '"price_volume_and_early_flow"' in source
    assert '"market_context"' in source
    assert '"risk_and_data_quality"' in source
    # Reported pattern evidence remains visible but is not silently added to the main score.
    assert 'entry+early_setup_points,regime_score' in source
    assert 'early_setup_points = 0' in source



def test_tokenized_equities_are_excluded_from_crypto_scan_universe():
    assert MODULE.is_equity_linked_symbol("GOOGLON/USDT")
    assert MODULE.is_equity_linked_symbol("MSFTON/USDT")
    assert MODULE.is_equity_linked_symbol("XOMON/USDT")
    assert MODULE.is_equity_linked_symbol("WMTON/USDT")
    assert MODULE.is_equity_linked_symbol("COSTON/USDT")
    assert MODULE.is_equity_linked_symbol("WMTON/USDT")
    assert MODULE.is_equity_linked_symbol("PBRON/USDT")
    assert MODULE.is_equity_linked_symbol("SHARE/USDT")
    assert not MODULE.is_equity_linked_symbol("NEON/USDT")
    assert not MODULE.is_equity_linked_symbol("BTC/USDT")


def test_insufficient_history_is_diagnostic_not_counted_as_runtime_error():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert 'skipped_insufficient_history.append({"symbol":s' in source
    assert '"skipped_insufficient_history_count":len(skipped_insufficient_history)' in source
    assert 'print(f"ERROR_COUNT={len(errors)}")' in source



def test_main_score_uses_actual_maximum_direct_input_points():
    assert MODULE.calculate_score(14, 12, 5, 10) == 100
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"normalization_denominator":41' in source


def test_higher_timeframe_context_uses_closed_daily_history():
    n = 420
    close = 100 + np.arange(n) * 0.15 + np.sin(np.arange(n) / 9) * 1.2
    daily = pd.DataFrame({
        "ts": np.arange(n, dtype=np.int64) * 86_400_000,
        "open": close - 0.2,
        "high": close + 1.0,
        "low": close - 1.0,
        "close": close,
        "volume": np.full(n, 1000.0),
    })
    context = MODULE.higher_timeframe_context(daily)
    assert context["weekly_bars"] >= 55
    assert context["monthly_bars"] >= 12
    assert context["weekly_state"] == "bullish"
    assert context["monthly_state"] == "bullish"
    assert context["distance_to_365d_high_pct"] >= 0
    assert context["distance_to_365d_low_pct"] >= 0


def test_higher_timeframe_context_marks_short_history_unknown():
    context = MODULE.higher_timeframe_context(sample_frame(20))
    assert context["weekly_state"] == "unknown"
    assert context["monthly_state"] == "unknown"


def test_higher_timeframe_context_includes_quarterly_and_yearly():
    n = 400
    close = 100 + np.arange(n) * 0.2 + np.sin(np.arange(n) / 9) * 1.0
    daily = pd.DataFrame({"ts": np.arange(n, dtype=np.int64) * 86_400_000, "open": close - 0.2, "high": close + 1.0, "low": close - 1.0, "close": close, "volume": np.full(n, 1000.0)})
    context = MODULE.higher_timeframe_context(daily)
    assert context["quarterly_bars"] >= 4
    assert context["quarterly_state"] in {"bullish", "bearish", "mixed"}
    assert context["yearly_state"] in {"bullish", "bearish", "mixed"}
    assert context["year_return_365d_pct"] is not None



def test_momentum_ignition_detects_volume_breakout_before_large_hourly_move():
    result = MODULE.momentum_ignition_assessment(
        return_15m=1.2, volume_ratio_15m=2.4, close_15m=101.5,
        prior_high_15m=100.8, relative_15m=1.1, return_1h=1.0,
        volume_ratio_1h=1.4, compression=True
    )
    assert result["momentum_ignition_candidate"] is True
    assert result["momentum_ignition_score"] >= 5
    assert "15m_close_above_prior_20_bar_high" in result["momentum_ignition_reasons"]


def test_momentum_ignition_rejects_small_progress_and_tiny_resistance_room():
    weak = MODULE.momentum_ignition_assessment(
        return_15m=0.2, volume_ratio_15m=1.6, close_15m=100.2,
        prior_high_15m=100.1, relative_15m=1.0, return_1h=0.5,
        volume_ratio_1h=1.3, compression=True
    )
    blocked_room = MODULE.momentum_ignition_assessment(
        return_15m=1.0, volume_ratio_15m=2.5, close_15m=101.5,
        prior_high_15m=100.8, relative_15m=1.1, return_1h=1.0,
        volume_ratio_1h=1.4, compression=True,
        resistance_room_pct=2.5, breakout_state="approaching"
    )
    adequate_room = MODULE.momentum_ignition_assessment(
        return_15m=1.0, volume_ratio_15m=2.5, close_15m=101.5,
        prior_high_15m=100.8, relative_15m=1.1, return_1h=1.0,
        volume_ratio_1h=1.4, compression=True,
        resistance_room_pct=12.0, breakout_state="not_ready"
    )
    assert weak["momentum_ignition_candidate"] is False
    assert blocked_room["momentum_ignition_candidate"] is False
    assert adequate_room["momentum_ignition_candidate"] is True


def test_momentum_ignition_rejects_missing_volume_or_extended_candle():
    no_volume = MODULE.momentum_ignition_assessment(
        return_15m=1.2, volume_ratio_15m=0.8, close_15m=101.5,
        prior_high_15m=100.8, relative_15m=1.1, return_1h=1.0,
        volume_ratio_1h=1.4, compression=True
    )
    extended = MODULE.momentum_ignition_assessment(
        return_15m=7.0, volume_ratio_15m=4.0, close_15m=108.0,
        prior_high_15m=100.8, relative_15m=5.0, return_1h=9.0,
        volume_ratio_1h=4.0, compression=False
    )
    assert no_volume["momentum_ignition_candidate"] is False
    assert extended["momentum_ignition_candidate"] is False



def test_live_scan_includes_closed_15m_momentum_timeframe():
    rules = __import__("json").loads((ROOT / "config" / "early_radar_rules.json").read_text(encoding="utf-8"))
    settings = __import__("json").loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    assert 'TFS=["15m","1h","4h","1d"]' in source
    assert rules["minimum_closed_candles"]["15m"] >= 40
    assert "15m" in settings["timeframes"]
    assert 'cron: "7 */3 * * *"' in workflow  # three-hour cadence to protect Actions quota
    assert 'SPOT_QUALITY_SKIP_HISTORY: "1"' in workflow



def test_high_volume_alone_is_not_treated_as_an_extended_price_move():
    assert MODULE.is_price_extended(1.2, 3.0, "confirmed") is False
    assert MODULE.is_price_extended(8.1, 3.0, "confirmed") is True
    assert MODULE.is_price_extended(1.0, 16.0, "confirmed") is True
    assert MODULE.is_price_extended(1.0, 2.0, "confirmed_extended") is True


def test_wrapped_gold_tokens_are_excluded_from_altcoin_universe():
    assert MODULE.is_commodity_linked_symbol("GOLD(XAUT)/USDT")
    assert MODULE.is_commodity_linked_symbol("GOLD(PAXG)/USDT")
    assert MODULE.is_commodity_linked_symbol("XAUT/USDT")
    assert not MODULE.is_commodity_linked_symbol("ALT/USDT")


def test_rising_highs_assessment_detects_orderly_higher_highs_and_rejects_flat_series():
    assert MODULE.rising_highs_assessment([10, 10.1, 10.2, 10.3, 10.5, 10.6, 10.8, 11.0])["rising_highs"] is True
    assert MODULE.rising_highs_assessment([10, 10, 10, 10, 10, 10, 10, 10])["rising_highs"] is False
    assert MODULE.rising_highs_assessment([10, 10.1])["rising_highs"] is False


def test_rising_lows_assessment_detects_orderly_higher_lows_and_rejects_flat_series():
    assert MODULE.rising_lows_assessment([10, 10.1, 10.2, 10.3, 10.5, 10.6, 10.8, 11.0])["rising_lows"] is True
    assert MODULE.rising_lows_assessment([10, 10, 10, 10, 10, 10, 10, 10])["rising_lows"] is False
    assert MODULE.rising_lows_assessment([10, 10.1])["rising_lows"] is False
