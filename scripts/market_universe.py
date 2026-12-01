"""Shared exchange spot-universe guards for a crypto-only radar."""
from __future__ import annotations

# Some exchanges list tokenized stocks, ETFs and commodities as spot pairs. Most share
# wrappers use the *ON suffix. Block that product family by default, while
# explicitly preserving known crypto tickers that happen to end in ON.
CRYPTO_ON_SUFFIX_ALLOWLIST = {
    "NEON", "ELON", "SOON", "MON", "AEON", "ANON", "RON",
    "ION", "IRON", "AUCTION", "HOLDSTATION", "WOLFTON", "BATON",
}

NON_CRYPTO_WRAPPED_BASES = {
    "METAX", "SHARE", "PAXG", "XAUT", "GOLD(PAXG)", "GOLD(XAUT)",
    # Explicitly observed tokenized-stock wrappers that do not follow the ON suffix.
    "AMZNX", "AAPLX", "GOOGLX", "MSFTX", "NVDAX", "TSLAX",
    # Equity-linked Gate.io tickers observed in the live crypto scan universe.
    "JNJG", "WMTG", "AAPLG", "AMATG", "ORCLG", "MSFTG", "XGOOGL",
    # Direct equity tickers observed/reported in radar notifications.
    "AVGO", "MRVL", "AVGOK",
}
FIAT_BASES = {
    "USD", "EUR", "TRY", "GBP", "JPY", "CNY", "HKD", "KRW", "AUD", "CAD",
    "CHF", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "MXN", "BRL", "ZAR",
    "AED", "SAR", "THB", "IDR", "INR", "RUB", "UAH", "RON", "BGN", "ILS",
}


def is_non_crypto_wrapped_symbol(symbol: str, market: dict | None = None) -> bool:
    """Return True for known tokenized securities/commodity wrappers.

    Do not infer a security solely from an arbitrary ticker substring. MEXC's
    ON wrapper convention is excluded by default, with a small explicit
    allowlist for genuine crypto assets whose tickers also end in ON.
    """
    base = str(symbol or "").split("/")[0].upper().strip()
    if not base:
        return True
    if base in NON_CRYPTO_WRAPPED_BASES or base in FIAT_BASES:
        return True
    if "PAXG" in base or "XAUT" in base or base.startswith("GOLD("):
        return True
    if base.endswith("ON") and base not in CRYPTO_ON_SUFFIX_ALLOWLIST:
        return True

    # Use explicit exchange metadata when present; absent metadata is not
    # treated as proof that a product is a security.
    info = (market or {}).get("info") or {}
    if isinstance(info, dict):
        for key in ("assetType", "instrumentType", "productType", "securityType", "category"):
            value = str(info.get(key) or "").lower()
            if any(word in value for word in ("equity", "stock", "etf", "commodity", "tokenized share", "forex", "fiat")):
                return True
    return False


def select_rotating_scan_universe(rows, max_symbols: int, core_symbols: int, slot: int, priority_symbols: int = 0):
    """Keep a source-balanced liquid core, reserve a bounded momentum priority set,
    and rotate the remaining universe without increasing the OHLCV budget.

    The OHLCV budget stays capped at max_symbols. When multiple exchanges are
    healthy, the always-scanned core is shared across sources instead of letting
    one exchange's ticker ranking crowd out the other exchange completely.
    """
    ordered = list(rows)
    if max_symbols <= 0 or not ordered:
        return []
    if len(ordered) <= max_symbols:
        return ordered[:max_symbols]

    # Lightweight ticker metadata can flag active movers without any additional
    # OHLCV calls. Reserve only a bounded number so momentum does not crowd out
    # the stable liquid core or the rotating discovery pool.
    priority_limit = min(max(0, int(priority_symbols)), max_symbols)
    priority_rows = [row for row in ordered if str(row.get("priority_scan", "")).lower() in {"1", "true", "yes"}]
    priority = sorted(priority_rows, key=lambda row: (float(row.get("priority_score") or row.get("change_24h_pct") or 0), float(row.get("quote_volume_24h_usdt") or 0)), reverse=True)[:priority_limit]
    priority_ids = {id(row) for row in priority}
    remaining_ordered = [row for row in ordered if id(row) not in priority_ids]

    core_count = min(max(1, core_symbols), max(0, max_symbols - len(priority)), len(remaining_ordered))
    rotating_count = max_symbols - len(priority) - core_count

    by_source = {}
    source_order = []
    for row in remaining_ordered:
        source = row.get("exchange_source") or "default"
        if source not in by_source:
            by_source[source] = []
            source_order.append(source)
        by_source[source].append(row)

    # If only one source is healthy this reduces to the old top-liquidity core.
    if len(source_order) == 1:
        core = remaining_ordered[:core_count]
    else:
        core = []
        base_quota = core_count // len(source_order)
        remainder = core_count % len(source_order)
        for index, source in enumerate(source_order):
            quota = base_quota + (1 if index < remainder else 0)
            core.extend(by_source[source][:quota])

        # Fill unused quota by global liquidity order without duplicates.
        seen = {id(row) for row in core}
        for row in remaining_ordered:
            if len(core) >= core_count:
                break
            if id(row) not in seen:
                core.append(row)
                seen.add(id(row))

    if rotating_count <= 0:
        return (priority + core)[:max_symbols]

    core_ids = {id(row) for row in core}
    pool = [row for row in remaining_ordered if id(row) not in core_ids]
    if not pool:
        return (priority + core)[:max_symbols]

    slots = max(1, (len(pool) + rotating_count - 1) // rotating_count)
    start = (int(slot) % slots) * rotating_count
    rotating = pool[start:start + rotating_count]
    if len(rotating) < rotating_count and len(pool) > rotating_count:
        rotating.extend(pool[:rotating_count - len(rotating)])

    return (priority + core + rotating)[:max_symbols]
