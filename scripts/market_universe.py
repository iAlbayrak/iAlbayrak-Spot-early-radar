"""Shared exchange spot-universe guards for a crypto-only radar."""
from __future__ import annotations

import re

# Genuine crypto tickers that happen to use MEXC's common tokenized-share ON suffix.
CRYPTO_ON_SUFFIX_ALLOWLIST = {
    "NEON", "ELON", "SOON", "MON", "AEON", "ANON", "RON",
    "ION", "IRON", "AUCTION", "HOLDSTATION", "WOLFTON", "BATON",
}

# Known equity/ETF underlyings. Some venues expose the same tokenized security
# as BASE, XBASE, BASEG or BASEX. Match only known complete underlyings; never
# use arbitrary substring rules that could discard unrelated crypto tickers.
EQUITY_UNDERLYING_BASES = {
    "AAPL", "AAOI", "ABBV", "ABNB", "ACN", "ADBE", "ADI", "AEHR", "ALAB",
    "AMD", "AMAT", "AMC", "AMGN", "AMZN", "APLD", "APP", "ARM", "ASML", "ASTS", "AVGO", "AXTI",
    "BA", "BAC", "BABA", "BB", "BIDU", "CPNG", "BMNR", "BRKB", "BX", "C", "CAT", "CEG",
    "CF", "CGNX", "CIEN", "COHR", "COIN", "COST", "CRM", "CRCL", "CRDO", "CRWD",
    "CSCO", "CVNA", "CVX", "CRWV", "DELL", "DDOG", "DKNG",
    "DIS", "DRAM", "ELS", "EWJ", "EWT", "EWY", "EWZ", "FLEX", "FLNC", "FLY", "GE",
    "GEV", "GILD", "GLW", "GME", "GPRO", "GOOG", "GOOGL", "GS", "GTLB", "HD",
    "HIMS", "HPE", "HOOD", "HSBC", "HUT", "IBM", "IBKR", "INTC", "INTW", "IONQ",
    "IREN", "ISRG", "JNJ", "JPM", "KLAC",
    "JD", "KO", "KORU", "LI", "LITE", "LLY", "LMT", "LRCX", "LUNR", "MA",
    "MARA", "MCD", "META", "MP", "MPWR", "MRK", "MRNA", "MRVL", "MS", "MSFT", "MSTR", "MSTU",
    "MU", "NBIS", "NET", "NFLX", "NIO", "NKE", "NOW", "NVO", "NVDL", "MUU", "MVLL", "NVDA",
    "OKLO", "OKTA", "ONDS", "ORCL", "OSCR", "OUST", "PANW", "PBR", "PDD", "PEP", "PFE", "PG",
    "PLTR", "POET", "PYPL",
    "QCOM", "QQQ", "RDDT", "RIOT", "RIVN", "RKLB", "ROK", "RBLX", "SHOP",
    "SIMO", "SMCI", "SMH", "SNDK", "SNOW", "SOFI", "SONY", "TSLA", "TSLL", "TSM", "TXN",
    "TEAM", "TEM", "TER", "TLT", "TMF", "UBER", "UNG", "UNH", "USAR", "V", "VRT", "WDC",
    "WEN", "WMT", "WNC", "USDG", "XBI", "XIAOMI", "XOM", "XPEV", "ZM", "URNM", "VICR", "ZHIPU",
    # Common index, leveraged, commodity and crypto-linked exchange-traded products.
    "ARKK", "BITO", "DIA", "GLD", "GBTC", "IBIT", "IVV", "IWM", "SQQQ",
    "SOXL", "SOXS", "SPY", "TQQQ", "USO", "VOO", "VXX", "UVXY",
    "XLE", "XLF", "XLK", "XLV", "XLI", "XLP", "XLU", "XLY", "XLB",
}

