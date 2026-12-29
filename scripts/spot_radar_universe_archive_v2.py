"""Point-in-time exchange universe snapshot archive (manual, public API only).

Snapshots establish membership only at observed collection times. Missing a
symbol from a later response is not, by itself, proof of delisting.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _spot_permission(symbol: dict) -> bool | None:
    explicit = symbol.get("isSpotTradingAllowed")
    if isinstance(explicit, bool):
        return explicit
    permissions = symbol.get("permissions")
    if isinstance(permissions, list):
        return "SPOT" in permissions
    permission_sets = symbol.get("permissionSets")
    if isinstance(permission_sets, list):
        return any("SPOT" in group for group in permission_sets if isinstance(group, list))
    return None


def normalize_exchange_info(payload: dict, venue: str, observed_at_ms: int) -> dict:
    records = []
    for item in payload.get("symbols", []):
        market_id = item.get("symbol")
        base = item.get("baseAsset")
        quote = item.get("quoteAsset")
        if not market_id or not base or not quote:
            continue
        records.append({
            "venue": venue.lower(),
            "market_id": str(market_id),
            "base_asset": str(base),
            "quote_asset": str(quote),
            "status": item.get("status"),
            "spot_eligible": _spot_permission(item),
            "is_spot_trading_allowed": item.get("isSpotTradingAllowed"),
            "onboard_date_ms": item.get("onboardDate"),
            "permission_sets": item.get("permissionSets"),
            "observed_at_ms": int(observed_at_ms),
            "identity": f"{venue.lower()}:{market_id}",
        })
    records.sort(key=lambda x: x["market_id"])
    return {
        "schema_version": "1.0.0",
        "venue": venue.lower(),
        "source": "binance_spot_exchangeInfo",
        "observed_at_ms": int(observed_at_ms),
        "observed_at_utc": datetime.fromtimestamp(observed_at_ms / 1000, tz=timezone.utc).isoformat(),
        "symbol_count": len(records),
        "spot_eligible_count": sum(x["spot_eligible"] is True for x in records),
        "unknown_spot_permission_count": sum(x["spot_eligible"] is None for x in records),
        "symbols": records,
        "limitations": [
            "This is a snapshot of the exchange response at observed_at_ms.",
            "A symbol absent from a later snapshot is not automatically classified as delisted.",
            "onboard_date_ms is retained only if supplied by the venue; no date is inferred.",
        ],
    }


def compare_snapshots(previous: dict | None, current: dict) -> list[dict]:
    if previous is None:
        return []
    old = {x["identity"]: x for x in previous.get("symbols", [])}
    new = {x["identity"]: x for x in current.get("symbols", [])}
    observed = int(current["observed_at_ms"])
    events = []
    for identity, item in new.items():
        if identity not in old:
            events.append({
                "event_type": "first_seen_in_snapshot_archive",
                "identity": identity,
                "venue": item["venue"],
                "market_id": item["market_id"],
                "observed_at_ms": observed,
                "effective_at_ms": None,
                "status": item.get("status"),
                "delisting_confirmed": False,
                "source": current.get("source"),
            })
            continue
        before = old[identity]
        if before.get("status") != item.get("status"):
            events.append({
                "event_type": "exchange_status_change_observed",
                "identity": identity,
                "venue": item["venue"],
                "market_id": item["market_id"],
                "observed_at_ms": observed,
                "effective_at_ms": None,
                "old_status": before.get("status"),
                "new_status": item.get("status"),
                "delisting_confirmed": False,
                "source": current.get("source"),
            })
    for identity, item in old.items():
        if identity not in new:
            events.append({
                "event_type": "absent_from_latest_exchangeinfo",
                "identity": identity,
                "venue": item["venue"],
                "market_id": item["market_id"],
                "observed_at_ms": observed,
                "effective_at_ms": None,
                "delisting_confirmed": False,
                "interpretation": "absence_only_not_proof_of_delisting",
                "source": current.get("source"),
            })
    return events


def resolve_membership(snapshots: list[dict], identity: str, as_of_ms: int) -> dict:
    eligible = [s for s in snapshots if int(s.get("observed_at_ms", 0)) <= int(as_of_ms)]
    if not eligible:
        return {"status": "unknown", "reason": "no_snapshot_at_or_before_as_of"}
    latest = max(eligible, key=lambda s: int(s["observed_at_ms"]))
    item = next((x for x in latest.get("symbols", []) if x.get("identity") == identity), None)
    if item is None:
        return {
            "status": "unknown",
            "reason": "identity_absent_from_latest_snapshot_not_confirmed_delisted",
            "snapshot_as_of_ms": int(latest["observed_at_ms"]),
        }
    if item.get("spot_eligible") is not True:
        return {
            "status": "unknown",
            "reason": "spot_eligibility_not_verified",
            "snapshot_as_of_ms": int(latest["observed_at_ms"]),
        }
    return {
        "status": "member" if item.get("status") == "TRADING" else "not_trading",
        "exchange_status": item.get("status"),
        "snapshot_as_of_ms": int(latest["observed_at_ms"]),
    }


def validate_official_lifecycle_event(event: dict) -> dict:
    required = ("venue", "market_id", "event_type", "published_at_ms", "effective_at_ms", "observed_at_ms", "source_url", "evidence")
    missing = [key for key in required if event.get(key) in (None, "")]
    if missing:
        raise ValueError(f"lifecycle event missing required fields: {missing}")
    if event["event_type"] not in {"official_listing_announcement", "official_delisting_announcement"}:
        raise ValueError("unsupported lifecycle event type")
    if not str(event["source_url"]).startswith("https://"):
        raise ValueError("source_url must be HTTPS")
    for key in ("published_at_ms", "effective_at_ms", "observed_at_ms"):
        event[key] = int(event[key])
        if event[key] < 0:
            raise ValueError(f"{key} must be nonnegative")
    if event["observed_at_ms"] < event["published_at_ms"]:
        raise ValueError("observed_at_ms cannot precede publication")
    result = dict(event)
    result["venue"] = str(result["venue"]).lower()
    result["market_id"] = str(result["market_id"])
    result["identity"] = f"{result['venue']}:{result['market_id']}"
    result["source_class"] = "user_supplied_official_announcement_requires_review"
    result["verified"] = False
    return result


def fetch_binance_exchange_info() -> dict:
    request = urllib.request.Request(
        "https://api.binance.com/api/v3/exchangeInfo",
        headers={"User-Agent": "SpotRadarResearch/2.0"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Archive a public exchangeInfo universe snapshot")
    parser.add_argument("--archive-dir", default="data/spot_radar_v2_universe")
    parser.add_argument("--observed-at-ms", type=int, default=None)
    args = parser.parse_args()
    observed = int(args.observed_at_ms if args.observed_at_ms is not None else time.time() * 1000)
    current = normalize_exchange_info(fetch_binance_exchange_info(), "binance", observed)
    folder = Path(__file__).resolve().parents[1] / args.archive_dir
    folder.mkdir(parents=True, exist_ok=True)
    snapshots_path = folder / "exchange_info_snapshots.jsonl"
    previous = None
    if snapshots_path.exists():
        lines = [line for line in snapshots_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            previous = json.loads(lines[-1])
    append_jsonl(snapshots_path, current)
    changes = compare_snapshots(previous, current)
    changes_path = folder / "observed_lifecycle_changes.jsonl"
    for event in changes:
        append_jsonl(changes_path, event)
    stamp = datetime.fromtimestamp(observed / 1000, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (folder / f"snapshot_{stamp}.json").write_text(json.dumps(current, indent=2), encoding="utf-8")
    print(json.dumps({
        "snapshot_path": str(snapshots_path),
        "symbol_count": current["symbol_count"],
        "spot_eligible_count": current["spot_eligible_count"],
        "unknown_spot_permission_count": current["unknown_spot_permission_count"],
        "observed_lifecycle_changes": len(changes),
        "delistings_confirmed": 0,
        "warning": "Run manually over time; snapshots do not backfill prior history or prove delisting.",
    }, indent=2))


if __name__ == "__main__":
    main()
