"""Deterministic rotating batches that guarantee eventual full-universe coverage."""
from __future__ import annotations

import hashlib


def select_universe_batch(rows: list[dict], batch_size: int, cursor: int = 0):
    """Return one stable, non-overlapping slice of the sorted universe.

    The cursor advances only after the caller records a healthy batch. Sorting by
    venue+symbol keeps pagination stable when ticker volumes change between runs.
    """
    ordered = sorted(
        rows,
        key=lambda row: (
            str(row.get("exchange_source") or ""),
            str(row.get("symbol") or ""),
        ),
    )
    total = len(ordered)
    universe_fingerprint = hashlib.sha256(
        "\\n".join(
            f"{row.get('exchange_source') or ''}:{row.get('symbol') or ''}"
            for row in ordered
        ).encode("utf-8")
    ).hexdigest()
    if total == 0:
        return [], {
            "universe_size": 0, "universe_fingerprint": universe_fingerprint,
            "batch_size": max(0, int(batch_size)),
            "cursor": 0, "next_cursor": 0, "batch_count": 0,
            "batch_index": 0, "is_final_batch": True,
        }
    size = max(1, int(batch_size))
    start = int(cursor) % total
    stop = min(start + size, total)
    batch = ordered[start:stop]
    next_cursor = 0 if stop >= total else stop
    batch_count = (total + size - 1) // size
    batch_index = start // size + 1
    return batch, {
        "universe_size": total,
        "universe_fingerprint": universe_fingerprint,
        "batch_size": size,
        "cursor": start,
        "next_cursor": next_cursor,
        "batch_count": batch_count,
        "batch_index": batch_index,
        "is_final_batch": stop >= total,
    }