NON_CRYPTO_WRAPPED_BASES = {
    "METAX", "SHARE", "PAXG", "XAUT", "GOLD(PAXG)", "GOLD(XAUT)",
    # Explicit tokenized-share aliases that do not follow the common suffixes.
    "AMZNX", "AAPLX", "GOOGLX", "MSFTX", "NVDAX", "TSLAX",
    "JNJG", "WMTG", "AAPLG", "AMATG", "ORCLG", "MSFTG", "XGOOGL",
    "AVGO", "MRVL", "AVGOK",
    # Additional exact aliases observed in the 1 Dec 2026 live universe audit.
    "ANTG", "XANT", "XBE", "XCBRS", "CBRSG", "SPCXG", "XSKUU", "XSHAZ", "XSKHY", "XSNXX",
    "XSPCX", "XSPCH", "XSTRC", "XBWET", "XSECZ", "XSHLD", "XFWDI", "XKSTR", "XLYTE", "XMVLL", "XMUU", "XPENG", "XPIN", "XSEED", "XSHEIN", "XSKDD", "XTTA",
}
FIAT_BASES = {
    "USD", "EUR", "TRY", "GBP", "JPY", "CNY", "HKD", "KRW", "AUD", "CAD",
    "CHF", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "MXN", "BRL", "ZAR",
    "AED", "SAR", "THB", "IDR", "INR", "RUB", "UAH", "RON", "BGN", "ILS",
}

_SECURITY_WORDS = (
    "equity", "stock", "etf", "commodity", "tokenized share",
    "tokenised share", "security", "forex", "fiat",
)


LEVERAGED_UNDERLYINGS = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "DOT", "LINK", "LTC",
    "BCH", "AVAX", "MATIC", "TRX", "EOS", "UNI", "ETC", "FIL", "ATOM", "AAVE",
    "SUI", "TON", "PEPE", "FARTCOIN", "TRUMP", "ZEC", "NEAR", "MYX", "PUMP",
}


def is_leveraged_product(symbol: str, market: dict | None = None) -> bool:
    """Identify leveraged long/short spot tokens without broad ticker substring rules."""
    base = str(symbol or "").split("/")[0].split(":")[0].upper().strip()
    if not base:
        return False
    if re.search(r"\d+[LS]$", base):
        return True
    for suffix in ("UP", "DOWN", "BULL", "BEAR"):
        if base.endswith(suffix) and base[:-len(suffix)] in LEVERAGED_UNDERLYINGS:
            return True
    if not isinstance(market, dict):
        return False
    info = market.get("info") or {}
    if not isinstance(info, dict):
        info = {}
    for source in (market, info):
        # Spot pairs may expose generic leverage limits for margin trading.
        # Those limits describe account borrowing, not a leveraged-token product.
        # Only explicit product flags or product/instrument descriptions count.
        for key in ("isLeveraged", "is_leveraged", "leveraged"):
            value = source.get(key)
            if value is True:
                return True
            if isinstance(value, str) and "leverag" in value.lower():
                return True
        for key in ("productType", "product_type", "instrumentType", "instrument_type", "name", "description"):
            label = str(source.get(key) or "").lower()
            if "leveraged" in label or re.search(r"\b\d+(?:\.\d+)?x\s+(?:long|short)\b", label):
                return True
    return False


def _is_known_equity_alias(base: str) -> bool:
    if len(base) >= 3 and base in EQUITY_UNDERLYING_BASES:
        return True
    # Observed Gate.io share-token aliases: X + underlying and underlying + G.
    if len(base) > 1 and base[0] == "X" and base[1:] in EQUITY_UNDERLYING_BASES:
        return True
    if len(base) > 1 and base.endswith("G") and base[:-1] in EQUITY_UNDERLYING_BASES:
        return True
    # Explicit X-suffixed products are not safely generalizable; retain exact aliases.
    return False


def _metadata_marks_security(market: dict) -> bool:
    info = market.get("info") or {}
    if not isinstance(info, dict):
        info = {}
    for source in (market, info):
        for key in (
            "assetType", "asset_type", "instrumentType", "instrument_type",
            "productType", "product_type", "securityType", "security_type",
            "assetClass", "asset_class", "category", "underlyingType",
            "underlying_type", "name", "description",
        ):
            value = source.get(key)
            if value is None:
                continue
            label = str(value).lower().replace("_", " ")
            if any(word in label for word in _SECURITY_WORDS):
                return True
        for key in ("isEtf", "isETF", "is_equity", "isStock", "is_stock", "tokenized"):
            if source.get(key) is True:
                return True
    return False


