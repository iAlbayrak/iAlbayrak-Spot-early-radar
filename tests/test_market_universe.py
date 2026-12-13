import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from market_universe import is_leveraged_product, is_non_crypto_wrapped_symbol, non_crypto_exclusion_reason, select_rotating_scan_universe


def test_tokenized_equity_suffix_is_excluded_but_crypto_tickers_are_kept():
    for symbol in ("NVDAON/USDT", "CPNGON/USDT", "UNGON/USDT", "QQQON/USDT"):
        assert is_non_crypto_wrapped_symbol(symbol)
    for symbol in ("NEON/USDT", "ELON/USDT", "SOON/USDT", "MON/USDT", "AUCTION/USDT", "IGNITION/USDT"):
        assert not is_non_crypto_wrapped_symbol(symbol)


def test_fiat_and_non_on_tokenized_stock_wrappers_are_excluded():
    for symbol in ("MXN/USDT", "TRY/USDT", "EUR/USDT", "AMZNX/USDT", "AAPLX/USDT"):
        assert is_non_crypto_wrapped_symbol(symbol)


def test_reported_eul_and_fight_assets_are_not_blocked_by_symbol_filters():
    for symbol in ("EUL/USDT", "FIGHT/USDT", "EVAA/USDT", "EVA/USDT"):
        assert not is_non_crypto_wrapped_symbol(symbol)
        assert not is_leveraged_product(symbol)


def test_non_crypto_exclusion_reason_is_auditable_and_preserves_real_crypto_tickers():
    assert non_crypto_exclusion_reason("EUR/USDT") == "fiat_base"
    assert non_crypto_exclusion_reason("AAPLX/USDT") == "explicit_non_crypto_wrapper"
    assert non_crypto_exclusion_reason("NVDAON/USDT") == "known_equity_on_suffix"
    assert non_crypto_exclusion_reason("EUL/USDT") is None
    assert non_crypto_exclusion_reason("FIGHT/USDT") is None
    assert non_crypto_exclusion_reason("EVAA/USDT") is None


def test_commodity_wrappers_are_excluded():
    assert is_non_crypto_wrapped_symbol("PAXG/USDT")
    assert is_non_crypto_wrapped_symbol("GOLD(XAUT)/USDT")
    assert is_non_crypto_wrapped_symbol("METAX/USDT")


def test_rotating_universe_keeps_core_and_cycles_remaining_symbols():
    rows = [{"symbol": f"C{i}/USDT"} for i in range(650)]
    first = select_rotating_scan_universe(rows, max_symbols=250, core_symbols=100, slot=0)
    second = select_rotating_scan_universe(rows, max_symbols=250, core_symbols=100, slot=1)
    assert len(first) == 250
    assert len(second) == 250
    assert [r["symbol"] for r in first[:100]] == [r["symbol"] for r in second[:100]]
    assert set(r["symbol"] for r in first[100:]).isdisjoint(r["symbol"] for r in second[100:])


def test_known_gate_equity_wrappers_are_excluded_from_crypto_universe():
    for symbol in ("JNJG/USDT", "WMTG/USDT", "AAPLG/USDT", "AMATG/USDT", "ORCLG/USDT", "MSFTG/USDT", "XGOOGL/USDT", "AVGO/USDT", "MRVL/USDT", "AVGOK/USDT"):
        assert is_non_crypto_wrapped_symbol(symbol)



def test_gate_tokenized_equity_aliases_seen_in_live_radar_are_excluded():
    for symbol in (
        "XMRVL/USDT", "XTQQQ/USDT", "INTCG/USDT", "MRVLG/USDT",
        "AVGOG/USDT", "TQQQG/USDT", "TSLAG/USDT", "DELLG/USDT",
        "XQQQ/USDT", "XINTC/USDT", "XAVGO/USDT", "XTSLA/USDT",
        "GOOGLG/USDT", "QQQG/USDT", "XAMZN/USDT", "AMZNG/USDT",
        "XNVDA/USDT", "XAAPL/USDT", "AMDG/USDT", "XAMD/USDT", "NVDAG/USDT",
    ):
        assert is_non_crypto_wrapped_symbol(symbol)


def test_equity_metadata_is_checked_without_rejecting_ordinary_spot_metadata():
    assert is_non_crypto_wrapped_symbol(
        "ABC/USDT", {"spot": True, "info": {"assetType": "equity_token"}}
    )
    assert is_non_crypto_wrapped_symbol(
        "XYZ/USDT", {"spot": True, "info": {"productType": "ETF"}}
    )
    assert not is_non_crypto_wrapped_symbol(
        "NEON/USDT", {"spot": True, "info": {"productType": "spot"}}
    )


