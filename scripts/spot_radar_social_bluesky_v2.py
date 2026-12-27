"""Free public Bluesky post search adapter for Spot Radar research.

Uses the public AppView search endpoint without login or scraping bypass.
Queries must be configured per canonical asset/project mapping; ticker-only
queries are rejected. It measures observed posts/authors, not total social
attention. Bot likelihood is intentionally not inferred from weak metadata.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


SEARCH_URL = "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts"


def _parse_time(value: str | None) -> int | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def validate_query_config(item: dict) -> dict:
    required = ("asset_identity", "project_id", "query_terms")
    missing = [key for key in required if not item.get(key)]
    if missing:
        raise ValueError(f"social query config missing fields: {missing}")
    if ":" not in str(item["asset_identity"]):
        raise ValueError("social asset identity must be canonical, not ticker-only")
    terms = [str(x).strip() for x in item["query_terms"] if str(x).strip()]
    if not terms:
        raise ValueError("at least one project-specific query term is required")
    if any(len(term) < 3 for term in terms):
        raise ValueError("query terms shorter than 3 characters are too ambiguous")
    result = dict(item)
    result["query_terms"] = terms
    return result


def normalize_posts(payload: dict, config: dict, observed_at_ms: int) -> list[dict]:
    config = validate_query_config(config)
    events = []
    for post in payload.get("posts", []):
        author = post.get("author") or {}
        record = post.get("record") or {}
        text = record.get("text") or ""
        uri = post.get("uri")
        created = _parse_time(record.get("createdAt"))
        if not uri or not author.get("did") or not text or created is None:
            continue
        if created > int(observed_at_ms):
            continue
        digest = hashlib.sha256(" ".join(text.lower().split()).encode("utf-8")).hexdigest()
        events.append({
            "schema_version": "1.0.0",
            "source": "bluesky_public_appview",
            "event_type": "public_social_post",
            "asset_identity": config["asset_identity"],
            "project_id": config["project_id"],
            "query_term": config.get("active_query"),
            "post_uri": uri,
            "author_did": author["did"],
            "author_handle": author.get("handle"),
            "author_created_at": author.get("createdAt"),
            "author_followers_count": author.get("followersCount"),
            "author_posts_count": author.get("postsCount"),
            "text": text,
            "text_hash": digest,
            "published_at_ms": created,
            "first_seen_at_ms": int(observed_at_ms),
            "indexed_at_ms": _parse_time(post.get("indexedAt")),
            "like_count": int(post.get("likeCount") or 0),
            "repost_count": int(post.get("repostCount") or 0),
            "reply_count": int(post.get("replyCount") or 0),
            "quote_count": int(post.get("quoteCount") or 0),
            "bot_likelihood": None,
            "automation_risk_status": "unknown_insufficient_validated_account_history",
        })
    return events


def aggregate_attention(events: list[dict]) -> dict:
    unique_posts = {event["post_uri"]: event for event in events}
    posts = list(unique_posts.values())
    authors = {event["author_did"] for event in posts}
    text_counts = {}
    author_counts = {}
    for event in posts:
        text_counts[event["text_hash"]] = text_counts.get(event["text_hash"], 0) + 1
        author_counts[event["author_did"]] = author_counts.get(event["author_did"], 0) + 1
    repeated = sum(count for count in text_counts.values() if count > 1)
    total = len(posts)
    return {
        "post_count": total,
        "unique_author_count": len(authors),
        "like_count": sum(x["like_count"] for x in posts),
        "repost_count": sum(x["repost_count"] for x in posts),
        "reply_count": sum(x["reply_count"] for x in posts),
        "quote_count": sum(x["quote_count"] for x in posts),
        "repeated_text_post_share": repeated / total if total else None,
        "top_author_post_share": max(author_counts.values()) / total if total else None,
        "bot_likelihood": None,
        "bot_filter_status": "not_available_no_validated_bot_labels",
    }


def fetch_search(query: str, limit: int = 100, opener=None) -> dict:
    params = urllib.parse.urlencode({"q": query, "sort": "latest", "limit": min(100, max(1, int(limit)))})
    request = urllib.request.Request(
        SEARCH_URL + "?" + params,
        headers={"User-Agent": "SpotRadarResearch/2.0", "Accept": "application/json"},
    )
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("posts"), list):
        raise RuntimeError("unexpected Bluesky public search response")
    return payload


def collect(config: dict, observed_at_ms: int, fetcher=fetch_search) -> dict:
    events = []
    errors = []
    for item in config.get("assets", []):
        try:
            normalized = validate_query_config(item)
            for term in normalized["query_terms"]:
                scoped = dict(normalized, active_query=term)
                payload = fetcher(term, int(config.get("limit_per_query", 100)))
                events.extend(normalize_posts(payload, scoped, observed_at_ms))
        except Exception as exc:
            errors.append({"asset_identity": item.get("asset_identity"), "error": str(exc)})
    unique = {}
    for event in events:
        key = (event["asset_identity"], event["post_uri"])
        unique[key] = event
    final_events = list(unique.values())
    return {
        "source": "bluesky_public_appview",
        "observed_at_ms": int(observed_at_ms),
        "event_count": len(final_events),
        "attention": aggregate_attention(final_events),
        "events": final_events,
        "errors": errors,
        "limitations": [
            "Coverage is Bluesky only and is not total social attention.",
            "Ticker-only queries are rejected; project-specific terms and canonical asset identity are required.",
            "Bot likelihood is not estimated without validated labeled account histories.",
            "Search results are a current API response, not a complete historical post archive.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect public Bluesky posts for configured assets")
    parser.add_argument("--config", default="config/spot_radar_social_queries_v2.json")
    parser.add_argument("--output", default="data/spot_radar_v2_social/bluesky_posts.jsonl")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / args.config).read_text(encoding="utf-8"))
    result = collect(config, int(time.time() * 1000))
    output = root / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        for event in result["events"]:
            handle.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(json.dumps({
        "output": str(output),
        "event_count": result["event_count"],
        "attention": result["attention"],
        "errors": result["errors"],
    }, indent=2))


if __name__ == "__main__":
    main()
