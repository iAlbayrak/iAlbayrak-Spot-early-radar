import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_v2_outcomes", ROOT / "scripts" / "spot_radar_v2_outcomes.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def frame(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


def test_same_bar_stop_and_target_is_resolved_conservatively_as_stop_first():
    result = MODULE.evaluate_forward_path(
        frame([[100, 115, 94, 105]]), entry_price=100, stop_price=95,
        target_returns_pct=(10,)
    )
    assert result["targets"]["10"]["state"] == "stop_first_same_bar_ambiguous"
    assert result["stop"]["state"] == "stop_hit"


def test_target_before_later_stop_records_target_and_time_to_target():
    result = MODULE.evaluate_forward_path(
        frame([[100, 111, 99, 108], [108, 109, 94, 96]]),
        entry_price=100, stop_price=95, target_returns_pct=(10,)
    )
    assert result["targets"]["10"]["state"] == "target_hit"
    assert result["targets"]["10"]["bars_to_target"] == 1
    assert result["stop"]["bars_to_stop"] == 2


def test_mfe_mae_and_round_trip_costs_are_reported():
    result = MODULE.evaluate_forward_path(
        frame([[100, 112, 98, 108]]), entry_price=100, stop_price=95,
        target_returns_pct=(10,), fee_pct_per_side=0.1, slippage_pct_per_side=0.1
    )
    assert result["mfe_pct"] == pytest.approx(12.0)
    assert result["mae_pct"] == pytest.approx(-2.0)
    assert result["round_trip_cost_pct"] == pytest.approx(0.4)
    assert result["targets"]["10"]["net_target_return_after_costs_pct"] == pytest.approx(9.6)


def test_no_forward_data_is_unmeasured_not_a_failure_or_win():
    result = MODULE.evaluate_forward_path(
        frame([]), entry_price=100, stop_price=95
    )
    assert result["status"] == "unmeasured"
    assert result["mfe_pct"] is None


def test_invalid_stop_and_negative_costs_fail_closed():
    with pytest.raises(ValueError):
        MODULE.evaluate_forward_path(frame([[100, 110, 90, 105]]), 100, 100)
    with pytest.raises(ValueError):
        MODULE.evaluate_forward_path(frame([[100, 110, 90, 105]]), 100, 95, fee_pct_per_side=-1)


def test_dynamic_atr_trail_uses_prior_bar_information_and_ratchets_up():
    past = frame([[100, 101, 99, 100] for _ in range(30)])
    future = frame([
        [100, 110, 99, 108],
        [108, 109, 103, 105],
    ])
    result = MODULE.evaluate_dynamic_atr_trail(
        past, future, entry_price=100, atr_multiple=2.0,
        target_returns_pct=(10, 20), fee_pct_per_side=0, slippage_pct_per_side=0,
    )
    assert result["targets"]["10"]["state"] == "target_hit"
    assert result["targets"]["20"]["state"] == "stop_hit"
    assert result["targets"]["20"]["final_or_exit_trailing_stop"] > 96
    assert result["stop_update_policy"] == "prior_bar_atr_and_prior_high_watermark_only"


def test_dynamic_atr_same_bar_stop_target_collision_is_stop_first():
    past = frame([[100, 101, 99, 100] for _ in range(30)])
    future = frame([[100, 110, 95, 105]])
    result = MODULE.evaluate_dynamic_atr_trail(
        past, future, entry_price=100, atr_multiple=2.0,
        target_returns_pct=(10,), fee_pct_per_side=0, slippage_pct_per_side=0,
    )
    assert result["targets"]["10"]["state"] == "stop_first_same_bar_ambiguous"


def test_dynamic_atr_trail_fails_closed_without_decision_atr():
    past = frame([[100, 100, 100, 100] for _ in range(30)])
    future = frame([[100, 102, 99, 101]])
    result = MODULE.evaluate_dynamic_atr_trail(past, future, 100, atr_multiple=2.0)
    assert result["status"] == "unmeasured"
    assert result["reason"] == "decision_atr_unavailable"


def test_fixed_stop_mfe_is_capped_at_exit_not_later_unreachable_rally():
    future = frame([
        [100, 101, 94, 95],
        [95, 150, 90, 140],
    ])
    result = MODULE.evaluate_forward_path(
        future, entry_price=100, stop_price=95,
        target_returns_pct=(20,), fee_pct_per_side=0, slippage_pct_per_side=0,
    )
    target = result["targets"]["20"]
    assert target["state"] == "stop_hit_first"
    assert result["mfe_pct"] == pytest.approx(50.0)  # full-horizon potential only
    assert target["mfe_until_exit_pct"] == pytest.approx(1.0)
    assert target["bars_observed_until_exit"] == 1


def test_forward_outcome_reports_net_r_after_costs_for_target_and_stop():
    target = MODULE.evaluate_forward_path(
        frame([[100, 112, 99, 110]]), 100, 90, (10,), 0.1, 0.1
    )
    target_row = target["targets"]["10"]
    assert target_row["state"] == "target_hit"
    assert target_row["net_realized_return_after_costs_pct"] == pytest.approx(9.6)
    assert target_row["net_r_multiple"] == pytest.approx(0.96)
    assert target["initial_risk_pct"] == pytest.approx(10.0)

    stopped = MODULE.evaluate_forward_path(
        frame([[100, 102, 89, 95]]), 100, 90, (10,), 0.1, 0.1
    )
    stop_row = stopped["targets"]["10"]
    assert stop_row["state"] == "stop_hit_first"
    assert stop_row["net_r_multiple"] == pytest.approx(-1.04)
    assert stopped["stop"]["net_r_multiple"] == pytest.approx(-1.04)


def test_unreached_target_uses_horizon_close_for_mark_to_market_net_r():
    result = MODULE.evaluate_forward_path(
        frame([[100, 105, 99, 103]]), 100, 90, (10,), 0.1, 0.1
    )
    row = result["targets"]["10"]
    assert row["state"] == "not_reached"
    assert row["net_realized_return_after_costs_pct"] == pytest.approx(2.6)
    assert row["net_r_multiple"] == pytest.approx(0.26)
