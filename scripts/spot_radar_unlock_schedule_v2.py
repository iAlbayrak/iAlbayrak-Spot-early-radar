"""Point-in-time token unlock schedule and float assessment.

This module accepts reviewed official schedule records and separately observed
historical float snapshots. It never guesses unlocks from current supply or
uses a float snapshot observed after the decision time.
"""
from __future__ import annotations

import argparse
import json
import urllib.parse
from pathlib import Path


def validate_unlock_record(record: dict) -> dict:
    required = (
        "asset_identity", "chain_id", "contract_address", "event_id",
        "effective_at_ms", "published_at_ms", "observed_at_ms",
        "amount_raw", "recipient_type", "source_url", "source_domain",
        "schedule_version",
    )
    missing = [key for key in required if record.get(key) in (None, "")]
    if missing:
        raise ValueError(f"unlock record missing fields: {missing}")
    if ":" not in str(record["asset_identity"]):
        raise ValueError("asset_identity must be canonical, not ticker-only")
    parsed_source = urllib.parse.urlparse(str(record["source_url"]))
    if parsed_source.scheme != "https" or not parsed_source.hostname:
        raise ValueError("source_url must use HTTPS")
    if parsed_source.hostname.lower() != str(record["source_domain"]).lower():
        raise ValueError("source_domain must match the HTTPS source URL host")
    contract = str(record["contract_address"]).lower()
    if len(contract) != 42 or not contract.startswith("0x"):
        raise ValueError("contract_address must be an exact EVM address")
    if int(record["amount_raw"]) <= 0:
        raise ValueError("amount_raw must be positive")
    for key in ("effective_at_ms", "published_at_ms", "observed_at_ms", "amount_raw", "chain_id"):
        record[key] = int(record[key])
        if record[key] < 0:
            raise ValueError(f"{key} must be nonnegative")
    if record["observed_at_ms"] < record["published_at_ms"]:
        raise ValueError("observed_at_ms cannot precede published_at_ms")
    result = dict(record)
    result["contract_address"] = str(result["contract_address"]).lower()
    expected_identity = f"chain:{int(result['chain_id'])}:contract:{result['contract_address']}"
    if str(result["asset_identity"]).lower() != expected_identity:
        raise ValueError("asset_identity must match chain_id and contract_address")
    result["source_domain"] = str(result["source_domain"]).lower()
    result["verified"] = False
    result["review_status"] = "pending_official_source_and_schedule_review"
    return result


def validate_float_snapshot(snapshot: dict) -> dict:
    required = ("asset_identity", "snapshot_at_ms", "observed_at_ms", "circulating_supply_raw", "source_url", "methodology")
    missing = [key for key in required if snapshot.get(key) in (None, "")]
    if missing:
        raise ValueError(f"float snapshot missing fields: {missing}")
    if ":" not in str(snapshot["asset_identity"]):
        raise ValueError("float asset identity must be canonical")
    if not str(snapshot["source_url"]).startswith("https://"):
        raise ValueError("float source URL must use HTTPS")
    snapshot["snapshot_at_ms"] = int(snapshot["snapshot_at_ms"])
    snapshot["observed_at_ms"] = int(snapshot["observed_at_ms"])
    snapshot["circulating_supply_raw"] = int(snapshot["circulating_supply_raw"])
    if snapshot["circulating_supply_raw"] <= 0:
        raise ValueError("circulating supply must be positive")
    if snapshot["observed_at_ms"] < snapshot["snapshot_at_ms"]:
        raise ValueError("float observed time cannot precede snapshot time")
    result = dict(snapshot)
    result["verified"] = False
    result["review_status"] = "pending_float_methodology_review"
    return result


def assess_unlock_asof(record: dict, float_snapshots: list[dict], decision_time_ms: int) -> dict:
    decision_time_ms = int(decision_time_ms)
    if int(record["effective_at_ms"]) <= decision_time_ms:
        return {
            "status": "event_already_effective",
            "reason": "unlock_effective_time_is_not_after_decision",
            "unlock_pct_float": None,
        }
    if int(record["published_at_ms"]) > decision_time_ms or int(record["observed_at_ms"]) > decision_time_ms:
        return {
            "status": "not_available_at_decision",
            "reason": "announcement_published_or_observed_after_decision",
            "unlock_pct_float": None,
        }
    eligible = [
        item for item in float_snapshots
        if item.get("asset_identity") == record.get("asset_identity")
        and int(item.get("snapshot_at_ms", 0)) <= decision_time_ms
        and int(item.get("observed_at_ms", 0)) <= decision_time_ms
        and int(item.get("circulating_supply_raw", 0)) > 0
    ]
    if not eligible:
        return {
            "status": "unknown_missing_point_in_time_float",
            "reason": "no_same_asset_float_snapshot_observed_by_decision",
            "unlock_pct_float": None,
        }
    snapshot = max(eligible, key=lambda x: int(x["snapshot_at_ms"]))
    amount = int(record["amount_raw"])
    float_supply = int(snapshot["circulating_supply_raw"])
    return {
        "status": "available_unverified_source_review_pending",
        "unlock_pct_float": amount / float_supply * 100.0,
        "unlock_amount_raw": str(amount),
        "float_supply_raw": str(float_supply),
        "float_snapshot_at_ms": int(snapshot["snapshot_at_ms"]),
        "float_observed_at_ms": int(snapshot["observed_at_ms"]),
        "decision_time_ms": decision_time_ms,
        "source_verified": bool(record.get("verified")) and bool(snapshot.get("verified")),
        "recipient_type": record["recipient_type"],
        "schedule_version": record["schedule_version"],
    }


def merge_schedule_revisions(records: list[dict]) -> list[dict]:
    ordered = sorted(records, key=lambda x: (x["event_id"], x["published_at_ms"], x["observed_at_ms"]))
    latest = {}
    for record in ordered:
        key = (record["asset_identity"], record["event_id"])
        previous = latest.get(key)
        if previous is None or (
            int(record["published_at_ms"]), int(record["observed_at_ms"])
        ) >= (
            int(previous["published_at_ms"]), int(previous["observed_at_ms"])
        ):
            latest[key] = record
    return sorted(latest.values(), key=lambda x: (x["asset_identity"], x["effective_at_ms"]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Assess reviewed token unlock schedules against PIT float snapshots")
    parser.add_argument("--records", required=True, help="JSON file with unlock_records and float_snapshots arrays")
    parser.add_argument("--decision-time-ms", required=True, type=int)
    parser.add_argument("--output", default="reports/spot_radar_v2_unlock_assessment.json")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    payload = json.loads((root / args.records).read_text(encoding="utf-8"))
    records = [validate_unlock_record(x) for x in payload.get("unlock_records", [])]
    floats = [validate_float_snapshot(x) for x in payload.get("float_snapshots", [])]
    records = merge_schedule_revisions(records)
    results = [{
        "event": event,
        "assessment": assess_unlock_asof(event, floats, args.decision_time_ms),
    } for event in records]
    output = root / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "mode": "research_only_no_order_execution",
        "decision_time_ms": args.decision_time_ms,
        "results": results,
        "limitations": [
            "Input records require manual official-source verification.",
            "No universal unlock feed or historical float provider is preconfigured.",
            "No amount is converted to USD or daily-volume percentage without point-in-time price/volume inputs.",
        ],
    }, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "events": len(results)}, indent=2))


if __name__ == "__main__":
    main()
