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


def test_tp1_uses_nearest_structural_resistance_not_a_twenty_percent_floor():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=2.0, risk=4.0,
        resistance_1h=106.0, resistance_4h=112.0, resistance_1d=125.0,
        trend_4h="bullish", flags=[], breakout_state="confirmed"
    )
    assert plan["tp1_reference"] == 105.5
    assert plan["tp1_upside_pct"] == 5.5
    assert plan["tp2_reference"] == 111.5
    assert plan["tp3_reference"] == 124.5
    assert plan["target_20_potential_eligible"] is True
    assert plan["overhead_resistance_levels"]
    assert "nearest supported structural resistance" in plan["management_guidance"]["tp1"]


def test_confirmed_breakout_uses_explicit_atr_fallback_when_no_overhead_resistance_exists():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=2.0, risk=4.0,
        resistance_1h=None, resistance_4h=None, resistance_1d=None,
        trend_4h="bullish", flags=[], breakout_state="confirmed"
    )
    assert plan["tp1_reference"] == 106.0
    assert plan["tp1_upside_pct"] == 6.0
    assert plan["target_20_potential_eligible"] is False
    assert plan["tp1_status"] == "ATR_BREAKOUT_EXTENSION"


def test_tp1_below_twenty_percent_is_not_hidden_when_that_is_the_nearest_resistance():
    plan = MODULE.build_tp_plan(
        price=100.0, atr=2.0, risk=4.0,
        resistance_1h=106.0, resistance_4h=112.0, resistance_1d=115.0,
        trend_4h="bullish", flags=[], breakout_state="confirmed"
    )
    assert plan["tp1_reference"] == 105.5
    assert plan["tp1_upside_pct"] == 5.5
    assert plan["target_20_potential_eligible"] is False
    assert plan["tp1_status"] == "STRUCTURE_TARGET_CONFIRMED"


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


def test_early_watch_layer_reports_evidence_without_a_score_gate():
    result = MODULE.early_watch_assessment(
        compression=True, obv_watch=True, relative_4h=1.4,
        relative_30d=4.0, relative_60d=2.0, relative_90d=-3.0,
        volume_ratio=1.3, return_1h=0.8, return_4h=2.0,
        rsi=54.0, close=100.0, ema20=99.0
    )
    assert result["early_watch_score"] > 0
    assert "early_watch_candidate" not in result
    assert "range_compression" in result["early_watch_reasons"]
    assert "volume_expansion_before_price_spike" in result["early_watch_reasons"]

def test_early_watch_does_not_flag_no_evidence_as_pre_move_setup():
    result = MODULE.early_watch_assessment(
        compression=False, obv_watch=False, relative_4h=-2.0,
        relative_30d=-5.0, relative_60d=-3.0, relative_90d=-8.0,
        volume_ratio=0.5, return_1h=-0.5, return_4h=-9.0,
        rsi=35.0, close=90.0, ema20=100.0
    )
    assert "early_watch_candidate" not in result
    assert result["early_watch_score"] == 0


def test_telegram_card_uses_confirmation_and_structural_target_labels():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert "SİNYAL AŞAMASI / TEYİT" in source
    assert "TEYİTLİ KIRILIM" in source
    assert "SİNYAL:" in source
    assert "yapısal teyit" in source
    assert "SCENARIO_PLUS_20_ROOM_SUPPORTED" in source
    assert "SCENARIO_PLUS_20_ROOM_TO_REVIEW_AGAINST_RESISTANCE" in source
    assert "KIRILIM YAKIN" in source
    assert "float(value)/float(price)-1" in source


def test_telegram_sends_only_confirmed_execution_screened_breakouts():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert 'breakout_state == "confirmed" and row.get("breakout_stage_confirmed")' in source
    assert 'row.get("early_entry_ready")' in source
    assert 'row.get("momentum_ignition")' in source
    assert 'prebreakout = bool(' in source
    assert 'row.get("entry_ready_prebreakout")' in source
    assert "early_candidate" not in source
    assert "momentum_candidate" not in source
    assert 'if reward_risk < 1.5:' in source
    assert '"SPOT_ENTRY_PLAN"' in source
    assert "retry_after" in source
    assert 'current[symbol]["active"] = False' in source


def test_telegram_card_uses_stage_labels_instead_of_score_tiers():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert "SİNYAL:" in source
    assert "ARAŞTIRMA SIRASI" not in source
    assert "İŞLEM UYGUNLUĞU" not in source


def test_confirmed_breakout_uses_structure_not_score_or_twenty_percent_target():
    rules = __import__("json").loads((ROOT / "config" / "early_radar_rules.json").read_text(encoding="utf-8"))
    assert rules["scan_batch_size"] == 600
    assert rules["scan_core_symbols"] == 100
    assert rules["priority_mover_symbols"] == 60
    assert rules["priority_mover_min_quote_volume_usdt"] == 100000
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
    assert '"hit_by_high_within_horizon": bool(' in tracker
    assert "max_high >= float(target_price)" in tracker


