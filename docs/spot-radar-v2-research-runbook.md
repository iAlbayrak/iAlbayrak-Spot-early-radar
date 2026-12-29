# Spot Radar v2 — Manual Research Runbook

All commands below are manual, read-only research operations. They do not enable trading, Telegram, the legacy scanner or scheduled collection.

## 1. Install dependencies

```bash
python -m pip install -r requirements.txt
```

## 2. Collect public OHLCV for currently active USDT spot markets

```bash
python scripts/spot_radar_historical_collector_v2.py \
  --start 2024-01-01T00:00:00Z --end 2024-02-01T00:00:00Z \
  --top 100 --min-quote-volume 1000000 --timeframes 1h
```

The end is exclusive. The collector removes incomplete candles, audits duplicate/gap conditions and writes CSVs plus a manifest. It only discovers the currently active universe; historical OHLCV for today's active symbols remains survivorship-biased.

## 3. Begin a point-in-time universe archive

```bash
python scripts/spot_radar_universe_archive_v2.py
```

Run manually at repeated intervals and retain the resulting JSONL snapshots. They establish observed membership only from the first archived run onward. Missing symbols are not automatically delistings.

## 4. Capture sequenced spot depth and trades

```bash
python scripts/spot_radar_market_stream_v2.py --symbol BTCUSDT --duration-seconds 900
```

To capture the matching public USD-M forceOrder stream concurrently:

```bash
python scripts/spot_radar_market_stream_v2.py --symbol BTCUSDT --duration-seconds 900 --include-liquidations
```

A disconnect is recorded as a coverage gap. The recorder reconnects and resnapshots, but does not fill missing intervals. Binance forceOrder is not a complete historical liquidation tape.

## 5. Optional free on-chain sources

### Coin Metrics Community API

Configure `config/spot_radar_onchain_assets_v2.json` only after verifying the exact provider asset ID and canonical chain identity. Then:

```bash
python scripts/spot_radar_onchain_metrics_v2.py --start 2026-01-01 --end 2026-02-01
```

Only plain MVRV ratio is derived, and only if both market-cap and realized-cap metrics are returned. Historical rows fetched today are not PIT-backtest-safe.

### EVM holder concentration

Create a private local JSON config with:
- `rpc_url`: public HTTPS JSON-RPC endpoint
- `chain_id`: numeric chain ID
- `asset_identity`: `chain:<id>:contract:<lowercase-address>`
- `contract_address`: exact 20-byte token contract
- `deployment_block`: verified deployment block

Then run:

```bash
python scripts/spot_radar_evm_holder_snapshot_v2.py --config /path/to/token-rpc.json --end-block 12345678
```

The collector requires complete standard ERC-20 Transfer history from deployment and a matching on-chain `totalSupply()`. Unsupported/rebasing/reflection tokens or RPC-limited history must not be used.

## 6. Official catalysts and public social posts

The registries `config/spot_radar_catalyst_sources_v2.json` and `config/spot_radar_social_queries_v2.json` are intentionally empty. Add only verified official HTTPS domains, project IDs and exact asset identities.

```bash
python scripts/spot_radar_catalyst_feed_v2.py
python scripts/spot_radar_social_bluesky_v2.py
```

RSS/Atom events remain pending review. Bluesky is one public platform, not total social attention. Bot likelihood remains unknown.

## 7. Token unlock assessment

Provide manually reviewed official schedule records and separately observed historical float snapshots in a JSON file with `unlock_records` and `float_snapshots` arrays:

```bash
python scripts/spot_radar_unlock_schedule_v2.py \
  --records /path/to/reviewed-tokenomics.json \
  --decision-time-ms 1798761600000
```

The float denominator must have been observed no later than the decision time. No source schedule is preconfigured.

## 8. Walk-forward evaluation

Prepare one CSV per symbol with `timestamp,open,high,low,close,volume`, using consistent UTC millisecond candle timestamps. Select boundaries before inspecting results:

```bash
python scripts/spot_radar_walk_forward_v2.py \
  --input-dir data/spot_radar_v2_history \
  --timeframe 1h \
  --train-end 2025-01-01T00:00:00Z \
  --validation-end 2026-01-01T00:00:00Z \
  --test-end 2027-01-01T00:00:00Z
```

