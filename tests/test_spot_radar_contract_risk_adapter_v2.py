import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_contract_risk_adapter_v2",
    ROOT / "scripts" / "spot_radar_contract_risk_adapter_v2.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

ADDRESS = "0x" + "a" * 40


def test_goplus_security_flags_are_normalized_without_safe_label():
    # Patch the network boundary; this test does not call the public API.
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            import json
            return json.dumps({
                "code": "1", "message": "OK",
                "result": {ADDRESS: {
                    "is_honeypot": "0", "is_open_source": "1",
                    "is_proxy": "0", "buy_tax": "0.01", "sell_tax": "0.02",
                }}
            }).encode()

    original = MODULE.urlopen
    MODULE.urlopen = lambda *args, **kwargs: Response()
    try:
        result = MODULE.fetch_contract_security("ethereum", ADDRESS)
    finally:
        MODULE.urlopen = original
    assert result["status"] == "flags_available"
    assert result["flags"]["is_honeypot"] is False
    assert result["flags"]["is_open_source"] is True
    assert result["flags"]["is_proxy"] is False
    assert result["interpretation"] == "risk_flags_only_not_a_safety_guarantee"


def test_goplus_unsupported_chain_remains_unknown():
    result = MODULE.fetch_contract_security("solana", ADDRESS)
    assert result["status"] == "unknown"
    assert result["reason"] == "chain_not_supported_by_configured_goplus_mapping"


def test_goplus_rejects_invalid_contract_address():
    import pytest
    with pytest.raises(ValueError):
        MODULE.fetch_contract_security("ethereum", "ticker-only")