def non_crypto_exclusion_reason(symbol: str, market: dict | None = None) -> str | None:
    """Explain why a spot symbol is excluded from the crypto universe."""
    base = str(symbol or "").split("/")[0].split(":")[0].upper().strip()
    if not base:
        return "empty_symbol"
    if base in NON_CRYPTO_WRAPPED_BASES:
        return "explicit_non_crypto_wrapper"
    if base in FIAT_BASES:
        return "fiat_base"
    if "PAXG" in base or "XAUT" in base or base.startswith("GOLD("):
        return "gold_or_commodity_wrapper"
    # MEXC's ON suffix is only treated as a share wrapper when the
    # underlying ticker is a known equity/ETF. Do not discard arbitrary crypto
    # names such as IGNITION merely because their spelling ends in "ON".
    if (
        base.endswith("ON")
        and base not in CRYPTO_ON_SUFFIX_ALLOWLIST
        and base[:-2] in EQUITY_UNDERLYING_BASES
    ):
        return "known_equity_on_suffix"
    if _is_known_equity_alias(base):
        return "known_equity_underlying_or_alias"
    if market and _metadata_marks_security(market):
        return "market_metadata_security"
    return None


def is_non_crypto_wrapped_symbol(symbol: str, market: dict | None = None) -> bool:
    """Return True for known tokenized securities, commodities, fiat and wrappers."""
    return non_crypto_exclusion_reason(symbol, market) is not None


def select_rotating_scan_universe(
    rows, max_symbols: int, core_symbols: int, slot: int,
    priority_symbols: int = 0, discovery_symbols: int = 0,
):
    """Select execution-quality movers, research-only movers, core and rotation.

    The research-only mover lane deliberately ignores execution quality, but
    still requires its upstream discovery_scan flag (which includes a minimum
    quote-volume floor). It only allocates OHLCV analysis; downstream quality,
    structure, stop, reward/risk and Telegram gates remain unchanged.
    """
    ordered = list(rows)
    if max_symbols <= 0 or not ordered:
        return []
    if len(ordered) <= max_symbols:
        return ordered[:max_symbols]

    priority_limit = min(max(0, int(priority_symbols)), max_symbols)
    priority_rows = [row for row in ordered if str(row.get("priority_scan", "")).lower() in {"1", "true", "yes"}]
    priority = sorted(
        priority_rows,
        key=lambda row: (
            float(row.get("priority_score") or row.get("change_24h_pct") or 0),
            float(row.get("quote_volume_24h_usdt") or 0),
        ),
        reverse=True,
    )[:priority_limit]
    priority_ids = {id(row) for row in priority}

    discovery_limit = min(max(0, int(discovery_symbols)), max(0, max_symbols - len(priority)))
    discovery_rows = [
        row for row in ordered
        if id(row) not in priority_ids
        and str(row.get("discovery_scan", "")).lower() in {"1", "true", "yes"}
    ]
    discovery = sorted(
        discovery_rows,
        key=lambda row: (
            float(row.get("discovery_score") or row.get("change_24h_pct") or 0),
            float(row.get("quote_volume_24h_usdt") or 0),
        ),
        reverse=True,
    )[:discovery_limit]
    selected_ids = priority_ids | {id(row) for row in discovery}
    remaining_ordered = [row for row in ordered if id(row) not in selected_ids]

    core_count = min(
        max(1, core_symbols),
        max(0, max_symbols - len(priority) - len(discovery)),
        len(remaining_ordered),
    )
    rotating_count = max_symbols - len(priority) - len(discovery) - core_count
    by_source = {}
    source_order = []
    for row in remaining_ordered:
        source = row.get("exchange_source") or "default"
        if source not in by_source:
            by_source[source] = []
            source_order.append(source)

        by_source[source].append(row)

    if len(source_order) == 1:
        core = remaining_ordered[:core_count]
    else:
        core = []
        base_quota = core_count // len(source_order)
        remainder = core_count % len(source_order)
        for index, source in enumerate(source_order):
            quota = base_quota + (1 if index < remainder else 0)
            core.extend(by_source[source][:quota])
        seen = {id(row) for row in core}
        for row in remaining_ordered:
            if len(core) >= core_count:
                break
            if id(row) not in seen:
                core.append(row)
                seen.add(id(row))

    if rotating_count <= 0:
        return (priority + discovery + core)[:max_symbols]
    core_ids = {id(row) for row in core}
    pool = [row for row in remaining_ordered if id(row) not in core_ids]
    if not pool:
        return (priority + core)[:max_symbols]
    slots = max(1, (len(pool) + rotating_count - 1) // rotating_count)
    start = (int(slot) % slots) * rotating_count
    rotating = pool[start:start + rotating_count]
    if len(rotating) < rotating_count and len(pool) > rotating_count:
        rotating.extend(pool[:rotating_count - len(rotating)])
    return (priority + discovery + core + rotating)[:max_symbols]