Forward labels crossing segment boundaries are purged. The report now includes BTC-based bull/bear/sideways/sharp-drawdown slices, per-engine target outcomes, missed +20% movers, candidate non-hit diagnostics, MFE/MAE and net R after fee/slippage assumptions. Include a BTCUSDT CSV at the same timeframe to enable regime attribution; otherwise regime is explicitly unknown. The evaluator does not repair survivorship bias or calibrate probabilities.

## 9. Offline legacy/v2 comparison

Provide normalized JSONL exports with exact `symbol`, `timeframe`, `decision_time_ms` keys:

```bash
python scripts/spot_radar_shadow_compare_v2.py \
  --legacy-jsonl data/legacy_decisions.jsonl \
  --v2-jsonl data/v2_decisions.jsonl
```

The comparator performs exact timestamp joins only. It does not connect to the live scanner or send alerts.

## Data integrity rules

- Unknown is not zero.
- No current metric or current token mapping is backfilled into historical decisions.
- No price proxy is substituted for MVRV/SOPR, whale flows, liquidations or token unlocks.
- Every source retains asset identity and timestamps.
- Unit tests validate code paths, not live endpoint availability or strategy performance.
- Keep all outputs in research storage until point-in-time coverage, survivorship and out-of-sample validation are demonstrated.


## 10. Inventory Binance public historical kline archives (manual)

```bash
python scripts/spot_radar_binance_archive_index_v2.py \\
  --symbols BTCUSDT,ETHUSDT --intervals 1h 4h \\
  --start 2024-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \\
  --kind monthly --output reports/spot_radar_v2_binance_explicit_archive_manifest.json
```

This constructs candidate official file URLs for the exact symbols and date range; it does not list the underlying bucket, verify that files exist, or prove historical market membership/delisting. Each candidate remains unverified until the downloader successfully fetches its ZIP and matching SHA-256 sidecar. Use only documented `data.binance.vision` URLs; do not use direct S3 listing.


## 11. Download and checksum-verify archive candles (manual)

First build the archive inventory:
```bash
python scripts/spot_radar_binance_archive_index_v2.py \\
  --symbols BTCUSDT,ETHUSDT --intervals 1h 4h \\
  --start 2024-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \\
  --kind monthly --output reports/spot_radar_v2_binance_explicit_archive_manifest.json
```

Then download a bounded, explicitly selected sample:
```bash
python scripts/spot_radar_binance_archive_downloader_v2.py \
  --index reports/spot_radar_v2_binance_explicit_archive_manifest.json \
  --symbols BTCUSDT,ETHUSDT --intervals 1h 4h \
  --start 2024-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \
  --kind monthly --output-dir data/spot_radar_v2_binance_archive
```

The downloader requires the matching SHA-256 `.CHECKSUM` sidecar for every ZIP, validates the 12-column Binance spot kline CSV, retains actual quote volume and trade count, and writes a manifest. Begin with a small symbol/date sample before a broad backfill. Review `failed_archives`, `gap_count`, duplicate counts and CSV ranges. Never replay failed or checksum-unverified files. Use monthly or daily archives in separate runs; they overlap.


## 12. Build conservative historical universe evidence

After checksum-verified archive CSVs have been downloaded and audited:
```bash
python scripts/spot_radar_historical_universe_v2.py \
  --input-dir data/spot_radar_v2_binance_archive \
  --interval 1h \
  --lifecycle-jsonl config/spot_radar_reviewed_lifecycle_v2.jsonl
```

The optional `--lifecycle-jsonl` argument can point to a locally maintained JSONL file containing one manually reviewed official Binance event per line. No prefilled lifecycle file is included. Do not mark an event verified until the original announcement, exact symbol and effective timestamp have been checked. The resolver treats missing candles as unknown, not inactive or delisted. This evidence file is an audit input; it does not automatically authorize production eligibility or alter the legacy scanner.


## 13. Live archive smoke-test result

