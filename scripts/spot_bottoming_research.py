"""Unified research-only bottoming and early-accumulation classification.

Consumes the scanner's point-in-time CSV output. It does not fetch data, place
orders, change Telegram eligibility, or modify live alert state.
"""
from __future__ import annotations

import ast
import csv
import json
import math
from pathlib import Path
from typing import Any


def _number(row: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip().startswith("{"):
            try:
                value = ast.literal_eval(value)
            except (ValueError, SyntaxError):
                pass
        if isinstance(value, dict):
            for nested in ("1d", "4h", "30d", "60d", "90d"):
                try:
                    result = float(value.get(nested))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(result):
                    return result
        try:
            result = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(result):
            return result
    return None


def _truth(row: dict[str, Any], *keys: str) -> bool:
    for key in keys:
        value = row.get(key)
        if isinstance(value, bool):
            if value:
                return True
        elif str(value).strip().lower() in {"1", "true", "yes", "y"}:
            return True
    return False


def _list_text(value: Any) -> str:
    if isinstance(value, (list, tuple, set)):
        return " ".join(str(item) for item in value).lower()
    return str(value or "").lower()


def classify_research_row(row: dict[str, Any]) -> dict[str, Any]:
    """Build independent, explainable research evidence from closed-candle fields."""
    quality = str(row.get("quality_class") or "unknown").strip().lower()
    trend_4h = str(row.get("trend_4h") or "unknown").lower()
    trend_1d = str(row.get("trend_1d") or "unknown").lower()
    trend_1w = str(row.get("trend_1w") or "unknown").lower()
    rel = _number(row, "relative_strength_vs_btc_pct_points", "relative_strength_vs_btc")
    vol = _number(row, "relative_volume_20h", "volume_anomaly_ratio_vs_prior_20h")
    ret1 = _number(row, "return_1h_pct")
    ret4 = _number(row, "return_4h_pct")
    base_duration = _number(row, "base_duration_hours") or 0.0
    base_depth = _number(row, "base_depth_pct")
    risk_flags = _list_text(row.get("risk_flags"))

    base_contraction = bool(
        _truth(row, "spot_daily_base_compression", "range_compression_watch")
        or base_duration >= 72
    )
    structure_labels = " ".join([
        _list_text(row.get("inverse_head_shoulders_state")),
        _list_text(row.get("inverse_head_shoulders_state_1d")),
        _list_text(row.get("candlestick_patterns")),
    ])
    price_structure = bool(
        _truth(row, "spot_double_bottom_candidate", "rising_lows")
        or _truth(row, "spot_bottoming_candidate")
        or "inverse_head_shoulders" in structure_labels
    )
    accumulation_flow = bool(
        _truth(row, "obv_accumulation_watch")
        or (
            vol is not None and vol >= 1.2
            and ret1 is not None and -1.0 <= ret1 <= 2.0
        )
    )
    market_resilience = bool(rel is not None and rel >= 0.0)
    btc_bearish_resilience = bool(
        rel is not None and rel >= -1.5
        and "btc_daily_bearish_context" in risk_flags
    )
    market_resilience = market_resilience or btc_bearish_resilience

    # Correlated swing lows, double bottoms and inverse H&S belong to one
    # price-structure family; they must not inflate independent evidence.
    families = {
        "base_contraction": base_contraction,
        "price_structure": price_structure,
        "accumulation_flow": accumulation_flow,
        "market_resilience": market_resilience,
    }
    independent_count = sum(families.values())
    extended = bool(
        _truth(row, "extended_move")
        or (ret1 is not None and abs(ret1) >= 7.0)
        or (ret4 is not None and ret4 >= 18.0)
    )
    broken = any(token in risk_flags for token in (
        "market_structure_broken", "market_structure_degrading",
        "structure_break", "hard_break", "support_lost", "lower_low_invalidation"
    ))
    candidate = bool(
        independent_count >= 2
        and (base_contraction or price_structure)
        and quality != "needs_data_review"
        and not broken and not extended
    )
    high_confidence = bool(
        candidate and independent_count >= 3
        and base_contraction and price_structure
        and (accumulation_flow or market_resilience)
        and trend_1d in {"bullish", "mixed"}
        and trend_4h in {"bullish", "mixed"}
        and trend_1w != "bearish"
        and quality not in {"unknown", "needs_data_review", "high_execution_risk"}
    )
    if high_confidence:
        tier = "HIGH_CONFIDENCE_REVERSAL_RESEARCH"
    elif candidate and trend_1d == "bearish":
        tier = "DOWNTREND_BASE_WATCH"
    elif candidate:
        tier = "BASE_CANDIDATE_OBSERVATION"
    elif extended:
        tier = "EXTENDED_MOVE_WAIT_FOR_RETEST"
    else:
        tier = "INSUFFICIENT_INDEPENDENT_EVIDENCE"

    return {
        "bottoming_research_tier": tier,
        "bottoming_research_candidate": candidate,
        "bottoming_research_high_confidence": high_confidence,
        "bottoming_independent_evidence_count": independent_count,
        "bottoming_independent_evidence_families": [
            name for name, present in families.items() if present
        ],
        "bottoming_base_contraction": base_contraction,
        "bottoming_price_structure": price_structure,
        "bottoming_accumulation_flow": accumulation_flow,
        "bottoming_market_resilience": market_resilience,
        "bottoming_data_quality": quality,
        "bottoming_base_duration_hours": round(base_duration, 2),
        "bottoming_base_depth_pct": base_depth,
        "bottoming_research_note": (
            "Research-only classification from scanner fields; not a probability, "
            "entry signal, buy instruction, or Telegram trigger."
        ),
    }


def enrich_csv(input_path: Path, output_path: Path) -> dict[str, Any]:
    with input_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
        original_fields = list(rows[0].keys()) if rows else []
    enriched = []
    for row in rows:
        row.update(classify_research_row(row))
        enriched.append(row)
    added = [
        "bottoming_research_tier", "bottoming_research_candidate",
        "bottoming_research_high_confidence", "bottoming_independent_evidence_count",
        "bottoming_independent_evidence_families", "bottoming_base_contraction",
        "bottoming_price_structure", "bottoming_accumulation_flow",
        "bottoming_market_resilience", "bottoming_data_quality",
        "bottoming_base_duration_hours", "bottoming_base_depth_pct",
        "bottoming_research_note",
    ]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=original_fields + [k for k in added if k not in original_fields])
        writer.writeheader()
        writer.writerows(enriched)
    counts: dict[str, int] = {}
    for row in enriched:
        tier = str(row["bottoming_research_tier"])
        counts[tier] = counts.get(tier, 0) + 1
    return {
        "mode": "read_only_research_no_trading",
        "trading_enabled": False,
        "rows_processed": len(enriched),
        "tier_counts": counts,
        "high_confidence_count": sum(bool(r["bottoming_research_high_confidence"]) for r in enriched),
        "candidate_count": sum(bool(r["bottoming_research_candidate"]) for r in enriched),
        "note": "Counts describe observations, not expected returns or validated signal precision.",
    }


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    source = root / "reports" / "early_radar_all_results.csv"
    target = root / "reports" / "early_radar_bottoming_research.csv"
    summary_path = root / "reports" / "early_radar_bottoming_research.json"
    if not source.exists():
        raise FileNotFoundError(f"Missing scanner output: {source}")
    summary = enrich_csv(source, target)
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
