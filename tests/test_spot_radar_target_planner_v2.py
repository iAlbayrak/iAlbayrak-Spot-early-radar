import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_target_planner_v2",
    ROOT / "scripts" / "spot_radar_target_planner_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_target_planner_is_not_capped_at_thirty_percent():
    plan = MODULE.build_dynamic_target_plan({
        "close": 1.0,
        "atr14": 0.14,
        "prior_high_20": 1.10,
        "prior_high_48": 1.20,
        "prior_high_96": 1.30,
    })
    assert plan["status"] == "scenario_plan"
    assert plan["upside_is_capped"] is False
    assert plan["highest_scenario_upside_pct"] >= 100
    assert any(item["upside_band"] == "100_plus" for item in plan["scenarios"])
    extreme = next(item for item in plan["scenarios"] if item["upside_band"] == "100_plus")
    assert extreme["scenario_class"] == "extreme_stretch"
    assert extreme["reachability_assessment"] == "confirmation_missing"
    assert "positive_spot_flow" in extreme["missing_confirmation"]


def test_base_height_projection_requires_confirmed_breakout():
    features = {
        "close": 10,
        "atr14": 1,
        "prior_high_20": 10.2,
        "prior_base_range_width_48_pct": 25,
    }
    no_breakout = MODULE.build_dynamic_target_plan(features, breakout_confirmed=False)
    assert not any(item["kind"] == "base_height_measured_move" for item in no_breakout["scenarios"])
    with_breakout = MODULE.build_dynamic_target_plan(features, breakout_confirmed=True)
    assert any(item["kind"] == "base_height_measured_move" for item in with_breakout["scenarios"])


def test_missing_atr_or_entry_never_invents_targets():
    plan = MODULE.build_dynamic_target_plan({"close": 10, "atr14": None})
    assert plan["status"] == "unavailable"
    assert plan["scenarios"] == []
    assert plan["probability"] is None


def test_nearest_overhead_structure_is_base_case_when_present():
    plan = MODULE.build_dynamic_target_plan({
        "close": 100, "atr14": 2,
        "prior_high_20": 125, "prior_high_48": 140,
    })
    assert plan["base_case"]["kind"] in {"structural_resistance", "confluence"}
    assert plan["base_case"]["target_price"] == 125



def test_sub_twenty_resistance_is_a_checkpoint_not_the_main_upside_objective():
    plan = MODULE.build_dynamic_target_plan({
        "close": 100, "atr14": 1,
        "prior_high_20": 108, "prior_high_48": 112,
    })
    assert plan["checkpoints_below_20pct"]
    assert all(item["upside_pct"] < 20 for item in plan["checkpoints_below_20pct"])
    assert plan["base_case"] is None
    assert plan["status"] == "below_minimum_upside_objective"