A one-off, bounded GitHub Actions check fetched the public BTCUSDT 1h January 2024 monthly archive and SHA-256 sidecar. Verified result: 744 candles, checksum passed, zero gaps and zero invalid rows. This is a single-symbol/source-format check only; it is not a broad historical download or performance validation.


**Binance access-path note:** use only the documented `data.binance.vision` download URLs and Binance's official helper-script approach. The official Binance Public Data repository says direct S3 bucket listing is not a supported endpoint (issue #511); this research tool creates explicit file URL candidates and does not enumerate the bucket. Every candidate must be downloaded and SHA-256 verified before it can be used.

## 14. Build a bounded archive plan from today's liquid USDT universe

For a reproducible *current-universe sample* (not a historical-universe reconstruction), query Binance public `exchangeInfo` and rolling `ticker/24hr`, select the top liquid active Spot USDT markets, then build monthly archive URL candidates:

```bash
python scripts/spot_radar_current_universe_archive_plan_v2.py \
  --start 2024-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \
  --intervals 1h --top 20 --min-quote-volume 1000000 \
  --output reports/spot_radar_v2_current_universe_archive_plan.json
```

The selection snapshot records its observation time, exact selected symbols, rolling 24h quote volume, exchange trading/Spot eligibility and any supplied onboard date. The plan keeps the archive manifest fields at the top level, so it can be passed directly to `spot_radar_binance_archive_downloader_v2.py --index reports/spot_radar_v2_current_universe_archive_plan.json`. The generated archive URLs are still unverified candidates; the downloader must verify each official `.CHECKSUM` file. This selection is deliberately bounded, but **today's top-volume universe creates survivorship and liquidity-selection bias**. It must not be used as proof of a survivorship-free backtest universe or as a substitute for archived historical exchange membership.

## 15. Bounded public archive sample workflow

A one-off, push-triggered research workflow requests five explicit Binance Spot symbols (BTCUSDT, ETHUSDT, BNBUSDT, SOLUSDT, XRPUSDT), monthly 1h archives for 2025, and each archive's official SHA-256 sidecar. It uploads the plan, CSVs and audit manifest as a 14-day GitHub Actions artifact. It has no schedule and does not contact Telegram or any trading endpoint.

This is a representative, deliberately bounded sample—not a point-in-time historical universe. The symbols are fixed in the workflow and their 2025 exchange membership must not be assumed from today's status. Missing files are recorded as failures/unknown; they are not treated as delisting evidence.

The separate current-universe planner queries Binance `exchangeInfo` and `ticker/24hr`. Some hosted runner regions may receive HTTP 451 from Binance API endpoints. If that happens, do not silently substitute a proxy or fabricate a universe: use an explicitly documented symbol list for a bounded archive sample, or run the current-universe planner from a permitted environment and preserve its observation timestamp.

The bounded sample workflow now also runs:
- a descriptive multi-symbol batch replay against the 5-symbol 2025 sample, with next-bar-open entry, stop-first same-bar handling, 168-hour outcome horizon, 2x decision ATR stop, and 0.1% fee + 0.1% slippage per side;
- a time-purged 2025 train/validation/test evaluation (train ends 2025-05-01, validation ends 2025-09-01, test ends 2026-01-01) using the same 1h data and 168-hour outcome horizon.

These are initial research measurements only. The sample is selected by a fixed large-cap basket, not a point-in-time full universe. One calendar year and five symbols cannot establish cross-cycle robustness or validate broad altcoin discovery. Inspect the generated reports, symbol-level data audits, candidate rates, +10/+20/+30 target metrics, and engine-specific results before considering any further expansion. Do not call any of these rates calibrated probabilities.


## 16. Three-year all-active-Spot historical research set (manual, broad)

Create a dated manifest for every currently trading Binance Spot pair across all quote assets. The three-year window below is inclusive at the start and exclusive at the end:

```bash
python scripts/spot_radar_current_universe_archive_plan_v2.py \
  --start 2023-12-29T00:00:00Z --end 2026-12-29T00:00:00Z \
  --intervals 1h --all-spot \
  --output reports/spot_radar_v2_all_spot_3y_manifest.json
```

