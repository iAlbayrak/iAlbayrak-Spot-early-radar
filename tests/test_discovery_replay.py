import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from discovery_replay import build_ohlcv_snapshot_rows, build_scan_universe_audit, forward_outcome, replay_symbol_frames


def test_universe_audit_accounts_for_selected_and_excluded_rows_without_mutating_selection():
    rows = [
        {"symbol": f"C{i}/USDT", "quote_volume_24h_usdt": 1000-i,
         "priority_scan": "true" if i == 3 else "false", "priority_score": 10 if i == 3 else 0}
        for i in range(8)
    ]
    selected = [rows[3], rows[0], rows[1]]
    before = [r["symbol"] for r in selected]
    audit = build_scan_universe_audit(rows, selected, slot=7, priority_limit=1)
    assert len(audit) == len(rows)
    assert sum(r["selected_for_ohlcv"] for r in audit) == 3
    assert next(r for r in audit if r["symbol"] == "C3/USDT")["selection_bucket"] == "priority"
    assert next(r for r in audit if r["symbol"] == "C7/USDT")["selection_bucket"] == "outside_250_budget"
    assert [r["symbol"] for r in selected] == before


def test_forward_outcome_uses_only_candles_after_decision_time():
    frame = pd.DataFrame({
        "ts": [0, 3_600_000, 7_200_000, 10_800_000],
        "open": [100, 100, 100, 100],
        "high": [101, 110, 112, 108],
        "low": [99, 98, 97, 96],
        "close": [100, 105, 108, 107],
        "volume": [1, 1, 1, 1],
    })
    result = forward_outcome(frame, 3_600_000, 100, 2)
    assert result["observations"] == 2
    assert result["close_return_pct"] == 8.0
    assert result["mfe_pct"] == 12.0
    assert result["mae_pct"] == -3.0


def test_replay_passes_only_closed_timeframe_candles_and_tracks_forward_horizons():
    hourly = pd.DataFrame({
        "ts": [i * 3_600_000 for i in range(8)],
        "open": [100.0] * 8, "high": [101.0 + i for i in range(8)],
        "low": [99.0] * 8, "close": [100.0 + i for i in range(8)],
        "volume": [10.0] * 8,
    })
    four_hour = pd.DataFrame({
        "ts": [0, 4 * 3_600_000],
        "open": [100.0, 104.0], "high": [105.0, 109.0],
        "low": [99.0, 103.0], "close": [104.0, 108.0], "volume": [40.0, 40.0],
    })
    daily = pd.DataFrame(columns=hourly.columns)
    seen = []

    def analyze(symbol, fs, ticker, quality, regimes):
        seen.append((int(fs["1h"].iloc[-1]["ts"]), len(fs["4h"])))
        return {"status": "monitor_or_reject", "alert_phase": "MONITOR",
                "early_discovery_watch": True, "risk_flags": [],
                "early_watch_score": 19, "early_watch_reasons": "higher_lows;obv_flow",
                "preparation_evidence_count": 2, "preparation_stage_ready": True,
                "rising_lows": True, "rising_highs": False,
                "range_compression_watch": True, "obv_accumulation_watch": True,
                "obv_flow_ratio_20h": 0.31, "relative_strength_vs_btc_pct_points": 1.4,
                "breakout_distance_to_resistance_pct": 6.2,
                "risk_score_heuristic_0_100": 24}

    rows = replay_symbol_frames(
        "TEST/USDT", {"1h": hourly, "4h": four_hour, "1d": daily},
        analyze, lambda symbol, price, ts: {"bid": price * .999, "ask": price * 1.001},
        step_hours=3, horizons=(3,)
    )
    assert rows
    assert all(ts + 3_600_000 <= row["decision_time_ms"] for (ts, _), row in zip(seen, rows))
    assert all(count == 1 for _, count in seen)  # 4h history appears only after its first close
    assert rows[0]["early_discovery_watch"] is True
    assert rows[0]["early_watch_score"] == 19
    assert rows[0]["preparation_evidence_count"] == 2
    assert rows[0]["obv_flow_ratio_20h"] == 0.31
    assert rows[0]["breakout_distance_to_resistance_pct"] == 6.2
    assert rows[0]["rising_lows"] is True
    assert "3h_mfe_pct" in rows[0]




