import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_dex_research_v2", ROOT / "scripts" / "spot_radar_dex_research_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_combined_dex_collector_isolates_pool_and_security_provider_failures(monkeypatch):
    monkeypatch.setattr(MODULE, "fetch_token_pairs", lambda *args: [])
    monkeypatch.setattr(MODULE, "summarize_token_pools", lambda *args: {"status": "unknown"})
    monkeypatch.setattr(MODULE, "fetch_contract_security", lambda *args: {
        "status": "flags_available", "flags": {"is_honeypot": False}
    })
    result = MODULE.collect_dex_research_context("ethereum", "0x" + "a" * 40)
    assert result["pool_context"]["status"] == "unknown"
    assert result["contract_security"]["status"] == "flags_available"
    assert result["universe"] == "dex_separate_from_cex_spot"


def test_combined_dex_collector_does_not_fail_all_if_security_endpoint_errors(monkeypatch):
    monkeypatch.setattr(MODULE, "fetch_token_pairs", lambda *args: [{"pair": "sample"}])
    monkeypatch.setattr(MODULE, "summarize_token_pools", lambda *args: {"status": "available"})
    def fail(*args):
        raise TimeoutError()
    monkeypatch.setattr(MODULE, "fetch_contract_security", fail)
    result = MODULE.collect_dex_research_context("ethereum", "0x" + "a" * 40)
    assert result["pool_context"]["status"] == "available"
    assert result["contract_security"]["status"] == "unknown"
