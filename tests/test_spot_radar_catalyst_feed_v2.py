import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_catalyst_feed_v2",
    ROOT / "scripts" / "spot_radar_catalyst_feed_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


SOURCE = {
    "source_id": "project-announcements",
    "feed_url": "https://project.example/rss.xml",
    "source_class": "official_project",
    "project_id": "project:alpha",
    "asset_identity": "chain:1:contract:0xabc",
    "trusted_domains": ["project.example"],
}


def test_rss_entry_preserves_publication_and_first_seen_times():
    xml = b"""<?xml version="1.0"?><rss><channel><item><title>Protocol release</title><link>https://project.example/post/1</link><pubDate>Sat, 26 Dec 2026 10:00:00 GMT</pubDate><description>Official release note</description></item></channel></rss>"""
    events = MODULE.parse_feed(xml, SOURCE, 1_800_000_000_000)
    assert len(events) == 1
    assert events[0]["published_at_ms"] < events[0]["first_seen_at_ms"]
    assert events[0]["asset_identity"] == "chain:1:contract:0xabc"
    assert events[0]["verified"] is False


def test_atom_feed_is_supported():
    xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Upgrade</title><link href="https://project.example/upgrade"/><published>2026-12-26T10:00:00Z</published><summary>Upgrade notice</summary></entry></feed>"""
    assert len(MODULE.parse_feed(xml, SOURCE, 1_800_000_000_000)) == 1


def test_untrusted_domain_and_ticker_only_config_are_rejected():
    bad = dict(SOURCE, feed_url="https://not-project.example/rss")
    with pytest.raises(ValueError):
        MODULE.validate_feed_config(bad)
    bad_asset = dict(SOURCE, asset_identity="ABC")
    with pytest.raises(ValueError):
        MODULE.validate_feed_config(bad_asset)


def test_duplicate_events_are_deduplicated_and_feed_errors_isolated():
    xml = b"""<rss><channel><item><title>Release</title><link>https://project.example/a</link><pubDate>Sat, 26 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""
    result = MODULE.ingest_sources(
        {"sources": [SOURCE, dict(SOURCE, source_id="same-source")]},
        lambda url: xml,
        1_800_000_000_000,
    )
    assert result["event_count"] == 1
    assert result["duplicate_count"] == 1
    assert result["events"][0]["review_status"].startswith("pending_human")


def test_missing_publication_timestamp_is_not_backfilled_with_collection_time():
    xml = b"""<rss><channel><item><title>No date</title><link>https://project.example/a</link></item></channel></rss>"""
    assert MODULE.parse_feed(xml, SOURCE, 1_800_000_000_000) == []