def test_research_discovery_variants_isolate_daily_and_momentum_relaxations():
    from discovery_replay import research_discovery_variants

    cfg_like = {
        "early_watch_score": 25, "trend_4h": "mixed", "trend_1d": "bearish",
        "rsi_1h": 55, "return_1h_pct": 1.0, "return_4h_pct": 3.0,
        "quality_class": "liquidity_ok_for_research", "breakout_state": "not_ready",
    }
    flags = research_discovery_variants(cfg_like)
    assert flags["research_gate_current_reconstructed"] is False
    assert flags["research_gate_daily_relaxed"] is True
    assert flags["research_gate_daily_only_blocked"] is True
    assert flags["research_gate_wider_only_added"] is False

    weak_momentum = dict(cfg_like, trend_1d="bullish", rsi_1h=38, return_4h_pct=-10)
    flags = research_discovery_variants(weak_momentum)
    assert flags["research_gate_daily_relaxed"] is False
    assert flags["research_gate_wider_momentum"] is True
    assert flags["research_gate_wider_only_added"] is True

    unsafe = dict(cfg_like, quality_class="high_execution_risk")
    flags = research_discovery_variants(unsafe)
    assert not flags["research_gate_daily_relaxed"]
    assert not flags["research_gate_wider_momentum"]

    extended = dict(cfg_like, return_1h_pct=13)
    flags = research_discovery_variants(extended)
    assert not flags["research_gate_daily_relaxed"]
    assert not flags["research_gate_wider_momentum"]


def test_summary_reports_coverage_returns_and_explicit_no_hit_rate():
    from discovery_replay import summarize_discovery_variants

    rows = [
        {"research_gate_current_reconstructed": True, "research_gate_daily_relaxed": True,
         "research_gate_wider_momentum": False, "24h_observations": 24,
         "24h_close_return_pct": 4.0, "24h_mfe_pct": 12.0, "24h_mae_pct": -3.0},
        {"research_gate_current_reconstructed": False, "research_gate_daily_relaxed": True,
         "research_gate_wider_momentum": True, "24h_observations": 24,
         "24h_close_return_pct": -2.0, "24h_mfe_pct": 5.0, "24h_mae_pct": -6.0},
        {"research_gate_current_reconstructed": True, "research_gate_daily_relaxed": False,
         "research_gate_wider_momentum": False, "24h_observations": 0,
         "24h_close_return_pct": None, "24h_mfe_pct": None, "24h_mae_pct": None},
    ]
    summary = summarize_discovery_variants(rows, horizons=(24,), mfe_threshold_pct=10)
    current = next(row for row in summary if row["variant"] == "research_gate_current_reconstructed")
    relaxed = next(row for row in summary if row["variant"] == "research_gate_daily_relaxed")
    assert current["candidate_decisions"] == 2
    assert current["outcome_covered_decisions"] == 1
    assert current["mfe_threshold_hit_rate_pct"] == 100.0
    assert relaxed["candidate_decisions"] == 2
    assert relaxed["mean_close_return_pct"] == 1.0
    assert relaxed["mfe_threshold_hit_rate_pct"] == 50.0
    assert relaxed["no_mfe_threshold_hit_rate_pct"] == 50.0


def test_ohlcv_snapshot_serializes_only_available_closed_frames():
    frames = {
        "1h": pd.DataFrame({"ts": [0], "open": [1], "high": [2], "low": [.5], "close": [1.5], "volume": [10]}),
        "4h": pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"]),
    }
    rows = build_ohlcv_snapshot_rows("TEST/USDT", "okx", frames, snapshot_slot_utc=123)
    assert len(rows) == 1
    assert rows[0] == {
        "snapshot_slot_utc": 123, "symbol": "TEST/USDT", "exchange_source": "okx",
        "timeframe": "1h", "ts": 0, "open": 1.0, "high": 2.0,
        "low": .5, "close": 1.5, "volume": 10.0,
    }

def test_replay_rejects_zero_step():
    with __import__("pytest").raises(ValueError):
        replay_symbol_frames("X", {"1h": pd.DataFrame()}, lambda *a: {}, lambda *a: {}, step_hours=0)


def test_point_in_time_snapshot_frame_excludes_future_archives_and_open_candles():
    from discovery_replay import point_in_time_snapshot_frame

    hour = 3_600_000
    rows = [
        # Available by slot 8 (24h); only candles closed by slot 8 are eligible.
        {"snapshot_slot_utc": 8, "symbol": "X/USDT", "timeframe": "1h",
         "ts": 20 * hour, "open": 1, "high": 2, "low": .5, "close": 1.5, "volume": 10},
        {"snapshot_slot_utc": 8, "symbol": "X/USDT", "timeframe": "1h",
         "ts": 24 * hour, "open": 1, "high": 2, "low": .5, "close": 1.5, "volume": 10},
        # Same candle first appears in a later snapshot with altered values:
        # earlier point-in-time data must remain authoritative.
        {"snapshot_slot_utc": 16, "symbol": "X/USDT", "timeframe": "1h",
         "ts": 20 * hour, "open": 1, "high": 99, "low": .5, "close": 90, "volume": 99},
        {"snapshot_slot_utc": 8, "symbol": "Y/USDT", "timeframe": "1h",
         "ts": 20 * hour, "open": 1, "high": 2, "low": .5, "close": 1.5, "volume": 10},
    ]
    result = point_in_time_snapshot_frame(rows, "X/USDT", "1h", decision_slot_utc=8)
    assert result["ts"].tolist() == [20 * hour]
    assert result.iloc[0]["close"] == 1.5
    assert point_in_time_snapshot_frame(rows, "X/USDT", "1h", 7).empty


