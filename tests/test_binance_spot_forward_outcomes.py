import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "binance_spot_forward_outcomes",
    ROOT / "scripts" / "binance_spot_forward_outcomes.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_scan_decision_reader_keeps_only_candidate_timeframes_and_deduplicates(tmp_path):
    row = {
        "symbol": "ABC/USDT",
        "timeframes": {
            "5m": {
                "status": "available",
                "snapshot": {
                    "features": {"timestamp": 1000, "atr14": 2, "close": 10},
                    "discovery": {"candidate_engines": ["volume_anomaly"]},
                    "target_plan": {"scenarios": [{"upside_pct": 10.0}, {"upside_pct": 22.5}, {"upside_pct": 105.0}],
                                    "upside_objectives_20pct_and_above": [{"upside_pct": 22.5}, {"upside_pct": 105.0}]},
                },
            },
            "1h": {
                "status": "available",
                "snapshot": {
                    "features": {"timestamp": 1000, "atr14": 2, "close": 10},
                    "discovery": {"candidate_engines": []},
                },
            },
        },
    }
    path = tmp_path / "scan.jsonl"
    path.write_text(__import__("json").dumps(row) + "\n", encoding="utf-8")
    decisions = MODULE.read_scan_decisions([path, path])
    assert len(decisions) == 1
    assert decisions[0]["timeframe"] == "5m"
    assert decisions[0]["candidate_engines"] == ["volume_anomaly"]
    assert decisions[0]["target_percentages"] == [22.5, 105.0]
    assert all(item["upside_pct"] >= 20 for item in decisions[0]["target_scenarios"])


def test_engine_episode_summary_counts_only_that_engine():
    base = {
        "candidate_engines": ["volume_anomaly", "structural_reversal"],
        "outcome": {"targets": {
            "10": {"state": "target_hit"},
            "20": {"state": "stop_hit_first"},
            "30": {"state": "not_reached"},
        }},
    }
    rows = [{**base, "episode_engine": "volume_anomaly"},
            {**base, "episode_engine": "structural_reversal"}]
    summary = MODULE._summarize(rows, "volume_anomaly")
    assert summary["events"] == 1
    assert summary["targets"]["10"]["target_hits"] == 1



def test_dynamic_target_summary_includes_100_percent_plus():
    rows = [{
        "candidate_engines": ["momentum_ignition"],
        "outcome": {"targets": {
            "22.5": {"state": "target_hit"},
            "105": {"state": "not_reached"},
        }},
    }]
    summary = MODULE._summarize(rows)
    assert summary["targets"]["22.5"]["target_hits"] == 1
    assert summary["targets"]["105"]["not_reached_or_other"] == 1