This does not impose a top-N or volume cutoff. It is a snapshot of today's active pairs, not a historical universe. Archive candidates are not data until the downloader retrieves each ZIP and its official SHA-256 sidecar. For a complete current-universe backfill, omit `--symbols` so the downloader selects all symbols in the manifest:

```bash
python scripts/spot_radar_binance_archive_downloader_v2.py \
  --index reports/spot_radar_v2_all_spot_3y_manifest.json \
  --intervals 1h --start 2023-12-29T00:00:00Z \
  --end 2026-12-29T00:00:00Z --kind monthly \
  --output-dir data/spot_radar_v2_all_spot_3y
```

The full manifest may contain many thousands of archive objects. Start with a small symbol/date subset, inspect failed archives, checksum results, candle gaps and storage requirements, then expand in batches. Do not run the full backfill inside a short GitHub Actions job or treat an incomplete run as a complete universe. Keep raw manifests and audit outputs with the resulting CSVs.

The all-active scanner itself is separate and has no development cap unless `--max-symbols` is supplied:

```bash
python scripts/binance_spot_full_universe_scan.py \
  --timeframes 5m 15m 1h 4h \
  --candle-limit 300 --deep-candidate-limit 100 \
  --output-dir reports/spot_radar_full_universe
```

The broad OHLCV pass covers every active Spot pair; the deep-candidate limit only controls expensive order-book enrichment and does not filter the scan universe. Trade samples are attempted for every symbol on the shortest timeframe, but they are current snapshots, not historical flow.

### Historical/delisted-asset limitation

No supported public bucket-listing endpoint is used. The archive builder only constructs explicit documented file URLs for symbols supplied by the current universe snapshot or an operator-reviewed historical symbol list. Historical candle presence is positive evidence that a market traded at that time; missing files are not proof of delisting. Build a separate reviewed list from official Binance listing/delisting announcements and feed those exact symbols into the manifest. Until this is done, the three-year current-symbol replay remains survivorship-biased and must be labeled as such.

### Reading the research report

- `by_market_regime`: BTC regime attribution at the decision timestamp; regimes use only benchmark candles at or before that time.
- `by_engine_deduplicated_episodes`: per-engine signal episodes with a 24-bar per-symbol cooldown; each engine needs at least 200 such episodes before it passes the minimum research-review sample gate. This reduces repeated-bar inflation but does not guarantee statistical independence.
- `missed_opportunities`: baseline +20% target-before-stop events that did not receive a candidate at that decision time.
- `candidate_false_alarm_diagnostics`: candidate decisions that failed to reach +20% before stop within the forward horizon. This is objective-specific, not a universal alert-quality verdict.
- `mean_net_r` / `median_net_r`: realized or horizon mark-to-market return after assumed round-trip costs, divided by the initial stop distance.
- `mfe_pct` / `mae_pct`: maximum favorable/adverse excursion; target-specific MFE/MAE is capped at the target/stop/horizon exit point.

The current walk-forward stop is an experimental 2x decision-time ATR stop, not a claim that this is the final production stop. Run alternative stop assumptions as separate experiments and compare them on the same symbols, timestamps, costs and untouched test period. Do not tune on the final test period.


## Full-universe live scanner batching

The primary scanner now discovers the merged eligible crypto Spot universe from both configured exchanges and walks it in deterministic batches. `scan_batch_size` defaults to 250 only as a per-run throughput guard; it is not a universe-size limit. The default batch size is 600; an eligible universe up to 600 symbols is covered in one healthy run, while larger universes continue in subsequent batches. The workflow timeout is 45 minutes, but exchange rate limits and runtime still need live measurement. The persisted cursor advances only after a healthy run (at least 90% of the batch completes), so an unhealthy run retries the same batch. The stable ordering is venue plus symbol, not mutable daily volume rank.

The existing analysis still fetches 1h, 4h and 1d closed candles for each symbol in the current batch. This first implementation prioritizes guaranteed eventual coverage over adding a more complex multi-stage cache. The 20-minute Actions timeout and venue rate limits remain operational constraints; tune `scan_batch_size` only after measuring real batch runtime and API error rates. The full universe is not claimed to be scanned in a single workflow run.