def test_point_in_time_snapshot_frame_validates_timeframe_and_missing_data():
    import pytest
    from discovery_replay import point_in_time_snapshot_frame

    assert point_in_time_snapshot_frame([], "X/USDT", "4h", 8).empty
    with pytest.raises(ValueError):
        point_in_time_snapshot_frame([], "X/USDT", "15m", 8)


def test_point_in_time_snapshot_frame_isolates_exchange_sources():
    from discovery_replay import point_in_time_snapshot_frame

    hour = 3_600_000
    rows = [
        {"snapshot_slot_utc": 8, "symbol": "X/USDT", "exchange_source": "binance",
         "timeframe": "1h", "ts": 20 * hour, "open": 1, "high": 2, "low": .5,
         "close": 1.5, "volume": 10},
        {"snapshot_slot_utc": 8, "symbol": "X/USDT", "exchange_source": "okx",
         "timeframe": "1h", "ts": 20 * hour, "open": 1, "high": 3, "low": .5,
         "close": 2.5, "volume": 20},
    ]
    result = point_in_time_snapshot_frame(
        rows, "X/USDT", "1h", 8, exchange_source="okx"
    )
    assert result.iloc[0]["close"] == 2.5
    assert point_in_time_snapshot_frame(
        rows, "X/USDT", "1h", 8, exchange_source="coinbase"
    ).empty



def test_snapshot_archive_replay_inputs_separate_point_in_time_features_from_future_outcomes():
    from discovery_replay import build_snapshot_archive_replay_inputs

    hour = 3_600_000
    rows = []
    def add(slot, symbol, tf, ts, close):
        rows.append({
            "snapshot_slot_utc": slot, "symbol": symbol, "exchange_source": "okx",
            "timeframe": tf, "ts": ts, "open": close, "high": close + 1,
            "low": close - 1, "close": close, "volume": 10,
        })

    # At slot 8 (24h), only the 22h hourly candle is closed and archived.
    add(8, "X/USDT", "1h", 22 * hour, 100)
    add(8, "X/USDT", "4h", 16 * hour, 100)
    # Later daily snapshot contributes future hourly candles for outcomes only.
    add(16, "X/USDT", "1h", 24 * hour, 105)
    add(16, "X/USDT", "1h", 25 * hour, 108)
    add(16, "X/USDT", "4h", 20 * hour, 105)

    decisions = build_snapshot_archive_replay_inputs(rows, horizons=(3,))
    first = next(item for item in decisions if item["decision_slot_utc"] == 8)
    assert first["frames"]["1h"]["ts"].tolist() == [22 * hour]
    assert first["frames"]["4h"]["ts"].tolist() == [16 * hour]
    assert first["3h_observations"] == 2
    assert first["3h_close_return_pct"] == 8.0
    assert first["ticker_context_available"] is False
    assert first["quality_context_available"] is False
    assert first["quality_class"] == "unknown"


def test_snapshot_archive_replay_inputs_keep_exchanges_separate():
    from discovery_replay import build_snapshot_archive_replay_inputs

    hour = 3_600_000
    rows = []
    for exchange, price in (("binance", 100.0), ("okx", 200.0)):
        rows.extend([
            {"snapshot_slot_utc": 8, "symbol": "X/USDT", "exchange_source": exchange,
             "timeframe": "1h", "ts": 22 * hour, "open": price, "high": price + 1,
             "low": price - 1, "close": price, "volume": 10},
            {"snapshot_slot_utc": 8, "symbol": "X/USDT", "exchange_source": exchange,
             "timeframe": "4h", "ts": 16 * hour, "open": price, "high": price + 1,
             "low": price - 1, "close": price, "volume": 40},
        ])
    decisions = build_snapshot_archive_replay_inputs(rows, horizons=(3,))
    assert {item["exchange_source"] for item in decisions} == {"binance", "okx"}
    prices = {item["exchange_source"]: item["decision_price"] for item in decisions}
    assert prices == {"binance": 100.0, "okx": 200.0}