def test_equity_alias_filter_preserves_short_and_known_crypto_tickers():
    for symbol in (
        "C/USDT", "V/USDT", "LI/USDT", "MA/USDT", "ANT/USDT",
        "ONG/USDT", "QNT/USDT", "QNTG/USDT", "MOG/USDT", "YGG/USDT",
        "ZIG/USDT", "DOG/USDT", "ERG/USDT", "XLM/USDT", "XRP/USDT",
        "XTZ/USDT", "XCN/USDT", "XAI/USDT", "XEM/USDT",
    ):
        assert not is_non_crypto_wrapped_symbol(symbol)


def test_additional_live_audit_stock_aliases_are_excluded():
    for symbol in (
        "ABBVG/USDT", "COING/USDT", "CRCLG/USDT", "CRWVG/USDT",
        "SNDKG/USDT", "SOXLG/USDT", "SPYG/USDT", "VOOG/USDT",
        "XCRCL/USDT", "XIREN/USDT", "XNBIS/USDT", "XNVDL/USDT",
        "XAMC/USDT", "XFLY/USDT", "XMSTU/USDT",
        "XSOXL/USDT", "XEWY/USDT", "XKORU/USDT", "XSMH/USDT",
    ):
        assert is_non_crypto_wrapped_symbol(symbol)


def test_leveraged_spot_tokens_are_excluded_without_rejecting_normal_crypto():
    for symbol in ("FARTCOIN5L/USDT", "TRUMP3L/USDT", "ZEC5L/USDT", "UNI5L/USDT", "PUMP3L/USDT", "BTC2S/USDT"):
        assert is_leveraged_product(symbol)
    for symbol in ("BTC/USDT", "ETH/USDT", "FIGHT/USDT", "PUMP/USDT", "UP/USDT", "DOGE/USDT"):
        assert not is_leveraged_product(symbol)


def test_up_down_and_bull_bear_suffixes_need_known_underlying_or_metadata():
    for symbol in ("BTCUP/USDT", "ETHDOWN/USDT", "SOLBULL/USDT", "XRPBEAR/USDT"):
        assert is_leveraged_product(symbol)
    assert not is_leveraged_product("PICKUP/USDT")
    assert is_leveraged_product("ODD/USDT", {"info": {"productType": "leveraged token"}})


def test_spot_margin_leverage_metadata_does_not_exclude_real_spot_assets():
    # Spot markets may expose margin leverage limits. Those are not leveraged tokens.
    for symbol in ("EUL/USDT", "EVAA/USDT", "VANA/USDT", "HFT/USDT", "VET/USDT"):
        market = {
            "spot": True,
            "leverage": 10,
            "info": {"leverage": "10", "leverage_ratio": "10", "productType": "spot"},
        }
        assert not is_leveraged_product(symbol, market)


def test_explicit_leveraged_product_metadata_still_excludes_token():
    assert is_leveraged_product("ABC/USDT", {"info": {"isLeveraged": True}})
    assert is_leveraged_product("ABC/USDT", {"info": {"productType": "leveraged token"}})
    assert is_leveraged_product("ABC/USDT", {"info": {"description": "3x Long token"}})

def test_discovery_lane_is_separate_and_keeps_the_full_250_symbol_budget():
    rows = []
    for i in range(500):
        rows.append({
            "symbol": f"C{i}/USDT", "exchange_source": "okx",
            "quote_volume_24h_usdt": 1_000_000 - i,
            "priority_scan": i < 80,
            "priority_score": 100 - i if i < 80 else 0,
            "discovery_scan": 80 <= i < 140,
            "discovery_score": 200 - i if 80 <= i < 140 else 0,
        })
    selected = select_rotating_scan_universe(
        rows, max_symbols=250, core_symbols=100, slot=0,
        priority_symbols=60, discovery_symbols=20,
    )
    assert len(selected) == 250
    assert all(bool(row["priority_scan"]) for row in selected[:60])
    # Selection order is priority(60), core(100), discovery(20), rotation(70).
    # Core/rotation may independently contain other rows marked as movers.
    assert all(bool(row["discovery_scan"]) for row in selected[160:180])


def test_non_crypto_share_aliases_from_live_audit_are_excluded():
    for symbol in ("SAMSUNGG/USDT", "SLVON/USDT"):
        assert is_non_crypto_wrapped_symbol(symbol)
