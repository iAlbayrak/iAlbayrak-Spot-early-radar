"""Point-in-time RSS/Atom catalyst ingester for explicitly curated official feeds.

No general social scraping, login, paid API, ticker guessing or automatic
verification. Only configured HTTPS feeds and exact asset/project mappings are
accepted. Output is evidence for review, not an automatic trading signal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


def parse_published_at(value: str | None) -> int | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element: ET.Element, names: set[str]) -> str | None:
    for child in element.iter():
        if _local_name(child.tag) in names and child.text and child.text.strip():
            return child.text.strip()
    return None


def _entry_link(element: ET.Element) -> str | None:
    for child in element:
        if _local_name(child.tag) == "link":
            href = child.attrib.get("href")
            if href:
                return href.strip()
            if child.text and child.text.strip():
                return child.text.strip()
    return None


def validate_feed_config(source: dict) -> dict:
    required = ("source_id", "feed_url", "source_class", "project_id", "asset_identity", "trusted_domains")
    missing = [key for key in required if not source.get(key)]
    if missing:
        raise ValueError(f"feed config missing fields: {missing}")
    if source["source_class"] not in {"official_project", "official_exchange", "regulator", "governance"}:
        raise ValueError("source_class must be an official source class")
    parsed = urllib.parse.urlparse(source["feed_url"])
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("feed_url must be HTTPS")
    trusted = {str(x).lower() for x in source["trusted_domains"]}
    if parsed.hostname.lower() not in trusted:
        raise ValueError("feed hostname must exactly match an explicitly trusted domain")
    asset_identity = str(source["asset_identity"]).strip()
    if not asset_identity or ":" not in asset_identity:
        raise ValueError("asset_identity must be a canonical chain/venue identity, not a ticker guess")
    return dict(source)


def parse_feed(xml_bytes: bytes, source: dict, observed_at_ms: int) -> list[dict]:
    source = validate_feed_config(source)
    root = ET.fromstring(xml_bytes)
    entries = [node for node in root.iter() if _local_name(node.tag) in {"item", "entry"}]
    results = []
    for entry in entries:
        title = _child_text(entry, {"title"})
        link = _entry_link(entry)
        published = _child_text(entry, {"pubdate", "published", "updated", "date"})
        published_ms = parse_published_at(published)
        summary = _child_text(entry, {"description", "summary", "content", "encoded"})
        if not title or not link or published_ms is None:
            continue
        parsed_link = urllib.parse.urlparse(link)
        if parsed_link.scheme != "https" or not parsed_link.hostname:
            continue
        trusted = {str(x).lower() for x in source["trusted_domains"]}
        if parsed_link.hostname.lower() not in trusted:
            continue
        canonical = " ".join([source["asset_identity"], link, title]).lower()
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        results.append({
            "schema_version": "1.0.0",
            "event_type": "official_catalyst_candidate",
            "source_id": source["source_id"],
            "source_class": source["source_class"],
            "source_trusted_domain": parsed_link.hostname.lower(),
            "project_id": source["project_id"],
            "asset_identity": source["asset_identity"],
            "title": title,
            "summary": summary,
            "source_url": link,
            "published_at_ms": published_ms,
            "first_seen_at_ms": int(observed_at_ms),
            "content_hash": digest,
            "novelty_key": digest,
            "verified": False,
            "review_status": "pending_human_source_and_asset_mapping_review",
        })
    return results


def ingest_sources(config: dict, fetcher, observed_at_ms: int) -> dict:
    output = []
    errors = []
    for source in config.get("sources", []):
        try:
            normalized = validate_feed_config(source)
            body = fetcher(normalized["feed_url"])
            output.extend(parse_feed(body, normalized, observed_at_ms))
        except Exception as exc:
            errors.append({"source_id": source.get("source_id"), "error": str(exc)})
    seen = set()
    deduped = []
    duplicates = 0
    for event in output:
        key = event["content_hash"]
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        deduped.append(event)
    return {
        "observed_at_ms": int(observed_at_ms),
        "source_count": len(config.get("sources", [])),
        "event_count": len(deduped),
        "duplicate_count": duplicates,
        "events": deduped,
        "errors": errors,
        "limitations": [
            "Only explicitly configured HTTPS domains and exact asset identities are accepted.",
            "RSS/Atom publication metadata is provider-supplied and not independently authenticated.",
            "Events remain unverified pending source and token mapping review.",
            "This is not social sentiment, bot filtering, or a complete news archive.",
        ],
    }


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "SpotRadarResearch/2.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest configured official RSS/Atom catalyst feeds")
    parser.add_argument("--config", default="config/spot_radar_catalyst_sources_v2.json")
    parser.add_argument("--output", default="data/spot_radar_v2_catalysts/catalyst_events.jsonl")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / args.config).read_text(encoding="utf-8"))
    result = ingest_sources(config, _fetch, int(time.time() * 1000))
    output = root / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        for event in result["events"]:
            handle.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "events"} | {"output": str(output)}, indent=2))


if __name__ == "__main__":
    main()