def test_weekly_history_requires_coverage_and_uses_sequential_low_to_later_high():
    from discovery_replay import rolling_peak_from_trough_pct, rolling_change_pct, update_symbol_price_history

    day = 86_400_000
    now = 10 * day
    samples = [
        {"symbol": "X/USDT", "exchange_source": "okx", "timestamp_ms": (now - i * day),
         "close": 100 + i, "high": 110 + i, "low": 90 + i}
        for i in range(7, -1, -1)
    ]
    history = update_symbol_price_history({}, samples, now)
    rows = history["okx:X/USDT"]
    assert len(rows) == 8
    assert rolling_peak_from_trough_pct(rows, now) is not None
    assert rolling_change_pct(120, rows, now) is not None
    assert rolling_peak_from_trough_pct(rows[-4:], now) is None


def test_weekly_history_isolated_by_exchange_and_replaces_duplicate_candles():
    from discovery_replay import update_symbol_price_history

    day = 86_400_000
    sample = {"symbol": "X/USDT", "exchange_source": "okx", "timestamp_ms": day,
              "close": 10, "high": 12, "low": 9}
    result = update_symbol_price_history({}, [sample, dict(sample, close=11, high=13)], 10 * day)
    assert result["okx:X/USDT"] == [{"timestamp_ms": day, "close": 11.0, "high": 13.0, "low": 9.0}]
    assert "gateio:X/USDT" not in result

def test_resistance_room_variant_is_research_only_and_keeps_risk_reward_guards():
    from discovery_replay import research_discovery_variants

    eligible = {
        "early_watch_score": 25, "trend_4h": "mixed", "trend_1d": "bearish",
        "rsi_1h": 55, "return_1h_pct": 1, "return_4h_pct": 2,
        "quality_class": "caution", "breakout_state": "not_ready",
        "nearest_overhead_resistance_room_pct": 10,
        "structural_risk_pct": 5, "spread_pct": 0.3,
        "price_last_closed_1h": 100,
        "take_profit_plan": {"tp1_reference": 110},
        "preparation_evidence_count": 2,
        "structure_health": {"state": "healthy"},
    }
    flags = research_discovery_variants(eligible)
    assert flags["research_gate_resistance_room_8_12"] is True
    assert flags["research_gate_current_reconstructed"] is False

    assert not research_discovery_variants(
        dict(eligible, nearest_overhead_resistance_room_pct=12.1)
    )["research_gate_resistance_room_8_12"]
    assert not research_discovery_variants(
        dict(eligible, structural_risk_pct=10.1)
    )["research_gate_resistance_room_8_12"]
    assert not research_discovery_variants(
        dict(eligible, spread_pct=0.51)
    )["research_gate_resistance_room_8_12"]
    assert not research_discovery_variants(
        dict(eligible, structure_health={"state": "broken"})
    )["research_gate_resistance_room_8_12"]
    assert not research_discovery_variants(
        dict(eligible, preparation_evidence_count=1)
    )["research_gate_resistance_room_8_12"]
    assert not research_discovery_variants(
        dict(eligible, take_profit_plan={"tp1_reference": 107})
    )["research_gate_resistance_room_8_12"]


def test_early_base_reclaim_variant_is_conservative_and_research_only():
    from discovery_replay import research_discovery_variants

    calm = {
        "early_watch_score": 18, "trend_4h": "mixed", "trend_1d": "bearish",
        "rsi_1h": 52, "return_1h_pct": 0.8, "return_4h_pct": 2.0,
        "quality_class": "caution", "breakout_state": "not_ready",
        "nearest_overhead_resistance_room_pct": 8.0,
        "structural_risk_pct": 7.0, "spread_pct": 0.5,
        "price_last_closed_1h": 100.0,
        "take_profit_plan": {"tp1_reference": 108.0},
        "preparation_evidence_count": 2,
        "structure_health": {"state": "healthy"},
    }
    assert research_discovery_variants(calm)["research_gate_early_base_reclaim"] is True
    assert research_discovery_variants(
        dict(calm, return_1h_pct=2.0)
    )["research_gate_early_base_reclaim"] is False
    assert research_discovery_variants(
        dict(calm, return_4h_pct=5.0)
    )["research_gate_early_base_reclaim"] is False
    assert research_discovery_variants(
        dict(calm, preparation_evidence_count=1)
    )["research_gate_early_base_reclaim"] is False
    assert research_discovery_variants(
        dict(calm, spread_pct=0.76)
    )["research_gate_early_base_reclaim"] is False
    assert research_discovery_variants(
        dict(calm, quality_class="high_execution_risk")
    )["research_gate_early_base_reclaim"] is False


