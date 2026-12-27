import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_onchain_metrics_v2",
    ROOT / "scripts" / "spot_radar_onchain_metrics_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


ASSET = {"provider_asset_id": "btc", "asset_identity": "bitcoin:native:BTC"}


def test_mvrv_ratio_requires_real_market_and_realized_cap():
    assert MODULE.derive_mvrv_ratio({"CapMrktCurUSD": "100", "CapRealUSD": "50"}) == 2
    assert MODULE.derive_mvrv_ratio({"CapMrktCurUSD": "100"}) is None
    assert MODULE.derive_mvrv_ratio({"CapMrktCurUSD": "100", "CapRealUSD": "0"}) is None


def test_historical_rows_are_marked_late_observed_and_not_pit_safe():
    rows = MODULE.normalize_metric_rows(ASSET, [{
        "time": "2026-12-25T00:00:00Z",
        "CapMrktCurUSD": "100",
        "CapRealUSD": "50",
        "SplyCur": "10",
        "PriceUSD": "10",
    }], 1_800_000_000_000)
    assert rows[0]["derived"]["mvrv_ratio"] == 2
    assert rows[0]["historical_pit_eligible"] is False
    assert rows[0]["availability"]["sopr"] == "unknown_not_provided"
    assert rows[0]["publication_time_ms"] is None


def test_missing_data_remains_unknown_and_fetch_errors_are_isolated():
    def fetcher(asset, start, end):
        if asset == "bad":
            raise RuntimeError("provider unavailable")
        return {"data": []}
    result = MODULE.collect({
        "assets": [
            {"provider_asset_id": "bad", "asset_identity": "chain:1:contract:0x1"},
            {"provider_asset_id": "empty", "asset_identity": "chain:1:contract:0x2"},
        ]
    }, "2026-01-01", "2026-02-01", 100, fetcher)
    assert result["record_count"] == 0
    assert len(result["errors"]) == 2


def test_ticker_only_identity_is_rejected():
    result = MODULE.collect({
        "assets": [{"provider_asset_id": "btc", "asset_identity": "BTC"}]
    }, "2026-01-01", "2026-02-01", 100)
    assert "canonical chain identity" in result["errors"][0]["error"]
