import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_engines_v2", ROOT / "scripts" / "spot_radar_engines_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_engines_are_independent_and_one_engine_can_create_candidate():
    result = MODULE.evaluate_discovery_engines({
        "rvol": 2.0, "volume_z": 2.1,
        "price_return_pct": None, "spot_cvd_change": None, "close": None,
        "vwap": None, "support_defended": None, "higher_lows": None,
        "spring_reclaim": None, "bbw_percentile": None, "near_resistance": None,
        "breakout_confirmed": None, "relative_strength_pct": None, "extension_pct": None,
    })
    assert result["candidate_engines"] == ["volume_anomaly"]
    assert result["has_research_candidate"] is True
    assert result["engines"]["early_accumulation"]["state"] == "unknown"


def test_early_accumulation_requires_executed_flow_and_support_confirmation():
    base = {
        "rvol": 1.0, "volume_z": 0.0, "price_return_pct": 0.5,
        "spot_cvd_change": 1000, "close": 10.2, "vwap": 10.0,
        "support_defended": True,
    }
    result = MODULE.evaluate_discovery_engines(base)
    assert result["engines"]["early_accumulation"]["candidate"] is True
    base["spot_cvd_change"] = None
    result = MODULE.evaluate_discovery_engines(base)
    assert result["engines"]["early_accumulation"]["state"] == "unknown"


def test_high_volume_with_flat_price_does_not_equal_absorption():
    result = MODULE.evaluate_discovery_engines({
        "rvol": 4.0, "volume_z": 5.0, "price_return_pct": 0.1,
        "spot_cvd_change": -500, "close": 10.0, "vwap": 10.0,
        "support_defended": True,
    })
    assert result["engines"]["volume_anomaly"]["candidate"] is True
    assert result["engines"]["early_accumulation"]["candidate"] is False


def test_structure_and_breakout_preparation_are_separate_engines():
    result = MODULE.evaluate_discovery_engines({
        "higher_lows": True, "spring_reclaim": False,
        "bbw_percentile": 0.1, "near_resistance": True,
    })
    assert result["engines"]["structural_reversal"]["candidate"] is True
    assert result["engines"]["breakout_preparation"]["candidate"] is True


def test_momentum_ignition_requires_volume_relative_strength_and_extension_control():
    result = MODULE.evaluate_discovery_engines({
        "rvol": 3.0, "relative_strength_pct": 2.0,
        "extension_pct": 4.0, "breakout_confirmed": True,
    })
    assert result["engines"]["momentum_ignition"]["candidate"] is True
    result = MODULE.evaluate_discovery_engines({
        "rvol": 4.0, "relative_strength_pct": -1.0,
        "extension_pct": 4.0, "breakout_confirmed": True,
    })
    assert result["engines"]["momentum_ignition"]["candidate"] is False


def test_unknown_quality_never_becomes_an_implicit_pass_and_veto_preserves_discovery():
    discovery = MODULE.evaluate_discovery_engines({"rvol": 2.0})
    qualified = MODULE.apply_shared_qualification(discovery, {})
    assert qualified["qualification"]["eligible_for_research_watch"] is False
    assert qualified["qualification"]["status"] == "unknown"
    assert set(qualified["qualification"]["unknowns"]) == {"liquidity", "data_quality", "manipulation"}
    vetoed = MODULE.apply_shared_qualification(
        discovery, {"liquidity_status": "high_risk"}
    )
    assert vetoed["has_research_candidate"] is True
    assert vetoed["qualification"]["eligible_for_research_watch"] is False


def test_adx_di_is_optional_confirmation_not_a_momentum_hard_gate():
    base = {
        "rvol": 3.0, "relative_strength_pct": 2.0,
        "extension_pct": 4.0, "breakout_confirmed": True,
    }
    without_adx = MODULE.evaluate_discovery_engines(base)
    assert without_adx["engines"]["momentum_ignition"]["candidate"] is True
    with_adx = MODULE.evaluate_discovery_engines({
        **base, "adx14": 25, "plus_di14": 30, "minus_di14": 12,
    })
    result = with_adx["engines"]["momentum_ignition"]
    assert result["candidate"] is True
    assert "optional_adx_di_trend_confirmation" in result["reasons"]
    assert "trend_strength" in result["evidence_families"]


def test_volume_engine_uses_time_of_day_and_trade_count_anomalies():
    result = MODULE.evaluate_discovery_engines({
        "time_of_day_rvol": 2.0, "trade_count_z": 2.5,
        "rvol": 1.0, "volume_z": 0.0,
    })
    volume = result["engines"]["volume_anomaly"]
    assert volume["candidate"] is True
    assert "time_of_day_normalized_volume_anomaly" in volume["reasons"]
    assert "trade_count_anomaly" in volume["reasons"]


def test_breakout_preparation_accepts_compressed_base_with_confirmed_retest():
    result = MODULE.evaluate_discovery_engines({
        "bbw_percentile": 0.7, "base_range_width_48_pct": 5.0,
        "near_resistance": False, "breakout_retest_20": True,
    })
    assert result["engines"]["breakout_preparation"]["candidate"] is True


def test_early_accumulation_reports_persistent_base_and_repeated_support_as_context():
    result = MODULE.evaluate_discovery_engines({
        "spot_cvd_change": 1000, "price_return_pct": 0.5,
        "close": 10.2, "vwap": 10.0, "support_defended": True,
        "base_duration_48_bars": 18, "support_test_count_48": 3,
    })
    early = result["engines"]["early_accumulation"]
    assert early["candidate"] is True
    assert "sustained_compressed_base_with_repeated_support_tests" in early["reasons"]
