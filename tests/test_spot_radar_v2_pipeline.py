import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_v2_pipeline", ROOT / "scripts" / "spot_radar_v2_pipeline.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def candles(n=260):
    close = 100 + np.arange(n) * 0.05 + np.sin(np.arange(n) / 6)
    return pd.DataFrame({
        "timestamp": np.arange(n, dtype=np.int64) * 3_600_000,
        "open": close - 0.1, "high": close + 0.6, "low": close - 0.6,
        "close": close, "volume": np.full(n, 1000.0),
    })


def test_pipeline_uses_shared_feature_and_engine_path_and_keeps_missing_flow_unknown():
    result = MODULE.build_research_snapshot(
        candles(),
        context={"quality": {"liquidity_status": "acceptable",
                             "data_quality_status": "valid",
                             "manipulation_status": "clear"}}
    )
    assert result["mode"] == "research_only_no_order_execution"
    assert result["discovery"]["engines"]["early_accumulation"]["state"] == "unknown"
    assert result["feature_availability"]["spot_cvd"] == "unknown"
    assert result["probability"] is None
    assert result["target_plan"]["status"] in {"scenario_plan", "below_minimum_upside_objective"}
    assert result["target_plan"]["upside_is_capped"] is False
    assert result["target_plan"]["scenarios"]


def test_pipeline_can_use_verified_trade_flow_but_still_needs_support_defense():
    trades = pd.DataFrame({
        "timestamp": np.arange(120),
        "price": np.full(120, 100.0),
        "amount": np.ones(120),
        "side": ["buy"] * 120,
    })
    result = MODULE.build_research_snapshot(
        candles(), trades=trades,
        context={"support_defended": True, "quality": {
            "liquidity_status": "acceptable", "data_quality_status": "valid",
            "manipulation_status": "clear"
        }}
    )
    assert result["feature_availability"]["spot_cvd"] == "available"
    assert result["engine_input"]["spot_cvd_change"] is not None


def test_pipeline_fails_closed_on_empty_or_invalid_candle_input():
    import pytest
    with pytest.raises(ValueError):
        MODULE.build_research_snapshot(pd.DataFrame(columns=[
            "timestamp", "open", "high", "low", "close", "volume"
        ]))


def test_pipeline_uses_derived_support_and_confirmed_structure_when_context_absent():
    frame = candles()
    frame.loc[259, "low"] = frame.loc[258, "low"] * 0.995
    frame.loc[259, "close"] = frame.loc[258, "close"] * 1.002
    result = MODULE.build_research_snapshot(frame, context={"quality": {
        "liquidity_status": "unknown", "data_quality_status": "valid",
        "manipulation_status": "unknown"
    }})
    features = result["features"]
    assert result["engine_input"]["support_defended"] == bool(features["support_defended_20"])
    assert result["engine_input"]["higher_lows"] == bool(features["higher_lows_confirmed"])
    assert result["engine_input"]["spring_reclaim"] == bool(features["spring_reclaim_20"])
    assert result["engine_input"]["adx14"] is not None


def test_pipeline_accepts_causally_precomputed_feature_prefix():
    from spot_radar_features_v2 import build_ohlcv_features
    frame = candles()
    precomputed = build_ohlcv_features(frame)
    context = {"quality": {"liquidity_status": "unknown", "data_quality_status": "valid", "manipulation_status": "unknown"}}
    direct = MODULE.build_research_snapshot(frame, context=context)
    cached = MODULE.build_research_snapshot(frame, context=context, precomputed_features=precomputed)
    assert cached["as_of"] == direct["as_of"]
    assert cached["features"]["atr14"] == direct["features"]["atr14"]
    assert cached["engine_input"] == direct["engine_input"]


def test_pipeline_rejects_precomputed_features_from_a_future_timestamp():
    import pytest
    from spot_radar_features_v2 import build_ohlcv_features
    frame = candles()
    later = pd.concat([frame, candles().tail(1).assign(timestamp=frame["timestamp"].iloc[-1] + 3600000)])
    with pytest.raises(ValueError, match="must end at"):
        MODULE.build_research_snapshot(frame, precomputed_features=build_ohlcv_features(later))


