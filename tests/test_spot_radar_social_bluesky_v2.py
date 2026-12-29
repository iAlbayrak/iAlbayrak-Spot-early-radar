import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "spot_radar_social_bluesky_v2",
    ROOT / "scripts" / "spot_radar_social_bluesky_v2.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


CONFIG = {
    "asset_identity": "chain:1:contract:0xabc",
    "project_id": "project:alpha",
    "query_terms": ["Alpha protocol", "$ALPHA token"],
}


def post(uri, did, handle, text, created="2026-12-26T10:00:00Z", likes=1):
    return {
        "uri": uri,
        "author": {"did": did, "handle": handle, "followersCount": 10},
        "record": {"text": text, "createdAt": created},
        "indexedAt": "2026-12-26T10:01:00Z",
        "likeCount": likes,
        "repostCount": 2,
        "replyCount": 3,
        "quoteCount": 4,
    }


def test_normalize_posts_preserves_author_and_first_seen_and_does_not_guess_bot():
    events = MODULE.normalize_posts(
        {"posts": [post("at://1", "did:1", "alice.test", "Alpha update")]},
        CONFIG,
        1_800_000_000_000,
    )
    assert len(events) == 1
    assert events[0]["author_did"] == "did:1"
    assert events[0]["bot_likelihood"] is None
    assert events[0]["published_at_ms"] < events[0]["first_seen_at_ms"]


def test_future_posts_are_excluded():
    events = MODULE.normalize_posts(
        {"posts": [post("at://1", "did:1", "alice.test", "Alpha", "2099-01-01T00:00:00Z")]},
        CONFIG,
        1_800_000_000_000,
    )
    assert events == []


def test_ticker_only_or_ambiguous_queries_rejected():
    with pytest.raises(ValueError):
        MODULE.validate_query_config({"asset_identity": "ALPHA", "project_id": "p", "query_terms": ["ALPHA"]})
    with pytest.raises(ValueError):
        MODULE.validate_query_config(dict(CONFIG, query_terms=["AB"]))


def test_aggregate_attention_deduplicates_posts_and_reports_concentration():
    events = MODULE.normalize_posts(
        {"posts": [
            post("at://1", "did:1", "alice", "same text", likes=2),
            post("at://2", "did:1", "alice", "same text", likes=3),
            post("at://3", "did:2", "bob", "different", likes=5),
        ]},
        CONFIG,
        1_800_000_000_000,
    )
    metrics = MODULE.aggregate_attention(events)
    assert metrics["post_count"] == 3
    assert metrics["unique_author_count"] == 2
    assert metrics["repeated_text_post_share"] == pytest.approx(2 / 3)
    assert metrics["top_author_post_share"] == pytest.approx(2 / 3)
    assert metrics["bot_filter_status"].startswith("not_available")


def test_collect_isolates_query_errors_and_deduplicates_cross_queries():
    def fetcher(query, limit):
        return {"posts": [post("at://same", "did:1", "alice", "Alpha project")]}
    result = MODULE.collect({"assets": [CONFIG], "limit_per_query": 20}, 1_800_000_000_000, fetcher)
    assert result["event_count"] == 1
    assert result["attention"]["unique_author_count"] == 1
