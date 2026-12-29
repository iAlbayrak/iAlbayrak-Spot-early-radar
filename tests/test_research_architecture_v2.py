import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_research_architecture_v2_has_five_independent_discovery_engines():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    arch = cfg["research_architecture_v2"]
    assert arch["strategy"] == "Volume-led Early Accumulation"
    assert len(arch["discovery_engines"]) == 5
    assert len(set(arch["discovery_engines"])) == 5


def test_unintegrated_metrics_are_explicitly_unknown_not_assumed_positive():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    arch = cfg["research_architecture_v2"]
    assert "unknown, never positive evidence" in arch["scoring_policy"]
    by_id = {layer["id"]: layer for layer in arch["layers"]}
    assert len(by_id) == 12
    for layer_id in (
        "onchain_tokenomics_holders",
        "fundamentals_development",
    ):
        assert by_id[layer_id]["status"] == "not_integrated"
    assert by_id["risk_manipulation"]["status"] == "partial"
    for layer_id in (
        "spot_demand_absorption",
        "derivatives_context",
        "orderbook_liquidity",
        "dex_discovery",
        "outcome_validation",
    ):
        assert by_id[layer_id]["status"] == "partial"


def test_supply_and_unlock_rules_do_not_create_unvalidated_hard_float_cutoff():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    tokenomics = next(
        layer for layer in cfg["research_architecture_v2"]["layers"]
        if layer["id"] == "onchain_tokenomics_holders"
    )
    assert "No universal 70/75/80 percent float cutoff" in tokenomics["policy"]
    assert cfg["research_architecture_v2"]["research_only_candidate_context"][
        "float_ratio_thresholds"
    ] == "feature_not_hard_gate"


def test_validation_requires_point_in_time_walk_forward_and_ablation():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    required = set(cfg["research_architecture_v2"]["validation_requirements"])
    assert "point_in_time_features_only" in required
    assert "walk_forward_and_out_of_sample" in required
    assert "ablation_per_feature_and_per_engine" in required
    assert "no_probability_display_without_calibration" in required



def test_v2_inventory_contracts_and_research_modules_are_registered_without_live_wiring():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    arch = cfg["research_architecture_v2"]
    assert arch["source_inventory"] == "docs/spot-radar-recommendation-matrix-v2.md"
    assert arch["feature_contracts"] == "config/spot_radar_feature_contracts_v2.json"
    assert arch["research_feature_module"] == "scripts/spot_radar_features_v2.py"
    assert arch["discovery_engine_module"] == "scripts/spot_radar_engines_v2.py"
    assert arch["production_integration_status"] == "not_connected_research_only"



def test_shared_research_pipeline_is_registered_but_not_wired_to_live_scanner():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    arch = cfg["research_architecture_v2"]
    assert arch["shared_research_pipeline"] == "scripts/spot_radar_v2_pipeline.py"
    assert arch["production_integration_status"] == "not_connected_research_only"



def test_v2_outcome_evaluator_is_registered_for_conservative_forward_measurement():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    assert cfg["research_architecture_v2"]["outcome_evaluator"] == "scripts/spot_radar_v2_outcomes.py"



def test_public_adapters_and_replay_are_registered_as_research_only():
    cfg = json.loads((ROOT / "config" / "spot_radar_feature_contracts_v2.json").read_text())
    adapters = {item["id"]: item for item in cfg["data_adapters"]}
    assert adapters["ccxt_public_spot"]["status"] == "implemented_research_only"
    assert adapters["ccxt_public_perpetual_context"]["auth_required"] is False
    assert adapters["dexscreener_public_pool_context"]["status"] == "implemented_research_only"
    assert adapters["dexscreener_public_pool_context"]["path"] == "scripts/spot_radar_dex_research_v2.py"
    assert adapters["goplus_public_contract_risk"]["auth_required"] is False
    assert adapters["shared_point_in_time_ohlcv_replay"]["status"] == "implemented_research_primitive"
    assert adapters["shared_point_in_time_ohlcv_replay"]["limitations"]


def test_architecture_status_keeps_live_and_paid_data_disabled():
    cfg = json.loads((ROOT / "config" / "early_radar_rules.json").read_text())
    status = cfg["research_architecture_v2"]["implementation_status"]
    assert status["live_scanner_integration"] == "not_integrated"
    assert status["onchain_social_tokenomics_fundamentals"] == "deferred_data_source_validation"



def test_goplus_contract_risk_adapter_is_public_and_fails_closed():
    cfg = json.loads((ROOT / "config" / "spot_radar_feature_contracts_v2.json").read_text())
    adapter = next(item for item in cfg["data_adapters"] if item["id"] == "goplus_public_contract_risk")
    assert adapter["auth_required"] is False
    assert "provider_flags_are_not_a_safety_guarantee" in adapter["limitations"]


def test_legacy_workflows_are_manual_only_or_gate_telegram_from_scheduled_runs():
    live = (ROOT / ".github" / "workflows" / "spot-early-radar-live.yml").read_text()
    performance = (ROOT / ".github" / "workflows" / "spot-early-radar-performance.yml").read_text()
    assert "workflow_dispatch:" in live
    assert (
        "Paused on user request" in live
        or "if: github.event_name == 'workflow_dispatch'" in live
    )
    if "  schedule:" in live:
        assert "if: github.event_name == 'workflow_dispatch'" in live
    assert "workflow_dispatch:" in performance
    assert "telegram_notify.py" not in performance
