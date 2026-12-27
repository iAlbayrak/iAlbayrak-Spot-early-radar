import hashlib
import importlib.util
import io
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_binance_archive_downloader_v2",
    ROOT / "scripts" / "spot_radar_binance_archive_downloader_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _zip_with_csv(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("AAAUSDT-1h-2024-01.csv", text)
    return buffer.getvalue()


def _row(ts, close_time=None):
    close_time = ts + 3_599_999 if close_time is None else close_time
    return f"{ts},100,102,99,101,10,{close_time},1010,25,6,606,0"


def test_checksum_verification_and_filename():
    payload = b"archive bytes"
    digest = hashlib.sha256(payload).hexdigest()
    assert MODULE.verify_sha256(payload, f"{digest}  test.zip".encode(), "test.zip") == digest
    with pytest.raises(ValueError):
        MODULE.verify_sha256(payload, f"{digest}  other.zip".encode(), "test.zip")


def test_checksum_mismatch_is_rejected():
    with pytest.raises(ValueError):
        MODULE.verify_sha256(b"actual", (("0" * 64) + " test.zip").encode(), "test.zip")


def test_kline_zip_parses_quote_volume_and_trade_count_and_audits_duplicates():
    ts = 1704067200000
    payload = _zip_with_csv("\n".join([_row(ts), _row(ts), _row(ts + 3_600_000)]))
    rows, audit = MODULE.read_kline_zip(payload, "AAAUSDT", "1h", ts, ts + 7_200_000)
    assert len(rows) == 2
    assert rows[0]["quote_volume"] == 1010
    assert rows[0]["trade_count"] == 25
    assert audit["duplicate_timestamps"] == 1
    assert audit["gap_count"] == 0



def test_kline_zip_normalizes_binance_microsecond_timestamps_to_milliseconds():
    ts_ms = 1735689600000
    ts_us = ts_ms * 1000
    close_us = ts_us + 3_599_999_999
    payload = _zip_with_csv(_row(ts_us, close_us))
    rows, audit = MODULE.read_kline_zip(
        payload, "AAAUSDT", "1h", ts_ms, ts_ms + 3_600_000
    )
    assert len(rows) == 1
    assert rows[0]["timestamp"] == ts_ms
    assert audit["timestamp_unit"] == "microseconds_normalized_to_milliseconds"
    assert audit["microsecond_timestamp_rows"] == 1


def test_download_rejects_checksum_valid_archive_with_zero_valid_candles():
    ts = 1704067200000
    archive = _zip_with_csv(_row(ts))
    checksum = (hashlib.sha256(archive).hexdigest() + " AAAUSDT-1h-2024-01.zip").encode()
    def fetch(url):
        return archive if url.endswith(".zip") else checksum
    record = {
        "key": "data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip",
        "symbol": "AAAUSDT", "interval": "1h", "archive_kind": "monthly",
        "period_start_ms": ts + 10_000_000, "period_end_exclusive_ms": ts + 20_000_000,
        "period_label": "2024-01",
    }
    with pytest.raises(ValueError, match="zero valid candles"):
        MODULE.download_and_audit(record, fetch=fetch)


def test_kline_zip_rejects_rows_outside_archive_period_and_bad_ohlc():
    ts = 1704067200000
    bad = f"{ts},100,90,95,101,10,{ts+3599999},1010,25,6,606,0"
    payload = _zip_with_csv("\n".join([_row(ts - 3_600_000), bad, _row(ts)]))
    rows, audit = MODULE.read_kline_zip(payload, "AAAUSDT", "1h", ts, ts + 3_600_000)
    assert len(rows) == 1
    assert audit["invalid_rows"] == 2


def test_download_requires_checksum_and_uses_verified_bytes():
    ts = 1704067200000
    archive = _zip_with_csv(_row(ts))
    checksum = (hashlib.sha256(archive).hexdigest() + " AAAUSDT-1h-2024-01.zip").encode()
    calls = []
    def fetch(url):
        calls.append(url)
        return archive if url.endswith(".zip") else checksum
    record = {
        "key": "data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip",
        "symbol": "AAAUSDT", "interval": "1h", "archive_kind": "monthly",
        "period_start_ms": ts, "period_end_exclusive_ms": ts + 31 * 86_400_000, "period_label": "2024-01",
    }
    rows, audit, raw = MODULE.download_and_audit(record, fetch=fetch)
    assert len(rows) == 1
    assert audit["checksum_verified"] is True
    assert audit["archive_sha256"] == hashlib.sha256(raw).hexdigest()
    assert len(calls) == 2


def test_download_fails_closed_if_checksum_endpoint_fails():
    record = {
        "key": "data/spot/monthly/klines/AAAUSDT/1h/AAAUSDT-1h-2024-01.zip",
        "symbol": "AAAUSDT", "interval": "1h", "archive_kind": "monthly",
        "period_start_ms": 1704067200000, "period_end_exclusive_ms": 1706745600000, "period_label": "2024-01",
    }
    def fetch(url):
        if url.endswith(".zip"):
            return b"not a zip"
        raise OSError("checksum unavailable")
    with pytest.raises(OSError):
        MODULE.download_and_audit(record, fetch=fetch)


def test_selection_filters_symbols_intervals_and_date_range():
    index = {"series": [{
        "symbol": "AAAUSDT", "interval": "1h", "objects": [
            {"symbol": "AAAUSDT", "interval": "1h", "archive_kind": "monthly",
             "period_start_ms": 100, "period_end_exclusive_ms": 200, "key": "a"},
            {"symbol": "AAAUSDT", "interval": "1h", "archive_kind": "monthly",
             "period_start_ms": 200, "period_end_exclusive_ms": 300, "key": "b"},
        ]}, {
        "symbol": "BBBUSDT", "interval": "4h", "objects": [
            {"symbol": "BBBUSDT", "interval": "4h", "archive_kind": "monthly",
             "period_start_ms": 100, "period_end_exclusive_ms": 200, "key": "c"},
        ]}]}
    selected = MODULE.select_archive_objects(index, ["AAAUSDT"], ["1h"], 150, 250)
    assert [x["key"] for x in selected] == ["a", "b"]