def test_pipeline_wires_extended_technical_features_and_taker_flow_into_engines():
    from spot_radar_features_v2 import build_ohlcv_features
    frame = candles()
    result = MODULE.build_research_snapshot(frame, precomputed_features=build_ohlcv_features(frame))
    for key in ("rsi14", "macd_histogram", "base_range_width_48_pct",
                "support_test_count_48", "breakout_retest_20", "ath_price_discovery",
                "time_of_day_rvol", "trade_count_z", "taker_buy_sell_ratio"):
        assert key in result["engine_input"]


def test_pipeline_fuses_external_context_with_asof_and_unknown_states():
    frame = candles()
    decision_ms = int(frame["timestamp"].iloc[-1])
    result = MODULE.build_research_snapshot(frame, context={
        "source": {"observed_at_ms": decision_ms},
        "orderbook": {"status": "available", "spread_bps": 4.0},
        "derivatives": {"status": "partial", "open_interest_change_1h_pct": 3.0},
        "onchain": {"status": "available", "historical_pit_eligible": False,
                    "observed_at_ms": decision_ms},
        "social": {"status": "available", "observed_at_ms": decision_ms + 1},
    })
    states = result["context_evidence_availability"]
    assert states["orderbook"] == "available"
    assert states["derivatives"] == "partial"
    assert states["onchain"] == "not_pit_eligible"
    assert states["social"] == "rejected_future_data"
    assert states["holders"] == "unknown"


def test_context_fusion_converts_datetime_candles_to_epoch_milliseconds():
    frame = candles()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="ms", utc=True)
    decision_ms = int(frame["timestamp"].iloc[-1].timestamp() * 1000)
    result = MODULE.build_research_snapshot(frame, context={
        "source": {"observed_at_ms": decision_ms},
        "orderbook": {"status": "available", "spread_bps": 3.0},
    })
    assert result["context_evidence"]["orderbook"]["status"] == "available"


def test_context_analysis_turns_explicit_contract_flags_into_a_veto_but_not_missing_sources():
    frame = candles()
    decision_ms = int(frame["timestamp"].iloc[-1])
    result = MODULE.build_research_snapshot(frame, context={
        "source": {"observed_at_ms": decision_ms},
        "contract_risk": {"status": "flags_available", "flags": {"is_honeypot": True}},
        "quality": {"liquidity_status": "acceptable", "data_quality_status": "valid",
                    "manipulation_status": "clear"},
    })
    assert result["context_analysis"]["risk_status"] == "high_risk"
    assert "contract_risk_is_honeypot" in result["context_analysis"]["veto_reasons"]
    assert result["discovery"]["qualification"]["status"] == "vetoed"


def test_context_analysis_emits_experimental_cautions_without_probability_or_hard_veto():
    frame = candles()
    decision_ms = int(frame["timestamp"].iloc[-1])
    result = MODULE.build_research_snapshot(frame, context={
        "source": {"observed_at_ms": decision_ms},
        "orderbook": {"status": "available", "spread_bps": 80.0,
                      "depth_imbalance_1pct": 0.9},
    })
    assert result["context_analysis"]["risk_status"] == "caution"
    assert "wide_orderbook_spread" in result["context_analysis"]["cautions"]
    assert result["context_analysis"]["veto_reasons"] == []
    assert result["probability"] is None



def test_live_context_uses_explicit_scan_decision_time_after_candle_open():
    frame = candles()
    candle_open_ms = int(frame["timestamp"].iloc[-1])
    observed_ms = candle_open_ms + 3_600_000 + 250
    result = MODULE.build_research_snapshot(frame, context={
        "decision_time_ms": observed_ms,
        "source": {"observed_at_ms": observed_ms},
        "orderbook": {"status": "available", "observed_at_ms": observed_ms,
                      "spread_bps": 4.0},
    })
    assert result["context_evidence_availability"]["orderbook"] == "available"
