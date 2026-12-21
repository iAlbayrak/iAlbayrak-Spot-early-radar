import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from spot_bottoming_research import classify_research_row


def base_row(**overrides):
    row = {
        "quality_class": "normal",
        "trend_4h": "bullish",
        "trend_1d": "mixed",
        "trend_1w": "bullish",
        "spot_daily_base_compression": "true",
        "spot_double_bottom_candidate": "true",
        "obv_accumulation_watch": "true",
        "relative_strength_vs_btc_pct_points": "{'1d': 1.2, '4h': 0.5}",
        "relative_volume_20h": "1.4",
        "return_1h_pct": "0.5",
        "return_4h_pct": "1.0",
        "base_duration_hours": "72",
        "base_depth_pct": "8.5",
        "risk_flags": "",
    }
    row.update(overrides)
    return row


def test_independent_families_deduplicate_correlated_price_patterns():
    result = classify_research_row(base_row())
    assert result["bottoming_independent_evidence_count"] == 4
    assert result["bottoming_research_high_confidence"] is True
    assert result["bottoming_research_tier"] == "HIGH_CONFIDENCE_REVERSAL_RESEARCH"


def test_bearish_daily_base_is_watch_not_high_confidence():
    result = classify_research_row(base_row(trend_1d="bearish"))
    assert result["bottoming_research_candidate"] is True
    assert result["bottoming_research_high_confidence"] is False
    assert result["bottoming_research_tier"] == "DOWNTREND_BASE_WATCH"


def test_unknown_quality_cannot_be_high_confidence():
    result = classify_research_row(base_row(quality_class="unknown"))
    assert result["bottoming_research_candidate"] is True
    assert result["bottoming_research_high_confidence"] is False


def test_extended_move_is_not_mislabelled_as_early_accumulation():
    result = classify_research_row(base_row(return_4h_pct="22"))
    assert result["bottoming_research_candidate"] is False
    assert result["bottoming_research_tier"] == "EXTENDED_MOVE_WAIT_FOR_RETEST"


def test_price_structure_alone_does_not_create_candidate():
    result = classify_research_row(base_row(
        spot_daily_base_compression="false",
        obv_accumulation_watch="false",
        relative_strength_vs_btc_pct_points="{'1d': -3, '4h': -2}",
        relative_volume_20h="0.7",
        return_1h_pct="-2",
        base_duration_hours="0",
    ))
    assert result["bottoming_research_candidate"] is False


def test_high_execution_risk_cannot_be_high_confidence():
    result = classify_research_row(base_row(quality_class="high_execution_risk"))
    assert result["bottoming_research_high_confidence"] is False
