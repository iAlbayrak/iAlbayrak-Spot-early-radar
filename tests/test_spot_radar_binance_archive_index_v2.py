import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_binance_archive_index_v2",
    ROOT / "scripts" / "spot_radar_binance_archive_index_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_parse_monthly_and_daily_binance_spot_archive_keys():
    monthly = MODULE.parse_kline_archive_key(
        "data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip"
    )
    daily = MODULE.parse_kline_archive_key(
        "data/spot/daily/klines/OLDUSDT/4h/OLDUSDT-4h-2020-02-29.zip"
    )
    assert monthly["symbol"] == "AAAUSDT"
    assert monthly["interval"] == "1h"
    assert monthly["period_end_exclusive_ms"] > monthly["period_start_ms"]
    assert daily["period_label"] == "2020-02-29"


@pytest.mark.parametrize("key", [
    "data/futures/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip",
    "data/spot/monthly/trades/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip",
    "data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-not-a-date.zip",
    "data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.csv",
])
def test_reject_non_spot_or_non_kline_or_malformed_keys(key):
    assert MODULE.parse_kline_archive_key(key) is None


def test_archive_index_keeps_delisting_and_membership_unknown():
    index = MODULE.build_archive_index([
        {"key": "data/spot/monthly/klines/OLDUSDT/1h/OLDUSDT-1h-2020-01.zip", "size_bytes": 123},
        {"key": "data/spot/monthly/klines/OLDUSDT/1h/OLDUSDT-1h-2020-02.zip", "size_bytes": 456},
        {"key": "data/spot/monthly/klines/OLDUSDT/1h/OLDUSDT-1h-2020-02.zip.CHECKSUM", "size_bytes": 80},
        {"key": "data/spot/monthly/klines/OLDUSDT/1h/", "size_bytes": 0},
    ], 999)
    assert index["symbol_count"] == 1
    row = index["series"][0]
    assert row["symbol"] == "OLDUSDT"
    assert row["historical_membership_status"] == "unknown"
    assert row["delisting_status"] == "unknown"
    assert row["archive_object_count"] == 2
    assert index["total_listed_object_bytes"] == 579
    assert index["invalid_or_unrecognized_keys"] == []


def test_parse_s3_list_objects_page_and_continuation_token():
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
      <IsTruncated>true</IsTruncated>
      <NextContinuationToken>opaque-token</NextContinuationToken>
      <Contents><Key>data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip</Key>
      <Size>321</Size><LastModified>2024-02-01T00:00:00.000Z</LastModified></Contents>
    </ListBucketResult>"""
    page = MODULE.parse_list_objects_xml(xml)
    assert page["is_truncated"] is True
    assert page["next_continuation_token"] == "opaque-token"
    assert page["keys"][0]["size_bytes"] == 321


def test_list_archive_objects_paginates_and_stops_when_complete():
    pages = [
        b"""<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
        <IsTruncated>true</IsTruncated><NextContinuationToken>next</NextContinuationToken>
        <Contents><Key>data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip</Key><Size>10</Size></Contents>
        </ListBucketResult>""",
        b"""<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
        <IsTruncated>false</IsTruncated>
        <Contents><Key>data/spot/monthly/klines/BBBUSDT/1h/BBBUSDT-1h-2024-01.zip</Key><Size>20</Size></Contents>
        </ListBucketResult>""",
    ]
    requested = []
    def fetch(url):
        requested.append(url)
        return pages.pop(0)
    objects, audit = MODULE.list_archive_objects(
        "data/spot/monthly/klines/", fetch_page=fetch
    )
    assert len(objects) == 2
    assert audit["complete"] is True
    assert audit["pages_fetched"] == 2
    assert "continuation-token=next" in requested[1]


def test_list_archive_objects_fails_closed_without_continuation_token():
    page = b"""<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
    <IsTruncated>true</IsTruncated></ListBucketResult>"""
    objects, audit = MODULE.list_archive_objects(
        "data/spot/monthly/klines/", fetch_page=lambda _: page
    )
    assert objects == []
    assert audit["complete"] is False
    assert audit["termination"] == "missing_or_repeated_continuation_token"


def test_reject_prefix_outside_spot_archive():
    with pytest.raises(ValueError):
        MODULE.list_archive_objects("data/futures/monthly/klines/", fetch_page=lambda _: b"")
