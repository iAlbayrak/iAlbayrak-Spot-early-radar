"""Free Coin Metrics Community API adapter for supported on-chain market-cap metrics.

Only exact, preconfigured provider asset IDs and canonical chain identities are
accepted. MVRV is derived only when both market-cap and realized-cap metrics are
actually returned. SOPR, whale labels and exchange flows are not fabricated.
Historical API backfills are marked late-observed and are not PIT-backtest-safe.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


BASE_URL = "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
SUPPORTED_DERIVATIONS = {"mvrv_ratio": ("CapMrktCurUSD", "CapRealUSD")}


def derive_mvrv_ratio(row: dict) -> float | None:
    try:
        market_cap = float(row["CapMrktCurUSD"])
        realized_cap = float(row["CapRealUSD"])
    except (KeyError, TypeError, ValueError):
        return None
    if market_cap < 0 or realized_cap <= 0:
        return None
    return market_cap / realized_cap


def normalize_metric_rows(asset_config: dict, rows: list[dict], observed_at_ms: int) -> list[dict]:
    output = []
    for row in rows:
        timestamp = row.get("time")
        try:
            as_of_ms = int(datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")).timestamp() * 1000)
        except (TypeError, ValueError, OverflowError):
            continue
        values = {}
        for metric in ("CapMrktCurUSD", "CapRealUSD", "SplyCur", "PriceUSD"):
            raw = row.get(metric)
            try:
                values[metric] = float(raw) if raw not in (None, "") else None
            except (TypeError, ValueError):
                values[metric] = None
        mvrv = derive_mvrv_ratio(row)
        output.append({
            "schema_version": "1.0.0",
            "source": "coinmetrics_community_api",
            "source_url": BASE_URL,
            "provider_asset_id": asset_config["provider_asset_id"],
            "asset_identity": asset_config["asset_identity"],
            "metric_time": timestamp,
            "as_of_ms": as_of_ms,
            "observed_at_ms": int(observed_at_ms),
            "publication_time_ms": None,
            "publication_time_status": "not_exposed_by_endpoint",
            "metrics": values,
            "derived": {
                "mvrv_ratio": mvrv,
                "methodology": "CapMrktCurUSD / CapRealUSD; no z-score or SOPR inferred",
                "methodology_version": "coinmetrics_cap_ratio_v1",
            },
            "availability": {
                "mvrv_ratio": "available" if mvrv is not None else "unknown_missing_source_metrics",
                "sopr": "unknown_not_provided",
                "whale_balances": "unknown_not_provided",
                "exchange_netflow": "unknown_not_provided",
            },
            "historical_pit_eligible": False,
            "pit_warning": "API historical rows were retrieved at observed_at_ms; no historical publication-time archive is provided.",
        })
    return output


def fetch_metrics(asset: str, start_time: str, end_time: str, opener=None) -> dict:
    params = urllib.parse.urlencode({
        "assets": asset,
        "metrics": "CapMrktCurUSD,CapRealUSD,SplyCur,PriceUSD",
        "frequency": "1d",
        "start_time": start_time,
        "end_time": end_time,
    })
    url = BASE_URL + "?" + params
    request = urllib.request.Request(url, headers={"User-Agent": "SpotRadarResearch/2.0"})
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise RuntimeError(f"unexpected Coin Metrics response for asset={asset}")
    return payload


def collect(config: dict, start_time: str, end_time: str, observed_at_ms: int, fetcher=fetch_metrics) -> dict:
    records = []
    errors = []
    for asset in config.get("assets", []):
        try:
            if not asset.get("provider_asset_id") or ":" not in str(asset.get("asset_identity", "")):
                raise ValueError("provider asset id and canonical chain identity are required")
            payload = fetcher(asset["provider_asset_id"], start_time, end_time)
            rows = normalize_metric_rows(asset, payload["data"], observed_at_ms)
            records.extend(rows)
            if not rows:
                errors.append({"asset_identity": asset["asset_identity"], "status": "no_supported_rows_returned"})
        except Exception as exc:
            errors.append({"asset_identity": asset.get("asset_identity"), "error": str(exc)})
    return {
        "source": "coinmetrics_community_api",
        "observed_at_ms": int(observed_at_ms),
        "record_count": len(records),
        "records": records,
        "errors": errors,
        "limitations": [
            "Community API asset/metric coverage is provider-dependent and must be measured per configured asset.",
            "MVRV ratio is only a market-cap / realized-cap ratio; this adapter does not calculate MVRV Z-score.",
            "SOPR, labeled whale balances and exchange netflows are not provided by this adapter.",
            "Historical backfilled rows are not point-in-time safe because historical publication/revision timestamps are unavailable.",
            "No missing metric is substituted with zero or a price-only proxy.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect free Coin Metrics Community on-chain metrics")
    parser.add_argument("--config", default="config/spot_radar_onchain_assets_v2.json")
    parser.add_argument("--start", required=True, help="UTC date YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="UTC date YYYY-MM-DD (exclusive)")
    parser.add_argument("--output", default="data/spot_radar_v2_onchain/coinmetrics.jsonl")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / args.config).read_text(encoding="utf-8"))
    result = collect(config, args.start, args.end, int(time.time() * 1000))
    path = root / args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for record in result["records"]:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "records"} | {"output": str(path)}, indent=2))


if __name__ == "__main__":
    main()
