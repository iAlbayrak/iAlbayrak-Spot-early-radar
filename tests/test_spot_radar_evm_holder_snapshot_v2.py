import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_evm_holder_snapshot_v2",
    ROOT / "scripts" / "spot_radar_evm_holder_snapshot_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def topic(address):
    return "0x" + address.lower().removeprefix("0x").rjust(64, "0")


def transfer(block, log_index, sender, receiver, amount, tx="0xabc"):
    return {
        "blockNumber": hex(block),
        "transactionIndex": "0x0",
        "logIndex": hex(log_index),
        "transactionHash": tx,
        "topics": [MODULE.TRANSFER_TOPIC, topic(sender), topic(receiver)],
        "data": hex(amount),
    }


def test_transfer_replay_reconstructs_mint_transfer_and_burn():
    a = "0x" + "1" * 40
    b = "0x" + "2" * 40
    logs = [
        transfer(1, 0, MODULE.ZERO_ADDRESS, a, 100),
        transfer(2, 0, a, b, 40, "0xdef"),
        transfer(3, 0, b, MODULE.ZERO_ADDRESS, 10, "0xghi"),
    ]
    balances = MODULE.replay_holder_balances(logs)
    assert balances == {a: 60, b: 30}


def test_incomplete_history_is_rejected_not_silently_clamped():
    a = "0x" + "1" * 40
    b = "0x" + "2" * 40
    with pytest.raises(ValueError, match="incomplete"):
        MODULE.replay_holder_balances([transfer(10, 0, a, b, 5)])


def test_duplicate_log_is_deduplicated():
    a = "0x" + "1" * 40
    logs = [transfer(1, 0, MODULE.ZERO_ADDRESS, a, 100)]
    assert MODULE.replay_holder_balances(logs + logs) == {a: 100}


def test_concentration_metrics_are_computed_from_positive_balances():
    metrics = MODULE.concentration_metrics({"a": 90, "b": 10, "c": 0})
    assert metrics["holder_count"] == 2
    assert metrics["top10_share"] == pytest.approx(1)
    assert metrics["hhi"] == pytest.approx(0.82)


def test_rpc_collector_chunks_and_preserves_contract_filter():
    calls = []
    def fake(method, params, request_id):
        calls.append(params[0])
        return []
    logs, audit = MODULE.collect_transfer_logs(
        "https://rpc.example", "0x" + "a" * 40, 1, 5, chunk_size=2, call=fake
    )
    assert logs == []
    assert len(calls) == 3
    assert calls[0]["fromBlock"] == "0x1"
    assert calls[-1]["toBlock"] == "0x5"
    assert audit["complete"] is True


def test_rpc_requires_https_and_exact_contract():
    with pytest.raises(ValueError):
        MODULE.collect_transfer_logs("http://rpc.example", "0x" + "a" * 40, 1, 2)
    with pytest.raises(ValueError):
        MODULE.collect_transfer_logs("https://rpc.example", "0x123", 1, 2)


def test_snapshot_requires_total_supply_reconciliation():
    a = "0x" + "1" * 40
    logs = [transfer(1, 0, MODULE.ZERO_ADDRESS, a, 100)]
    config = {
        "chain_id": 1,
        "asset_identity": "chain:1:contract:0x" + "a" * 40,
        "contract_address": "0x" + "a" * 40,
        "deployment_block": 1,
    }
    snapshot = MODULE.build_snapshot(config, logs, 10, 1000, 2000, 100)
    assert snapshot["supply_reconciliation"]["status"] == "matched"
    with pytest.raises(ValueError, match="supply mismatch"):
        MODULE.build_snapshot(config, logs, 10, 1000, 2000, 101)