def test_technical_pattern_engine_reports_candles_and_head_shoulders_only():
    result = MODULE.technical_pattern_assessment(sample_frame(180))
    assert isinstance(result["candlestick_patterns"], list)
    assert result["head_shoulders_state"] in {"not_detected", "forming", "breakdown_confirmed", "unknown"}
    assert result["inverse_head_shoulders_state"] in {"not_detected", "forming", "breakout_confirmed", "unknown"}
    assert 0 <= result["points"] <= 3
    assert not any("fibonacci" in key or "sar" in key or "libra" in key for key in result)


def test_fibonacci_sar_and_libra_heuristics_are_removed_from_live_scanner():
    scanner = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    notifier = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert not hasattr(MODULE, "libra_pattern_assessment")
    assert "libra_pattern_assessment(h, atr)" not in scanner
    assert "fibonacci_near" not in scanner
    assert "parabolic_sar" not in scanner
    assert "LIBRA:" not in notifier


def test_higher_timeframe_context_adds_monthly_support_without_extra_data_source():
    daily = sample_frame(400)
    daily["ts"] = np.arange(400) * 86_400_000
    result = MODULE.higher_timeframe_context(daily)
    assert result["weekly_state"] in {"unknown", "bullish", "bearish", "mixed"}
    assert result["monthly_state"] in {"unknown", "bullish", "bearish", "mixed"}
    assert result["monthly_bars"] > 0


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
    # Price structure evidence is the live ranking basis; removed indicator heuristics
    # must not be part of the active scanner.
    assert 'entry+early_setup_points,regime_score' in source
    assert 'early_setup_points = 0' not in source
    assert '4h successive confirmed higher lows: primary bullish structure' in source
    assert 'range compression supports breakout preparation' in source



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



def test_main_score_is_price_structure_weighted_and_bounded():
    structure_heavy = MODULE.calculate_score(20, 7, 5, 0)
    confirmation_heavy = MODULE.calculate_score(10, 14, 5, 0)
    assert structure_heavy > confirmation_heavy
    assert MODULE.calculate_score(30, 12, 5, 4) == 100
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"normalization_model":"price_structure_weighted_v2"' in source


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
    assert context["weekly_state"] == "bullish"
    assert context["monthly_state"] in {"unknown", "bullish", "bearish", "mixed"}
    assert context["monthly_bars"] >= 12
    assert "quarterly_state" not in context


def test_higher_timeframe_context_marks_short_history_unknown():
    context = MODULE.higher_timeframe_context(sample_frame(20))
    assert context["weekly_state"] == "unknown"
    assert context["monthly_state"] == "unknown"
    assert context["monthly_bars"] == 0


def test_higher_timeframe_context_includes_monthly_but_not_quarterly_or_yearly():
    n = 400
    close = 100 + np.arange(n) * 0.2 + np.sin(np.arange(n) / 9) * 1.0
    daily = pd.DataFrame({"ts": np.arange(n, dtype=np.int64) * 86_400_000, "open": close - 0.2, "high": close + 1.0, "low": close - 1.0, "close": close, "volume": np.full(n, 1000.0)})
    context = MODULE.higher_timeframe_context(daily)
    assert context["weekly_bars"] >= 50
    assert context["monthly_state"] in {"unknown", "bullish", "bearish", "mixed"}
    assert context["monthly_bars"] >= 12
    assert "quarterly_state" not in context
    assert "yearly_state" not in context



def test_live_coverage_merges_two_exchange_metadata_without_doubling_ohlcv_budget():
    quality = (ROOT / "scripts" / "quality_screen.py").read_text(encoding="utf-8")
    scanner = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"exchange_source"' in quality
    assert 'MERGED_CRYPTO_UNIVERSE' in quality
    assert 'COVERAGE_NOTE=Both exchanges supply metadata' in quality
    assert 'source=row.get("exchange_source")' in scanner
    assert "select_universe_batch(" in scanner
    assert 'SCAN_SOURCE_COUNTS=' in scanner


