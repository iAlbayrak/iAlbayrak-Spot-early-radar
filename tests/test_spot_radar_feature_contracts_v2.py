import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "config" / "spot_radar_feature_contracts_v2.json"
MATRIX_PATH = ROOT / "docs" / "spot-radar-recommendation-matrix-v2.md"


def load_contract():
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def test_all_sources_and_later_user_recommendations_are_explicitly_inventoried():
    contract = load_contract()
    groups = {item["id"]: item for item in contract["source_groups"]}
    assert {"grok", "claude", "google", "later_user_inputs"} <= set(groups)
    for group in groups.values():
        assert group["recommendations"], group["id"]
    assert "ACCEPT" in MATRIX_PATH.read_text(encoding="utf-8")
    assert "DEFER_DATA" in MATRIX_PATH.read_text(encoding="utf-8")
    assert "REJECT" in MATRIX_PATH.read_text(encoding="utf-8")


def test_every_feature_contract_has_disposition_engine_layer_and_missing_policy():
    contract = load_contract()
    assert len(contract["feature_contracts"]) >= 20
    ids = set()
    for feature in contract["feature_contracts"]:
        assert feature["id"] not in ids
        ids.add(feature["id"])
        for key in ("disposition", "engine", "layer", "timeframes", "source",
                    "calculation", "missing", "validation"):
            assert feature.get(key), (feature["id"], key)


def test_experimental_thresholds_are_not_silent_hard_gates():
    contract = load_contract()
    assert contract["policy"]["threshold_policy"] == "experimental_parameter_grid_not_universal_hard_gates"
    grid = contract["threshold_experiments"]
    assert grid["quote_volume_usdt_24h"] == [1000000, 10000000, 15000000]
    assert grid["relative_volume_multipliers"] == [1.5, 2.0, 2.5, 3.0]
    assert grid["breakout_lookback_closed_bars"] == [20, 48, 96]
    assert grid["float_ratio_hard_gate"] is False


def test_no_cvd_proxy_or_missing_data_is_misrepresented():
    contract = load_contract()
    assert contract["policy"]["missing_data"] == "unknown_not_positive_not_automatic_pass"
    cvd = next(x for x in contract["feature_contracts"] if x["id"] == "spot_cvd")
    assert "not_obv_substitute" in cvd["missing"]
    assert contract["policy"]["probability_display"] == "disabled_until_calibrated_out_of_sample"


def test_validation_gate_requires_shared_point_in_time_and_ablation():
    required = set(load_contract()["validation_gates"])
    assert "shared_point_in_time_live_replay_feature_library" in required
    assert "walk_forward_and_untouched_out_of_sample_across_regimes" in required
    assert "baseline_each_engine_combination_and_feature_ablations" in required
    assert "probability_calibration_before_any_probability_display" in required


def test_dex_is_a_separate_universe_and_spot_radar_never_places_orders():
    contract = load_contract()
    dex = next(x for x in contract["feature_contracts"] if x["id"] == "dex_discovery")
    assert dex["engine"] == "dex_discovery_separate"
    assert contract["mode"] == "research_only_no_order_execution"
