"""Reconstruct standard ERC-20 holder balances from public EVM Transfer logs.

Requires an explicitly configured public JSON-RPC endpoint, chain ID, token
contract and deployment block. Full Transfer history from deployment is
required; incomplete history is rejected when it creates negative balances.
This does not label whales/exchanges, support rebasing/non-standard tokens, or
create a historical point-in-time feed before snapshots are collected.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from typing import Callable

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


def _topic_address(topic: str) -> str:
    value = topic.lower().removeprefix("0x")
    if len(value) != 64:
        raise ValueError("invalid indexed address topic")
    return "0x" + value[-40:]


def decode_transfer_log(log: dict) -> dict:
    topics = log.get("topics") or []
    if len(topics) < 3 or topics[0].lower() != TRANSFER_TOPIC:
        raise ValueError("not a standard ERC-20 Transfer log")
    return {
        "block_number": int(log["blockNumber"], 16),
        "transaction_index": int(log.get("transactionIndex", "0x0"), 16),
        "log_index": int(log.get("logIndex", "0x0"), 16),
        "transaction_hash": log.get("transactionHash"),
        "from": _topic_address(topics[1]),
        "to": _topic_address(topics[2]),
        "value_raw": int(log.get("data", "0x0"), 16),
    }


def replay_holder_balances(logs: list[dict]) -> dict[str, int]:
    decoded = [decode_transfer_log(item) for item in logs]
    decoded.sort(key=lambda x: (x["block_number"], x["transaction_index"], x["log_index"]))
    seen = set()
    balances: dict[str, int] = {}
    for event in decoded:
        dedupe = (event["transaction_hash"], event["log_index"])
        if dedupe in seen:
            continue
        seen.add(dedupe)
        amount = event["value_raw"]
        if amount < 0:
            raise ValueError("negative transfer amount")
        sender, receiver = event["from"], event["to"]
        if sender != ZERO_ADDRESS:
            current = balances.get(sender, 0)
            if current < amount:
                raise ValueError(
                    f"negative balance for {sender}; deployment history is incomplete or token is non-standard"
                )
            balances[sender] = current - amount
        if receiver != ZERO_ADDRESS:
            balances[receiver] = balances.get(receiver, 0) + amount
    return {address: value for address, value in balances.items() if value > 0}


def concentration_metrics(balances: dict[str, int]) -> dict:
    positive = sorted((value for value in balances.values() if value > 0), reverse=True)
    total = sum(positive)
    if total <= 0:
        return {
            "status": "unknown",
            "reason": "no_positive_holder_balances",
            "holder_count": 0,
            "top10_share": None,
            "hhi": None,
        }
    shares = [value / total for value in positive]
    return {
        "status": "available",
        "holder_count": len(positive),
        "total_supply_raw_reconstructed": str(total),
        "top1_share": sum(shares[:1]),
        "top10_share": sum(shares[:10]),
        "top50_share": sum(shares[:50]),
        "hhi": sum(share * share for share in shares),
    }


def rpc_call(rpc_url: str, method: str, params: list, request_id: int = 1, opener=None):
    payload = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode()
    request = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "SpotRadarResearch/2.0"},
    )
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
    if result.get("error"):
        raise RuntimeError(f"RPC {method} error: {result['error']}")
    if "result" not in result:
        raise RuntimeError(f"RPC {method} response missing result")
    return result["result"]


def collect_transfer_logs(
    rpc_url: str,
    contract: str,
    start_block: int,
    end_block: int,
    chunk_size: int = 1000,
    call: Callable | None = None,
) -> tuple[list[dict], dict]:
    if not rpc_url.startswith("https://"):
        raise ValueError("public RPC URL must use HTTPS")
    contract = contract.lower()
    if len(contract) != 42 or not contract.startswith("0x"):
        raise ValueError("contract must be an exact 20-byte EVM address")
    if start_block < 0 or end_block < start_block or chunk_size < 1:
        raise ValueError("invalid block range or chunk size")
    rpc = call or (lambda method, params, request_id=1: rpc_call(rpc_url, method, params, request_id))
    all_logs = []
    errors = []
    chunks = 0
    for first in range(start_block, end_block + 1, chunk_size):
        last = min(end_block, first + chunk_size - 1)
        try:
            rows = rpc("eth_getLogs", [{
                "fromBlock": hex(first),
                "toBlock": hex(last),
                "address": contract,
                "topics": [TRANSFER_TOPIC],
            }], chunks + 1)
            if not isinstance(rows, list):
                raise RuntimeError("eth_getLogs did not return a list")
            all_logs.extend(rows)
        except Exception as exc:
            errors.append({"from_block": first, "to_block": last, "error": str(exc)})
            break
        chunks += 1
    return all_logs, {
        "chunks_requested": chunks,
        "error_count": len(errors),
        "errors": errors,
        "requested_start_block": start_block,
        "requested_end_block": end_block,
        "complete": not errors,
    }


def fetch_total_supply(rpc_url: str, contract: str, block_number: int) -> int:
    result = rpc_call(rpc_url, "eth_call", [{"to": contract, "data": "0x18160ddd"}, hex(int(block_number))])
    if not isinstance(result, str) or not result.startswith("0x"):
        raise RuntimeError("totalSupply eth_call returned an invalid result")
    return int(result, 16)


def build_snapshot(config: dict, logs: list[dict], block_number: int, block_timestamp_ms: int, observed_at_ms: int, total_supply_raw: int) -> dict:
    balances = replay_holder_balances(logs)
    reconstructed_supply = sum(balances.values())
    if reconstructed_supply != int(total_supply_raw):
        raise ValueError(f"Transfer replay supply mismatch reconstructed={reconstructed_supply} onchain={total_supply_raw}; incomplete history or unsupported token mechanics")
    return {
        "schema_version": "1.0.0",
        "source": "public_evm_json_rpc_transfer_logs",
        "chain_id": int(config["chain_id"]),
        "asset_identity": config["asset_identity"],
        "contract_address": config["contract_address"].lower(),
        "deployment_block": int(config["deployment_block"]),
        "snapshot_block": int(block_number),
        "snapshot_block_time_ms": int(block_timestamp_ms),
        "observed_at_ms": int(observed_at_ms),
        "methodology_version": "erc20_transfer_replay_v1",
        "metrics": concentration_metrics(balances),
        "supply_reconciliation": {
            "status": "matched",
            "reconstructed_supply_raw": str(reconstructed_supply),
            "onchain_total_supply_raw": str(int(total_supply_raw)),
        },
        "holder_addresses": [
            {"address": address, "balance_raw": str(value)}
            for address, value in sorted(balances.items(), key=lambda x: x[1], reverse=True)[:100]
        ],
        "limitations": [
            "Valid only for standard ERC-20 Transfer semantics and complete history from deployment.",
            "Rebasing, reflection, fee, proxy migration and non-standard token mechanics require independent validation.",
            "Addresses are not labeled; no whale or exchange attribution is made.",
            "Raw units are retained; token decimals must be separately verified before displaying human units.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconstruct EVM ERC-20 holder concentration from public logs")
    parser.add_argument("--config", required=True, help="JSON with rpc_url, chain_id, asset_identity, contract_address, deployment_block")
    parser.add_argument("--end-block", type=int, required=True)
    parser.add_argument("--chunk-size", type=int, default=1000)
    parser.add_argument("--output", default="data/spot_radar_v2_onchain/holder_snapshots.jsonl")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / args.config).read_text(encoding="utf-8"))
    logs, audit = collect_transfer_logs(
        config["rpc_url"], config["contract_address"], int(config["deployment_block"]),
        args.end_block, args.chunk_size,
    )
    if not audit["complete"]:
        raise RuntimeError(f"incomplete transfer history; snapshot refused: {audit['errors']}")
    block = rpc_call(config["rpc_url"], "eth_getBlockByNumber", [hex(args.end_block), False])
    if not block:
        raise RuntimeError("snapshot block not found")
    total_supply = fetch_total_supply(config["rpc_url"], config["contract_address"], args.end_block)
    snapshot = build_snapshot(
        config, logs, args.end_block, int(block["timestamp"], 16) * 1000, int(time.time() * 1000), total_supply
    )
    snapshot["collection_audit"] = audit
    output = root / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(snapshot, separators=(",", ":")) + "\n")
    print(json.dumps({
        "output": str(output),
        "snapshot_block": args.end_block,
        "holder_metrics": snapshot["metrics"],
        "complete_transfer_history": audit["complete"],
    }, indent=2))


if __name__ == "__main__":
    main()