def test_independent_gate_episodes_keep_first_signal_and_separate_symbols_and_exchanges():
    from discovery_replay import select_independent_gate_episodes

    rows = [
        {"exchange_source": "okx", "symbol": "X/USDT", "time_utc": "2026-01-01T00:00:00Z", "gate": True, "value": 1},
        {"exchange_source": "okx", "symbol": "X/USDT", "time_utc": "2026-01-04T00:00:00Z", "gate": True, "value": 2},
        {"exchange_source": "okx", "symbol": "X/USDT", "time_utc": "2026-01-08T00:00:00Z", "gate": True, "value": 3},
        {"exchange_source": "okx", "symbol": "Y/USDT", "time_utc": "2026-01-02T00:00:00Z", "gate": True, "value": 4},
        {"exchange_source": "gateio", "symbol": "X/USDT", "time_utc": "2026-01-02T00:00:00Z", "gate": True, "value": 5},
        {"exchange_source": "okx", "symbol": "X/USDT", "time_utc": "2026-01-01T00:00:00Z", "gate": False, "value": 6},
    ]
    selected = select_independent_gate_episodes(pd.DataFrame(rows), "gate", min_gap_hours=168)
    assert set(selected["value"]) == {1, 3, 4, 5}
    assert len(selected) == 4


def test_independent_gate_episodes_reject_invalid_gap_and_ignore_invalid_times():
    import pytest
    from discovery_replay import select_independent_gate_episodes

    frame = pd.DataFrame([
        {"exchange_source": "okx", "symbol": "X/USDT", "time_utc": "bad", "gate": True},
        {"exchange_source": "okx", "symbol": "X/USDT", "time_utc": "2026-01-01T00:00:00Z", "gate": True},
    ])
    assert len(select_independent_gate_episodes(frame, "gate")) == 1
    with pytest.raises(ValueError):
        select_independent_gate_episodes(frame, "gate", min_gap_hours=0)



def test_forward_outcome_labels_upside_targets_and_first_hit_drawdown():
    frame = pd.DataFrame({
        "ts": [i * 3_600_000 for i in range(5)],
        "open": [100, 100, 100, 100, 100],
        "high": [101, 108, 121, 151, 205],
        "low": [99, 95, 97, 99, 100],
        "close": [100, 105, 118, 148, 200],
        "volume": [1, 1, 1, 1, 1],
    })
    result = forward_outcome(frame, 3_600_000, 100, 4)
    assert result["target_20_hit"] is True
    assert result["target_20_first_hit_hours"] == 2
    assert result["target_20_mae_before_hit_pct"] == -5.0
    assert result["target_50_hit"] is True
    assert result["target_50_first_hit_hours"] == 3
    assert result["target_100_hit"] is True
    assert result["target_100_first_hit_hours"] == 4
    assert result["target_200_hit"] is False
    assert result["target_200_first_hit_hours"] is None


def test_discovery_summary_reports_spot_bottoming_target_hit_rates():
    from discovery_replay import summarize_discovery_variants

    rows = [
        {
            "research_gate_spot_bottoming": True,
            "24h_observations": 24, "24h_close_return_pct": 8.0,
            "24h_mfe_pct": 55.0, "24h_mae_pct": -4.0,
            "target_20_hit": True, "target_20_first_hit_hours": 12,
            "target_50_hit": True, "target_50_first_hit_hours": 23,
            "target_100_hit": False, "target_100_first_hit_hours": None,
            "target_200_hit": False, "target_200_first_hit_hours": None,
        },
        {
            "research_gate_spot_bottoming": True,
            "24h_observations": 24, "24h_close_return_pct": -2.0,
            "24h_mfe_pct": 10.0, "24h_mae_pct": -8.0,
            "target_20_hit": False, "target_20_first_hit_hours": None,
            "target_50_hit": False, "target_50_first_hit_hours": None,
            "target_100_hit": False, "target_100_first_hit_hours": None,
            "target_200_hit": False, "target_200_first_hit_hours": None,
        },
    ]
    summary = summarize_discovery_variants(rows, horizons=(24,))
    spot = next(row for row in summary if row["variant"] == "research_gate_spot_bottoming")
    assert spot["candidate_decisions"] == 2
    assert spot["target_hit_rates_pct"]["20"] == 50.0
    assert spot["target_hit_rates_pct"]["50"] == 50.0
    assert spot["median_target_first_hit_hours"]["20"] == 12.0
