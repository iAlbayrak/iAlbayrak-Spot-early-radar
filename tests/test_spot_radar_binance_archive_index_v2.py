import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_binance_archive_index_v2",
    ROOT / "scripts" / "spot_radar_binance_archive_index_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _ms(value):
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def test_explicit_monthly_manifest_uses_documented_binance_filename():
    result = MODULE.build_explicit_archive_manifest(
        ["BTCUSDT"], ["1h"], _ms("2024-01-01T00:00:00Z"),
        _ms("2024-03-01T00:00:00Z"), "monthly",
    )
    assert result["listing_method"] == "explicit_documented_file_url_construction_no_bucket_listing"
    objects = result["series"][0]["objects"]
    assert [x["key"] for x in objects] == [
        "data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip",
        "data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-02.zip",
    ]
    assert result["verified_archive_count"] == 0
    assert objects[0]["archive_status"] == "candidate_unverified"


def test_explicit_daily_manifest_clips_periods_to_requested_range():
    result = MODULE.build_explicit_archive_manifest(
        ["ETHUSDT"], ["4h"], _ms("2024-01-02T12:00:00Z"),
        _ms("2024-01-04T00:00:00Z"), "daily",
    )
    objects = result["series"][0]["objects"]
    assert [x["period_label"] for x in objects] == ["2024-01-02", "2024-01-03"]


@pytest.mark.parametrize("args", [
    ([], ["1h"], 0, 100, "monthly"),
    (["BTCUSDT"], [], 0, 100, "monthly"),
    (["BTCUSDT"], ["bad"], 0, 100, "monthly"),
    (["BTCUSDT"], ["1h"], 100, 100, "monthly"),
    (["BTC/USDT"], ["1h"], 0, 100, "monthly"),
    (["BTCUSDT", "btcusdt"], ["1h"], 0, 100, "monthly"),
])
def test_explicit_manifest_rejects_invalid_inputs(args):
    with pytest.raises(ValueError):
        MODULE.build_explicit_archive_manifest(*args)


def test_manifest_records_unknown_membership_and_delisting():
    result = MODULE.build_explicit_archive_manifest(
        ["OLDUSDT"], ["1h"], _ms("2020-01-01T00:00:00Z"),
        _ms("2020-02-01T00:00:00Z"), "monthly",
    )
    row = result["series"][0]
    assert row["historical_membership_status"] == "unknown"
    assert row["delisting_status"] == "unknown"
