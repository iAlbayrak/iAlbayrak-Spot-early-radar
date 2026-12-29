"""Offline shadow comparator for normalized legacy and v2 decision snapshots.

Reads two JSONL exports and performs an exact symbol/timeframe/decision-time
join. It has no scanner, alert, Telegram, scheduler, broker or network side
effects. It compares candidate decisions, never treats unlike scores as equal,
and cannot establish predictive accuracy without forward outcomes.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


KEY_FIELDS = ("symbol", "timeframe", "decision_time_ms")


def _load_jsonl(path: str | Path, source_name: str) -> tuple[dict, dict]:
    records = {}
    audit = {"source": source_name, "rows_read": 0, "invalid_rows": [], "duplicate_keys": []}
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            audit["rows_read"] += 1
            try:
                row = json.loads(line)
                missing = [key for key in KEY_FIELDS if row.get(key) in (None, "")]
                if missing:
                    raise ValueError(f"missing join fields: {missing}")
                row["decision_time_ms"] = int(row["decision_time_ms"])
                key = (str(row["symbol"]), str(row["timeframe"]), row["decision_time_ms"])
                if key in records:
                    audit["duplicate_keys"].append({"line": line_number, "key": list(key)})
                    continue
                records[key] = row
            except Exception as exc:
                audit["invalid_rows"].append({"line": line_number, "error": str(exc)})
    return records, audit


def compare_snapshots(legacy_records: dict, v2_records: dict, legacy_audit: dict | None = None, v2_audit: dict | None = None) -> dict:
    legacy_keys, v2_keys = set(legacy_records), set(v2_records)
    matched = sorted(legacy_keys & v2_keys)
    legacy_only = sorted(legacy_keys - v2_keys)
    v2_only = sorted(v2_keys - legacy_keys)
    rows = []
    counts = Counter()
    for key in matched:
        legacy = legacy_records[key]
        v2 = v2_records[key]
        legacy_candidate = bool(legacy.get("legacy_candidate", False))
        v2_candidate = bool((v2.get("discovery") or {}).get("has_research_candidate", v2.get("v2_candidate", False)))
        if legacy_candidate and v2_candidate:
            outcome = "both_candidate"
        elif legacy_candidate:
            outcome = "legacy_only_candidate"
        elif v2_candidate:
            outcome = "v2_only_candidate"
        else:
            outcome = "neither_candidate"
        counts[outcome] += 1
        rows.append({
            "symbol": key[0],
            "timeframe": key[1],
            "decision_time_ms": key[2],
            "legacy_candidate": legacy_candidate,
            "legacy_tier": legacy.get("legacy_tier"),
            "legacy_score": legacy.get("legacy_score"),
            "v2_candidate": v2_candidate,
            "v2_candidate_engines": (v2.get("discovery") or {}).get("candidate_engines", v2.get("candidate_engines", [])),
            "comparison": outcome,
            "legacy_score_and_v2_score_comparable": False,
        })
    return {
        "mode": "offline_shadow_comparison_only_no_side_effects",
        "join_key": list(KEY_FIELDS),
        "legacy_record_count": len(legacy_records),
        "v2_record_count": len(v2_records),
        "matched_decisions": len(matched),
        "legacy_only_decisions": [list(key) for key in legacy_only],
        "v2_only_decisions": [list(key) for key in v2_only],
        "decision_comparison_counts": dict(counts),
        "agreement_rate": (
            (counts["both_candidate"] + counts["neither_candidate"]) / len(matched)
            if matched else None
        ),
        "legacy_input_audit": legacy_audit or {},
        "v2_input_audit": v2_audit or {},
        "comparisons": rows,
        "interpretation_limits": [
            "Agreement is descriptive only; neither system is assumed correct.",
            "Legacy and v2 score scales are not comparable and are never averaged.",
            "Unmatched timestamps are reported, not nearest-time joined.",
            "This is not a live shadow deployment and does not send alerts.",
            "Predictive quality requires forward outcomes and an untouched point-in-time test set.",
        ],
    }


def run_comparison(legacy_path: str | Path, v2_path: str | Path) -> dict:
    legacy, legacy_audit = _load_jsonl(legacy_path, "legacy")
    v2, v2_audit = _load_jsonl(v2_path, "v2")
    return compare_snapshots(legacy, v2, legacy_audit, v2_audit)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare normalized legacy and v2 Spot Radar decisions offline")
    parser.add_argument("--legacy-jsonl", required=True)
    parser.add_argument("--v2-jsonl", required=True)
    parser.add_argument("--output", default="reports/spot_radar_v2_shadow_comparison.json")
    args = parser.parse_args()
    result = run_comparison(args.legacy_jsonl, args.v2_jsonl)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "matched_decisions": result["matched_decisions"],
        "legacy_only_decisions": len(result["legacy_only_decisions"]),
        "v2_only_decisions": len(result["v2_only_decisions"]),
        "agreement_rate": result["agreement_rate"],
    }, indent=2))


if __name__ == "__main__":
    main()