def test_hourly_due_gate_preserves_three_hour_full_scan_recovery():
    workflow = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    assert 'cron: "17 */3 * * *"' in workflow
    assert 'cron: "47 * * * *"' in workflow
    assert 'cron: "17 */3 * * *"' in workflow
    assert 'cron: "47 * * * *"' in workflow
    assert 'last_successful_scan_slot' in workflow
    assert 'SCHEDULE_STATE_UPDATED=radar_schedule_state.json' in (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")


def test_gateio_config_maps_to_ccxt_gate_identifier():
    for path in [ROOT / "scripts" / "quality_screen.py", ROOT / "scripts" / "early_radar_scan.py", ROOT / "scripts" / "build_universe.py"]:
        source = path.read_text(encoding="utf-8")
        assert '{"gateio": "gate"}.get(exchange_id, exchange_id)' in source


def test_live_scan_uses_closed_hourly_four_hour_and_daily_candles_only():
    rules = __import__("json").loads((ROOT / "config" / "early_radar_rules.json").read_text(encoding="utf-8"))
    settings = __import__("json").loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    assert 'TFS=["1h","4h","1d"]' in source
    assert "15m" not in rules["minimum_closed_candles"]
    assert settings["timeframes"] == ["1h", "4h", "1d"]
    assert "assess_recent_breakout_window" in source
    assert "momentum_ignition" in source
    assert "ATR_BREAKOUT_EXTENSION" in source
    assert 'cron: "17 */3 * * *"' in workflow
    assert 'cron: "47 * * * *"' in workflow
    assert 'SPOT_QUALITY_SKIP_HISTORY: "1"' in workflow
    assert "Run regression tests" not in workflow
    assert "alert_outcome_tracker.py" not in workflow
    assert "early_radar_performance.py" not in workflow



def test_high_volume_alone_is_not_treated_as_an_extended_price_move():
    assert MODULE.is_price_extended(1.2, 3.0, "confirmed") is False
    assert MODULE.is_price_extended(8.1, 3.0, "confirmed") is False
    assert MODULE.is_price_extended(12.1, 3.0, "confirmed") is True
    assert MODULE.is_price_extended(1.0, 20.1, "confirmed") is True
    assert MODULE.is_price_extended(1.0, 2.0, "confirmed_extended") is True


def test_wrapped_gold_tokens_are_excluded_from_altcoin_universe():
    assert MODULE.is_commodity_linked_symbol("GOLD(XAUT)/USDT")
    assert MODULE.is_commodity_linked_symbol("GOLD(PAXG)/USDT")
    assert MODULE.is_commodity_linked_symbol("XAUT/USDT")
    assert not MODULE.is_commodity_linked_symbol("ALT/USDT")


def test_rising_highs_uses_confirmed_pivots_from_swing_extremes():
    values = [10, 15, 14, 13, 12, 11, 10.2, 15.1, 14.1, 13.1, 12.1, 11.1,
              10.4, 15.2, 14.2, 13.2, 12.2, 11.2, 10.6, 15.3, 14.3, 13.3, 12.3, 11.3]
    result = MODULE.rising_highs_assessment(values)
    assert result["rising_highs"] is True
    assert result["rising_highs_count"] == 2


def test_rising_lows_uses_confirmed_pivots_from_swing_extremes():
    values = [10, 15, 14, 13, 12, 11, 10.2, 15.1, 14.1, 13.1, 12.1, 11.1,
              10.4, 15.2, 14.2, 13.2, 12.2, 11.2, 10.6, 15.3, 14.3, 13.3, 12.3, 11.3]
    result = MODULE.rising_lows_assessment(values)
    assert result["rising_lows"] is True
    assert result["rising_lows_count"] == 2


def test_rising_highs_assessment_detects_orderly_higher_highs_and_rejects_flat_series():
    assert MODULE.rising_highs_assessment([10, 10.1, 10.2, 10.3, 10.5, 10.6, 10.8, 11.0])["rising_highs"] is False
    assert MODULE.rising_highs_assessment([10, 10, 10, 10, 10, 10, 10, 10])["rising_highs"] is False
    assert MODULE.rising_highs_assessment([10, 10.1])["rising_highs"] is False


def test_rising_highs_assessment_uses_latest_confirmed_pivots():
    values = [10, 15, 14, 13, 12, 11, 10.2, 15.1, 14.1, 13.1, 12.1, 11.1,
              10.4, 15.2, 14.2, 13.2, 12.2, 11.2, 10.6, 15.3, 14.3, 13.3, 12.3, 11.3]
    result = MODULE.rising_highs_assessment(values)
    assert result["rising_highs"] is True
    assert result["rising_highs_count"] == 2


def test_rising_lows_assessment_uses_latest_confirmed_pivots():
    values = [10, 15, 14, 13, 12, 11, 10.2, 15.1, 14.1, 13.1, 12.1, 11.1,
              10.4, 15.2, 14.2, 13.2, 12.2, 11.2, 10.6, 15.3, 14.3, 13.3, 12.3, 11.3]
    result = MODULE.rising_lows_assessment(values)
    assert result["rising_lows"] is True
    assert result["rising_lows_count"] == 2


def test_rising_lows_assessment_detects_orderly_higher_lows_and_rejects_flat_series():
    assert MODULE.rising_lows_assessment([10, 10.1, 10.2, 10.3, 10.5, 10.6, 10.8, 11.0])["rising_lows"] is False
    assert MODULE.rising_lows_assessment([10, 10, 10, 10, 10, 10, 10, 10])["rising_lows"] is False
    assert MODULE.rising_lows_assessment([10, 10.1])["rising_lows"] is False



def test_live_performance_and_missed_mover_audit_schedules_are_explicit():
    workflows = ROOT / ".github" / "workflows"
    live = (workflows / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    performance = (workflows / "spot-early-radar-performance.yml").read_text(encoding="utf-8")
    missed = (workflows / "spot-missed-mover-audit.yml").read_text(encoding="utf-8")
    assert 'cron: "17 */3 * * *"' in live
    assert 'cron: "47 * * * *"' in live
    assert 'cron: "17 1 * * 1,4"' in performance
    assert 'cron: "37 1 * * *"' in missed
    assert "--auto-top-gainers 20" in missed
    assert "telegram_notify.py" not in missed
    for name in (
        "spot-data-check.yml",
        "spot-early-radar-scan.yml",
        "spot-universe-check.yml",
        "spot-quality-screen.yml",
    ):
        manual = (workflows / name).read_text(encoding="utf-8")
        assert "workflow_dispatch:" in manual
        assert "schedule:" not in manual


def test_strict_entry_ready_stage_is_available_but_routine_early_watch_is_not_actionable():
    scanner = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    notifier = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert 'entry_ready_prebreakout' in scanner
    assert 'breakout_state in {"approaching", "retest_watch"}' in scanner
    assert '"SPOT_ENTRY_PLAN"' in notifier
    assert 'reward_risk < 1.5' in notifier


def test_fixed_three_hour_slot_schedule_has_offset_recovery():
    workflow = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    assert 'cron: "17 */3 * * *"' in workflow
    assert 'cron: "47 * * * *"' in workflow
    assert 'last_successful_scan_slot' in workflow
    assert 'current_slot' in workflow


def test_quality_screen_does_not_treat_thin_or_very_wide_markets_as_usable():
    source = (ROOT / "scripts" / "quality_screen.py").read_text(encoding="utf-8")
    assert 'vol_class == "very_thin" or spread_class == "very_wide"' in source
    assert 'quality_class = "high_execution_risk"' in source
    assert 'vol_class == "thin" or spread_class == "wide"' in source
    assert 'quality_class = "caution"' in source


def test_schedule_state_advances_only_after_healthy_scan_completion():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert 'completion_ratio >= 0.90' in source
    assert 'SCAN_HEALTHY=' in source
    assert 'SCHEDULE_STATE_NOT_UPDATED=scan_incomplete_or_unhealthy' in source


def test_priority_movers_fit_inside_fixed_scan_budget():
    from market_universe import select_rotating_scan_universe
    rows = [
        {"symbol": f"C{i}/USDT", "exchange_source": "okx", "priority_scan": i < 3}
        for i in range(12)
    ]
    selected = select_rotating_scan_universe(rows, max_symbols=6, core_symbols=3, slot=0, priority_symbols=3)
    assert len(selected) == 6
    assert sum(bool(row.get("priority_scan")) for row in selected) == 3


def test_recent_breakout_window_keeps_a_breakout_visible_between_scans():
    import pandas as pd
    closes = [100 + i * 0.05 for i in range(55)]
    highs = [c + 0.5 for c in closes]
    lows = [c - 0.5 for c in closes]
    # Break resistance on the penultimate candle, then hold above it.
    highs[-4] = 103.0
    highs[-3] = 110.0
    closes[-3] = 109.5
    closes[-2] = 110.2
    closes[-1] = 110.5
    frame = pd.DataFrame({
        "open": closes, "high": highs, "low": lows, "close": closes,
        "volume": [100] * 55, "vr": [1.0] * 52 + [2.0, 1.0, 1.0],
        "atr": [1.0] * 55, "upperwick": [0.2] * 55,
    })
    result = MODULE.assess_recent_breakout_window(frame, lookback=4)
    assert result["state"] == "confirmed_extended"
    assert result["age_bars"] in {1, 2}



def test_priority_mover_slice_ranks_liquid_rebounds_by_strength():
    from market_universe import select_rotating_scan_universe
    rows = [
        {"symbol": "LOW/USDT", "exchange_source": "okx", "priority_scan": True,
         "priority_score": 3.0, "quote_volume_24h_usdt": 900000},
        {"symbol": "REBOUND/USDT", "exchange_source": "okx", "priority_scan": True,
         "priority_score": 8.0, "quote_volume_24h_usdt": 300000},
        {"symbol": "CORE/USDT", "exchange_source": "okx", "priority_scan": False,
         "quote_volume_24h_usdt": 2000000},
    ]
    selected = select_rotating_scan_universe(
        rows, max_symbols=2, core_symbols=0, slot=0, priority_symbols=2
    )
    assert [row["symbol"] for row in selected[:2]] == ["REBOUND/USDT", "LOW/USDT"]


def test_live_mover_audit_uses_existing_ticker_snapshot_and_fixed_ohlcv_budget():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"early_radar_mover_audit.csv"' in source
    assert "QUEUED_FOR_NEXT_BATCH" in source
    assert "change < 10.0 and rebound < 8.0" in source
    assert "no extra OHLCV calls" in source


def test_manual_missed_mover_replay_reports_early_entry_without_guessing_historical_scan_rank():
    source = (ROOT / "scripts" / "missed_mover_diagnostic.py").read_text(encoding="utf-8")
    assert '"early_entry_ready": r.get("early_entry_ready")' in source
    assert "first actionable early entry" in source
    assert "Historical scan membership is not stored" in source
    assert "scanned={rank <= int(S.RULES['max_symbols'])}" not in source


def test_quality_screen_prioritizes_rebounds_from_the_24h_low():
    source = (ROOT / "scripts" / "quality_screen.py").read_text(encoding="utf-8")
    assert "rebound_from_24h_low_pct" in source
    assert "priority_mover_min_rebound_pct" in source
    assert "priority_score" in source


def test_priority_mover_requires_minimum_liquidity_for_gainers_and_rebounds():
    import quality_screen as Q
    config = {
        "priority_mover_min_quote_volume_usdt": 100000,
        "priority_mover_min_change_24h_pct": 6,
        "priority_mover_min_rebound_pct": 4,
    }
    assert Q.is_priority_mover(20, 25, 250000, "watchlist", config)
    assert Q.is_priority_mover(-5, 12, 150000, "caution", config)
    assert not Q.is_priority_mover(40, 50, 50000, "watchlist", config)
    assert not Q.is_priority_mover(40, 50, 200000, "high_execution_risk", config)


def test_telegram_keeps_early_watch_report_only():
    source = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert "EARLY_STATE_PATH" not in source
    assert "send_early_watch_card" not in source
    assert "TELEGRAM_EARLY_WATCH_SENT" not in source
    assert "TELEGRAM_RESEARCH_EARLY_WATCH_NOT_SENT" in source



def test_structural_stop_uses_nearest_confirmed_swing_not_old_48h_wick():
    lows = [100, 99, 98, 97, 96, 90, 96, 98, 99, 100, 101, 102,
            106, 108, 105, 109, 111, 112, 113, 114, 115, 116, 117, 118]
    frame = pd.DataFrame({"low": lows, "high": [v + 2 for v in lows], "close": [v + 1 for v in lows]})
    result = MODULE.structural_support_reference(frame, price=115, atr=2, lookback=48)
    assert result == 105.0


def test_structural_stop_falls_back_to_nearby_24h_base_when_no_pivot():
    lows = list(np.linspace(100, 110, 24))
    frame = pd.DataFrame({"low": lows, "high": [v + 1 for v in lows], "close": [v + .5 for v in lows]})
    assert MODULE.structural_support_reference(frame, price=111, atr=1, lookback=48) is None
    result, used_fallback = MODULE.select_structural_support(
        frame, price=111, atr=1, support_48h=99.0
    )
    assert result == min(lows)
    assert used_fallback is True


def test_structural_stop_rejects_support_far_below_current_price():
    lows = [50.0] * 24
    frame = pd.DataFrame({"low": lows, "high": [51.0] * 24, "close": [50.5] * 24})
    assert MODULE.structural_support_reference(frame, price=100, atr=2, lookback=48) is None



def test_support_selector_does_not_fall_back_to_distant_48h_wick():
    lows = [50.0] * 24
    frame = pd.DataFrame({"low": lows, "high": [51.0] * 24, "close": [50.5] * 24})
    support, used_fallback = MODULE.select_structural_support(
        frame, price=100, atr=2, support_48h=50.0
    )
    assert support is None
    assert used_fallback is True


def test_support_selector_allows_48h_fallback_only_when_nearby():
    lows = [100.0] * 24
    frame = pd.DataFrame({"low": lows, "high": [101.0] * 24, "close": [100.5] * 24})
    support, used_fallback = MODULE.select_structural_support(
        frame, price=108, atr=1, support_48h=100.0
    )
    assert support == 100.0
    assert used_fallback is True



def test_early_discovery_watch_surfaces_quiet_structural_movers_without_relaxing_entry_gates():
    scanner = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    notifier = (ROOT / "scripts" / "telegram_notify.py").read_text(encoding="utf-8")
    assert '"early_discovery_watch"] = bool(' in scanner
    assert 'RULES.get("early_discovery_min_score", 12)' in scanner
    assert '"early_discovery_watch":early_watch["early_discovery_watch"]' in scanner
    assert 'r.get("early_watch_candidate") or r.get("early_discovery_watch")' in scanner
    # Discovery is report-only: Telegram must not consume the new field.
    assert "early_discovery_watch" not in notifier


def test_missed_mover_replay_preserves_exchange_source_and_checks_liquid_rebounds():
    source = (ROOT / "scripts" / "missed_mover_diagnostic.py").read_text(encoding="utf-8")
    assert 'result[(source, symbol)]' in source
    assert 'S.SETTINGS.get("fallback_exchange")' in source
    assert 'rebound < min_rebound' in source
    assert '"exchange_source": source' in source
    assert 'entry_rows = N.build_alert_rows' in source


def test_missed_mover_audit_runs_initial_named_examples_after_scanner_changes():
    workflow = (ROOT / ".github" / "workflows" / "spot-missed-mover-audit.yml").read_text(encoding="utf-8")
    assert "branches: [main, research/discovery-lane-rebuild-2026-12]" in workflow
    assert "ref: ${{ github.ref }}" in workflow
    assert "VANA/USDT,EVAA/USDT,EVA/USDT" in workflow
    assert "RITUAL/USDT,BTW/USDT,PROS/USDT,AKE/USDT,SI/USDT" in workflow
    assert "scripts/telegram_notify.py" not in workflow



def test_early_reversal_discovery_surfaces_evaa_like_pre_move_evidence():
    result = MODULE.early_reversal_discovery_assessment(
        compression=True, swing_structure=False, obv_watch=True,
        volume_ratio=3.83, relative_4h=0.687, rsi=45.42,
        return_4h=-1.0, quality_class="liquidity_ok_for_research",
    )
    assert result["eligible"] is True
    assert result["evidence_count"] == 3
    assert "flow_or_volume_expansion" in result["evidence_families"]


def test_early_reversal_discovery_surfaces_vana_like_structure_reversal():
    result = MODULE.early_reversal_discovery_assessment(
        compression=True, swing_structure=True, obv_watch=False,
        volume_ratio=0.75, relative_4h=1.888, rsi=44.71,
        return_4h=-1.0, quality_class="watchlist",
    )
    assert result["eligible"] is True
    assert result["evidence_count"] == 3


def test_early_reversal_discovery_does_not_surface_weak_eul_like_setup():
    result = MODULE.early_reversal_discovery_assessment(
        compression=True, swing_structure=False, obv_watch=False,
        volume_ratio=0.35, relative_4h=1.767, rsi=44.16,
        return_4h=-1.0, quality_class="liquidity_ok_for_research",
    )
    assert result["eligible"] is False
    assert result["evidence_count"] == 2


def test_early_reversal_discovery_rejects_unknown_or_data_review_quality():
    for quality in ("unknown", "needs_data_review"):
        result = MODULE.early_reversal_discovery_assessment(
            compression=True, swing_structure=True, obv_watch=True,
            volume_ratio=2.0, relative_4h=1.0, rsi=50.0,
            return_4h=0.0, quality_class=quality,
        )
        assert result["eligible"] is False


def test_early_reversal_discovery_rejects_extended_price_moves():
    result = MODULE.early_reversal_discovery_assessment(
        compression=True, swing_structure=True, obv_watch=True,
        volume_ratio=2.0, relative_4h=1.0, rsi=55.0,
        return_4h=22.0, quality_class="liquidity_ok_for_research",
        price_extended=True,
    )
    assert result["eligible"] is False

def test_missed_mover_research_replay_keeps_high_execution_risk_movers():
    source = (ROOT / "scripts" / "missed_mover_diagnostic.py").read_text(encoding="utf-8")
    assert 'if quality == "needs_data_review":' in source
    assert 'if quality in {"high_execution_risk", "needs_data_review"}:' not in source
    assert "This is a research replay, not an executable universe." in source


def test_high_execution_risk_reversal_is_retained_only_in_research_discovery():
    common = dict(
        compression=True,
        swing_structure=True,
        obv_watch=True,
        volume_ratio=1.8,
        relative_4h=1.2,
        rsi=54.0,
        return_4h=1.5,
        price_extended=False,
    )
    high_risk = MODULE.early_reversal_discovery_assessment(
        **common, quality_class="high_execution_risk"
    )
    assert high_risk["eligible"] is True
    assert high_risk["evidence_count"] == 4
    assert "RESEARCH_ONLY_REVERSAL" in high_risk["note"]

    # Unknown/data-review universes remain excluded even from this lane.
    assert MODULE.early_reversal_discovery_assessment(
        **common, quality_class="needs_data_review"
    )["eligible"] is False
    assert MODULE.early_reversal_discovery_assessment(
        **common, quality_class="unknown"
    )["eligible"] is False



def test_spot_bottoming_recognizes_resilience_without_positive_four_hour_leadership():
    result = MODULE.spot_bottoming_assessment(
        compression=True, long_consolidation=False, swing_structure=True,
        obv_watch=False, volume_ratio=1.0, return_1h=0.2, return_4h=-0.5,
        relative_4h=-0.2, relative_1d=0.4, btc_daily_state="bearish",
        rsi=48, trend_4h="mixed", trend_1d="mixed", trend_1w="bearish",
        breakout_state="not_ready", structure_broken=False,
        price_extended=False, quality_class="liquidity_ok_for_research",
    )
    assert result["bottoming_candidate"] is True
    assert result["phase"] == "BOTTOMING_OR_BASE_CANDIDATE"
    assert result["trend_hierarchy"]["daily_primary"] == "mixed"
    assert "market_resilience" in result["evidence_families"]


def test_spot_phase_separates_four_hour_bounce_from_bearish_daily_trend():
    result = MODULE.spot_bottoming_assessment(
        compression=False, long_consolidation=False, swing_structure=False,
        obv_watch=False, volume_ratio=1.0, return_1h=0.5, return_4h=2.0,
        relative_4h=1.0, relative_1d=-4.0, btc_daily_state="bearish",
        rsi=55, trend_4h="bullish", trend_1d="bearish", trend_1w="bearish",
        breakout_state="not_ready", structure_broken=False,
        price_extended=False, quality_class="liquidity_ok_for_research",
    )
    assert result["phase"] == "SHORT_TERM_BOUNCE_LONG_TERM_BEARISH"
    assert result["bottoming_candidate"] is False


def test_spot_bottoming_rejects_broken_structure_and_extended_price():
    common = dict(
        compression=True, long_consolidation=True, swing_structure=True,
        obv_watch=True, volume_ratio=1.8, return_1h=0.5, return_4h=1.0,
        relative_4h=1.0, relative_1d=2.0, btc_daily_state="mixed",
        rsi=55, trend_4h="bullish", trend_1d="mixed", trend_1w="mixed",
        breakout_state="not_ready", quality_class="liquidity_ok_for_research",
    )
    broken = MODULE.spot_bottoming_assessment(**common, structure_broken=True, price_extended=False)
    extended = MODULE.spot_bottoming_assessment(**common, structure_broken=False, price_extended=True)
    assert broken["bottoming_candidate"] is False
    assert extended["bottoming_candidate"] is False


def test_confirmed_breakout_has_phase_precedence_over_base_candidate():
    result = MODULE.spot_bottoming_assessment(
        compression=True, long_consolidation=True, swing_structure=True,
        obv_watch=True, volume_ratio=2.0, return_1h=1.0, return_4h=4.0,
        relative_4h=2.0, relative_1d=3.0, btc_daily_state="bullish",
        rsi=60, trend_4h="bullish", trend_1d="bullish", trend_1w="bullish",
        breakout_state="confirmed", structure_broken=False,
        price_extended=False, quality_class="liquidity_ok_for_research",
    )
    assert result["phase"] == "BREAKOUT_CONFIRMED"
    assert result["bottoming_candidate"] is True



def test_spot_bottoming_keeps_ohlcv_only_unknown_quality_as_research_candidate():
    result = MODULE.spot_bottoming_assessment(
        compression=False, long_consolidation=False, daily_base_compression=True,
        swing_structure=True, obv_watch=True, volume_ratio=1.1,
        return_1h=0.2, return_4h=0.5, relative_4h=-0.2, relative_1d=0.4,
        btc_daily_state="bearish", rsi=48, trend_4h="mixed",
        trend_1d="bearish", trend_1w="bearish", breakout_state="not_ready",
        structure_broken=False, price_extended=False, quality_class="unknown",
    )
    assert result["bottoming_candidate"] is True
    assert result["daily_base_compression"] is True
    assert result["data_quality_caution"] is True
    assert result["phase"] == "SHORT_TERM_BOUNCE_LONG_TERM_BEARISH"


def test_spot_target_scenarios_use_only_observed_resistance_and_historical_highs():
    scenarios = MODULE.build_spot_target_scenarios(
        price=100, atr=2,
        structural_levels=[
            {"price": 110, "target_price": 109.5, "source": "RESISTANCE_4H", "timeframe": "4h"},
            {"price": 150, "target_price": 149.5, "source": "RESISTANCE_1D", "timeframe": "1d"},
        ],
        high_30d=110, high_90d=220,
    )
    assert [row["target_price"] for row in scenarios] == [109.5, 149.5, 219.5]
    assert scenarios[0]["upside_pct"] == 9.5
    assert scenarios[-1]["source"] == "90D_HIGH"
    assert all("probability" not in row for row in scenarios)


def test_spot_target_scenarios_do_not_invent_targets_without_observed_levels():
    assert MODULE.build_spot_target_scenarios(100, 2, [], None, None) == []



def test_spot_bottoming_candidates_have_a_separate_research_report_artifact():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert '"spot_bottoming_candidate_count"' in source
    assert '"spot_bottoming_candidates"' in source
    assert 'early_radar_spot_bottoming_candidates.csv' in source



def test_double_bottom_identifies_forming_and_confirmed_neckline_reclaim():
    frame = sample_frame(100, slope=0.0)
    frame["open"] = 100.0
    frame["close"] = 100.0
    frame["high"] = 101.0
    frame["low"] = 99.0
    frame.loc[20, "low"] = 90.0
    frame.loc[40, "low"] = 91.0
    frame.loc[30, "high"] = 110.0
    frame.loc[40, "high"] = 101.0
    forming = MODULE.double_bottom_assessment(frame)
    assert forming["state"] == "forming"
    assert forming["is_candidate"] is True
    assert forming["is_confirmed"] is False
    frame.loc[99, "close"] = 111.0
    confirmed = MODULE.double_bottom_assessment(frame)
    assert confirmed["state"] == "confirmed"
    assert confirmed["is_confirmed"] is True


def test_double_bottom_is_an_independent_spot_base_evidence_family():
    result = MODULE.spot_bottoming_assessment(
        compression=False, long_consolidation=False, swing_structure=False,
        double_bottom=True, obv_watch=True, volume_ratio=1.0,
        return_1h=0.1, return_4h=0.2, relative_4h=-0.2, relative_1d=0.3,
        btc_daily_state="bearish", rsi=50, trend_4h="mixed",
        trend_1d="mixed", trend_1w="bearish", breakout_state="not_ready",
        quality_class="liquidity_ok_for_research",
    )
    assert result["bottoming_candidate"] is True
    assert "double_bottom_support" in result["evidence_families"]


def test_scheduled_research_workflows_keep_telegram_opt_in_and_historical_is_read_only():
    workflows = ROOT / ".github" / "workflows"
    live = (workflows / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    historical = (workflows / "spot-early-radar-historical.yml").read_text(encoding="utf-8")
    missed = (workflows / "spot-missed-mover-audit.yml").read_text(encoding="utf-8")
    assert 'inputs.test_telegram == true || inputs.send_telegram == true' in live
    assert 'cron: "17 2 1 * *"' in historical
    assert "scripts/early_radar_backtest.py" in historical
    assert "telegram_notify.py" not in historical
    assert 'cron: "37 1 * * *"' in missed


def test_all_eligible_symbols_are_covered_across_deterministic_batches():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from scan_batching import select_universe_batch

    rows = [
        {"symbol": f"COIN{i:03d}/USDT", "exchange_source": "okx"}
        for i in range(600)
    ]
    cursor = 0
    visited = []
    batch_sizes = []
    for _ in range(3):
        batch, meta = select_universe_batch(rows, batch_size=250, cursor=cursor)
        visited.extend(row["symbol"] for row in batch)
        batch_sizes.append(len(batch))
        cursor = meta["next_cursor"]
    assert batch_sizes == [250, 250, 100]
    assert len(set(visited)) == 600
    assert cursor == 0


def test_failed_batch_can_retry_without_advancing_cursor():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from scan_batching import select_universe_batch

    rows = [{"symbol": f"C{i}/USDT", "exchange_source": "okx"} for i in range(510)]
    first, meta = select_universe_batch(rows, batch_size=250, cursor=0)
    retry, retry_meta = select_universe_batch(rows, batch_size=250, cursor=meta["cursor"])
    assert [r["symbol"] for r in first] == [r["symbol"] for r in retry]
    assert retry_meta["next_cursor"] == 250


def test_batch_cursor_resets_when_universe_membership_changes():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from scan_batching import select_universe_batch

    original = [{"symbol": f"C{i}/USDT", "exchange_source": "okx"} for i in range(510)]
    changed = original + [{"symbol": "NEW/USDT", "exchange_source": "okx"}]
    _, first = select_universe_batch(original, batch_size=250, cursor=250)
    _, second = select_universe_batch(changed, batch_size=250, cursor=0)
    assert first["universe_fingerprint"] != second["universe_fingerprint"]


def test_full_universe_batch_cursor_only_advances_after_both_sources_and_healthy_scan():
    source = (ROOT / "scripts" / "early_radar_scan.py").read_text(encoding="utf-8")
    assert "source_coverage_complete = all(exchange_id in exchanges for exchange_id in exchange_ids)" in source
    assert "and source_coverage_complete" in source
    assert '"scan_batch_cursor": int(scan_batch["next_cursor"])' in source
    assert '"scan_universe_fingerprint": scan_batch["universe_fingerprint"]' in source


def test_live_workflow_has_600_symbol_batches_and_no_scheduled_telegram():
    workflow = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    rules = __import__("json").loads((ROOT / "config" / "early_radar_rules.json").read_text(encoding="utf-8"))
    telegram = workflow.split("- name: Send Telegram connection test or strict actionable alerts", 1)[1].split("- name:", 1)[0]
    assert rules["scan_batch_size"] == 600
    assert "timeout-minutes: 45" in workflow
    assert "if: github.event_name == 'workflow_dispatch'" in telegram
    assert "inputs.test_telegram == true || inputs.send_telegram == true" in telegram


def test_scan_batch_state_persists_even_when_manual_telegram_test_is_selected():
    workflow = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text(encoding="utf-8")
    state_step = workflow.split("- name: Persist Telegram alert deduplication state", 1)[1].split("- name:", 1)[0]
    assert "if: always()" in state_step
    assert "inputs.test_telegram != true" not in state_step
