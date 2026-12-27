import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from spot_radar_current_universe_archive_plan_v2 import (
    build_current_archive_plan,
    select_current_usdt_universe,
)


def _exchange(symbol, *, status="TRADING", quote="USDT", allowed=True, onboard=None):
    return {
        "symbol": symbol,
        "baseAsset": symbol.removesuffix("USDT"),
        "quoteAsset": quote,
        "status": status,
        "isSpotTradingAllowed": allowed,
        "onboardDate": onboard,
    }


def _ticker(symbol, volume):
    return {"symbol": symbol, "quoteVolume": str(volume)}


def test_selects_only_trading_spot_usdt_and_ranks_by_quote_volume():
    exchange = {
        "symbols": [
            _exchange("AAAUSDT"),
            _exchange("BBBUSDT"),
            _exchange("CCCUSDT", status="BREAK"),
            _exchange("DDDUSDT", allowed=False),
            _exchange("EEEUSDC", quote="USDC"),
        ]
    }
    tickers = [
        _ticker("AAAUSDT", 2_000_000),
        _ticker("BBBUSDT", 5_000_000),
        _ticker("CCCUSDT", 9_000_000),
        _ticker("DDDUSDT", 8_000_000),
        _ticker("EEEUSDC", 7_000_000),
    ]
    result = select_current_usdt_universe(
        exchange, tickers, 1_800_000_000_000, top_n=10, min_quote_volume=1_000_000
    )
    assert [x["symbol"] for x in result["symbols"]] == ["BBBUSDT", "AAAUSDT"]
    assert result["selected_symbol_count"] == 2
    assert result["rejected_counts"]["not_trading"] == 1
    assert result["rejected_counts"]["not_usdt"] == 1
    assert result["rejected_counts"]["spot_permission_unknown_or_denied"] == 1


def test_top_n_and_minimum_volume_are_applied_after_eligibility():
    exchange = {"symbols": [_exchange("AAAUSDT"), _exchange("BBBUSDT"), _exchange("CCCUSDT")]}
    tickers = [_ticker("AAAUSDT", 3_000_000), _ticker("BBBUSDT", 2_000_000), _ticker("CCCUSDT", 500_000)]
    result = select_current_usdt_universe(
        exchange, tickers, 1_800_000_000_000, top_n=1, min_quote_volume=1_000_000
    )
    assert [x["symbol"] for x in result["symbols"]] == ["AAAUSDT"]
    assert result["rejected_counts"]["below_min_quote_volume"] == 1


@pytest.mark.parametrize("raw_volume", ["not-a-number", "NaN", "Infinity", "-Infinity", "-1"])
def test_invalid_nonfinite_or_negative_quote_volume_is_rejected(raw_volume):
    result = select_current_usdt_universe(
        {"symbols": [_exchange("AAAUSDT")]},
        [{"symbol": "AAAUSDT", "quoteVolume": raw_volume}],
        1_800_000_000_000,
        top_n=10,
        min_quote_volume=0,
    )
    assert result["symbols"] == []
    assert result["rejected_counts"]["invalid_quote_volume"] == 1


def test_missing_ticker_and_invalid_quote_volume_are_not_zero_filled():
    exchange = {"symbols": [_exchange("AAAUSDT"), _exchange("BBBUSDT")]}
    result = select_current_usdt_universe(
        exchange,
        [{"symbol": "BBBUSDT", "quoteVolume": "not-a-number"}],
        1_800_000_000_000,
        top_n=10,
        min_quote_volume=0,
    )
    assert result["symbols"] == []
    assert result["rejected_counts"]["missing_ticker"] == 1
    assert result["rejected_counts"]["invalid_quote_volume"] == 1


@pytest.mark.parametrize("top_n,min_volume", [(0, 1), (-1, 1), (1, -1)])
def test_rejects_invalid_selection_limits(top_n, min_volume):
    with pytest.raises(ValueError):
        select_current_usdt_universe({}, [], 1_800_000_000_000, top_n, min_volume)


def test_archive_plan_preserves_current_snapshot_bias_and_unverified_status():
    exchange = {"symbols": [_exchange("AAAUSDT", onboard=1_700_000_000_000)]}
    tickers = [_ticker("AAAUSDT", 4_000_000)]
    plan = build_current_archive_plan(
        exchange, tickers, 1_800_000_000_000,
        1_704_067_200_000, 1_706_745_600_000,
        ["1h"], top_n=5, min_quote_volume=1_000_000,
    )
    assert plan["universe_snapshot"]["symbols"][0]["onboard_date_ms"] == 1_700_000_000_000
    assert "not survivorship-free" in plan["warnings"][0]
    archive = plan
    assert archive["verified_archive_count"] == 0
    assert archive["candidate_archive_count"] == 1
    assert archive["series"][0]["objects"][0]["archive_status"] == "candidate_unverified"
    assert archive["listing_method"] == "explicit_documented_file_url_construction_no_bucket_listing"


def test_cli_writes_downloader_compatible_manifest_and_summary(monkeypatch, tmp_path, capsys):
    import json
    import sys

    from spot_radar_current_universe_archive_plan_v2 import main

    def fake_get_json(url):
        if url.endswith("exchangeInfo"):
            return {"symbols": [_exchange("AAAUSDT")]}
        return [_ticker("AAAUSDT", 4_000_000)]

    monkeypatch.setattr(
        "spot_radar_current_universe_archive_plan_v2._get_json", fake_get_json
    )
    output = tmp_path / "plan.json"
    monkeypatch.setattr(sys, "argv", [
        "planner", "--start", "2024-01-01T00:00:00Z",
        "--end", "2024-02-01T00:00:00Z",
        "--intervals", "1h", "--top", "5",
        "--min-quote-volume", "1000000", "--output", str(output),
    ])
    main()
    payload = json.loads(output.read_text())
    summary = json.loads(capsys.readouterr().out)
    assert payload["candidate_archive_count"] == 1
    assert payload["series"][0]["symbol"] == "AAAUSDT"
    assert summary["candidate_archives"] == 1
