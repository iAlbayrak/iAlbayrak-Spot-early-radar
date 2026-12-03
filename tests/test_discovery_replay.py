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



def test_universe_audit_labels_research_discovery_lane_separately():
    rows = [
        {"symbol": "SAFE/USDT", "priority_scan": True, "priority_score": 9},
        {"symbol": "MOVER/USDT", "priority_scan": False, "discovery_scan": True,
         "discovery_score": 40, "quality_class": "high_execution_risk"},
        {"symbol": "OTHER/USDT", "priority_scan": False, "discovery_scan": False},
    ]
    selected = [rows[0], rows[1]]
    audit = build_scan_universe_audit(
        rows, selected, slot=2, priority_limit=1, discovery_limit=1,
    )
    assert next(r for r in audit if r["symbol"] == "SAFE/USDT")["selection_bucket"] == "priority"
    assert next(r for r in audit if r["symbol"] == "MOVER/USDT")["selection_bucket"] == "discovery_mover"
    assert next(r for r in audit if r["symbol"] == "OTHER/USDT")["selection_bucket"] == "outside_250_budget"



def test_rr_aware_resistance_room_variant_is_research_only_and_keeps_risk_guards():
    from discovery_replay import research_discovery_variants

    ritual_like = {
        "early_watch_score": 25,
        "trend_4h": "mixed",
        "trend_1d": "unknown",
        "rsi_1h": 50.39,
        "return_1h_pct": -0.46,
        "return_4h_pct": -2.46,
        "quality_class": "caution",
        "breakout_state": "not_ready",
        "preparation_evidence_count": 3,
        "structure_health": {"state": "healthy", "hard_break": False},
        "structural_risk_pct": 2.49,
        "nearest_overhead_resistance_room_pct": 10.47,
        "spread_pct": 0.10,
        "take_profit_plan": {"tp1_r_multiple_gross": 4.2},
    }
    flags = research_discovery_variants(ritual_like)
    assert flags["research_gate_rr_aware_room_expanded"] is True

    # The wider room is not admitted if any independent risk guard fails.
    assert not research_discovery_variants(dict(
        ritual_like, structural_risk_pct=10.5
    ))["research_gate_rr_aware_room_expanded"]
    assert not research_discovery_variants(dict(
        ritual_like, structure_health={"state": "broken", "hard_break": True}
    ))["research_gate_rr_aware_room_expanded"]
    assert not research_discovery_variants(dict(
        ritual_like, take_profit_plan={"tp1_r_multiple_gross": 1.2}
    ))["research_gate_rr_aware_room_expanded"]
    assert not research_discovery_variants(dict(
        ritual_like, spread_pct=0.8
    ))["research_gate_rr_aware_room_expanded"]



def test_rolling_change_pct_uses_only_recent_historical_daily_closes():
    from discovery_replay import rolling_change_pct

    day = 86_400_000
    now = 10 * day
    history = [
        {"timestamp_ms": 3 * day, "close": 100.0},
        {"timestamp_ms": 1 * day, "close": 80.0},
        {"timestamp_ms": 11 * day, "close": 999.0},  # future sample is ignored
    ]
    assert rolling_change_pct(150.0, history, now) == 50.0
    assert rolling_change_pct(150.0, [{"timestamp_ms": day, "close": 100.0}], now) is None


def test_update_symbol_price_history_is_exchange_scoped_bounded_and_idempotent():
    from discovery_replay import update_symbol_price_history

    day = 86_400_000
    existing = {
        "gateio:X/USDT": [
            {"timestamp_ms": day, "close": 1.0},
            {"timestamp_ms": 2 * day, "close": 1.1},
        ],
        "okx:X/USDT": [{"timestamp_ms": 2 * day, "close": 2.0}],
    }
    results = [
        {"symbol": "X/USDT", "exchange_source": "gateio",
         "last_closed_1d_at_ms": 2 * day, "price_last_closed_1d": 1.2},
        {"symbol": "Y/USDT", "exchange_source": "okx",
         "last_closed_1d_at_ms": 3 * day, "price_last_closed_1d": 5.0},
    ]
    updated = update_symbol_price_history(existing, results, now_ms=3 * day)
    assert updated["gateio:X/USDT"][-1]["close"] == 1.2
    assert updated["okx:X/USDT"][-1]["close"] == 2.0
    assert updated["okx:Y/USDT"][-1]["close"] == 5.0



def test_rolling_peak_from_trough_catches_pump_then_fade():
    from discovery_replay import rolling_peak_from_trough_pct

    day = 86_400_000
    now = 10 * day
    history = [
        {"timestamp_ms": 4 * day, "high": 110.0, "low": 100.0, "close": 105.0},
        {"timestamp_ms": 6 * day, "high": 250.0, "low": 80.0, "close": 100.0},
        {"timestamp_ms": 9 * day, "high": 120.0, "low": 90.0, "close": 95.0},
    ]
    assert rolling_peak_from_trough_pct(history, now) == 150.0



def test_rolling_peak_from_trough_requires_minimum_weekly_history_coverage():
    from discovery_replay import rolling_peak_from_trough_pct

    day = 86_400_000
    now = 10 * day
    short_history = [
        {"timestamp_ms": 8 * day, "high": 250.0, "low": 80.0, "close": 100.0},
        {"timestamp_ms": 9 * day, "high": 120.0, "low": 90.0, "close": 95.0},
    ]
    assert rolling_peak_from_trough_pct(short_history, now) is None



def test_update_symbol_price_history_seeds_multiple_closed_daily_candles():
    from discovery_replay import update_symbol_price_history

    day = 86_400_000
    samples = [
        {"symbol": "R/USDT", "exchange_source": "gateio",
         "timestamp_ms": i * day, "close": 100 + i, "high": 110 + i, "low": 90 + i}
        for i in range(1, 9)
    ]
    history = update_symbol_price_history({}, samples, now_ms=9 * day)
    assert len(history["gateio:R/USDT"]) == 8
    assert history["gateio:R/USDT"][0]["timestamp_ms"] == day
    assert history["gateio:R/USDT"][-1]["high"] == 118
