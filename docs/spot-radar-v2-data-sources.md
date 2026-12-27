# Spot Radar v2 — Data Source and Adapter Status

**Status date:** 2026-12-27  
**Operating mode:** read-only research. No API keys, account endpoints, order placement, Telegram or scheduled activation.

## Implemented public adapter

### CCXT public spot adapter

File: `scripts/spot_radar_exchange_adapter_v2.py`

- Default venue: Binance spot public market data through CCXT.
- Market universe: active USDT spot markets; 24h quote-volume filter and top-N rotation.
- OHLCV: 5m, 15m, 1h and 4h closed candles. The currently open candle is excluded.
- Trade flow: recent public trade sample; Binance aggressor side is derived from the raw `m` / `isBuyerMaker` flag. Generic CCXT `side` is not trusted as aggressor side. Trades are clipped to the latest closed-candle decision time.
- Order book: best bid/ask, spread in basis points, bid/ask quote depth inside ±1% and ±2%, and depth imbalance. Depth bands are anchored to book mid-price.
- Failure behavior: per-symbol errors are retained in the report; absent or unverified inputs remain unknown.

Example (manual, read-only):
```bash
python scripts/spot_radar_exchange_adapter_v2.py --exchange binance --top 25 --min-quote-volume 1000000
python scripts/spot_radar_exchange_adapter_v2.py --symbol BTC/USDT --timeframes 5m 15m 1h 4h
```

Output default: `reports/spot_radar_v2_public_snapshot.json`.

### Important measurement limits

- CCXT unified OHLCV does not expose Binance kline quote-volume and trade-count fields in this adapter. Per-candle quote volume is currently estimated as close × base volume; it is explicitly marked as estimated. Trade-count anomaly is unknown, not fabricated.
- Recent public trades are a bounded sample, not historical tick reconstruction. Current CVD can therefore be used only as a recent-flow snapshot, not as a long-horizon cumulative series.
- A current order-book snapshot cannot establish spoofing/cancel-to-fill behavior. That requires sequenced depth updates and trades over time.
- The adapter is a manual research collector. It is not connected to the legacy live scanner, Telegram or scheduled workflows.

## Accepted concepts still deferred for verified free/public sources

| Data family | Intended public source / approach | Status and limitation |
|---|---|---|
| MVRV Z-score, SOPR | Chain-specific raw on-chain history and transparent realized-cap / spent-output methodology | Deferred. No universal free endpoint with broad, consistent, point-in-time asset coverage established. Never substitute a market-price proxy. |
| Whale balances, exchange netflow/reserves | Chain RPC/indexer plus independently maintained exchange-address labels | Deferred. Address attribution and historical labels must be versioned; unlabeled transfers are not exchange flows. |
| Float and unlock schedules | Official project tokenomics / vesting contracts and timestamped unlock calendars | Deferred. Requires token/contract mapping, recipient categories and historical snapshots. |
| Social attention | Public platform APIs or accessible public posts with author-level deduplication | Deferred. No scraping bypass, paid dependency or bot-count guess. |
| Verified catalysts | Official project, exchange, regulator and governance announcements | Deferred pending source registry, event timestamps and novelty deduplication. |
| Derivatives OI/funding/liquidations | Public perpetual-market endpoints with explicit contract mapping | Deferred from the spot adapter. Must remain a separate context adapter; no spot symbol is assumed to map to one perpetual contract. |
| DEX pools/holders/contract risks | Public chain RPC and DEX/pool APIs with chain+contract identity | Deferred. Separate universe and calibration; never mix CEX and DEX denominators. |
| Protocol revenue / TVL | Public protocol analytics endpoints, only after protocol/token identity and token value-capture mapping | Deferred. TVL alone is not token valuation. |
| GitHub developer continuity | Public GitHub API with repository identity, bot/fork filtering and historical snapshots | Deferred. Raw commit counts are not developer health. |
| Sector breadth | Versioned asset-to-sector mapping and point-in-time spot prices | Deferred. No guessed sector membership. |

## Threshold experiments, not fixed gates

The research config retains quote-volume experiments at $1m, $10m and $15m 24h USDT; RVOL multipliers 1.5x, 2x, 2.5x and 3x; and breakout lookbacks 20/48/96 closed bars. They are not universal eligibility rules. Report results by liquidity bucket, venue and regime.

## Release gates

1. Validate public adapter timestamps, symbol mapping, rate limits and missing-data behavior.
2. Preserve raw source timestamps and source/venue identifiers.
3. Build a historical point-in-time universe including delisted symbols where possible.
4. Use one shared feature and discovery path for replay and future live observation.
5. Run baseline, per-engine, combination and feature-family ablations.
6. Walk-forward and untouched out-of-sample testing across multiple regimes.
7. Do not display probabilities or enable production alerts until calibration and false-positive cost are demonstrated.


## Optional public derivatives context adapter

File: `scripts/spot_radar_derivatives_adapter_v2.py`

- Uses a separate CCXT Binance USD-M perpetual public market instance.
- Resolves a contract only when base, quote and settlement match exactly and the match is unique.
- Fetches open interest and funding where the venue exposes the public endpoints; optional long/short ratio and OI history are reported only when supported.
- Liquidations remain unknown in this adapter; no inferred liquidation feed is substituted.
- Spot/perpetual mapping failures remain unknown. These values are contextual only and are not used as standalone directional signals.

Manual example:
```bash
python scripts/spot_radar_exchange_adapter_v2.py --symbol BTC/USDT --with-derivatives
```


## BTC/ETH regime and relative strength

The spot adapter now fetches closed BTC/USDT and ETH/USDT benchmark candles once per requested timeframe and reuses them across the selected universe. It reports each asset's 24-bar return relative to BTC, BTC close vs EMA50/EMA200 when enough history exists, and ETH relative strength vs BTC. Sector breadth remains explicitly unknown until a versioned point-in-time sector mapping is available. These are context fields, not hard eligibility gates.


## Shared point-in-time historical replay

File: `scripts/spot_radar_v2_replay.py`

The replay iterates decision candles and passes only the historical prefix through the same `build_research_snapshot` function used by the public adapter. It enters at the next candle open, then measures +10/+20/+30 outcomes with stop-first same-bar handling and fees/slippage. It compares fixed decision-time ATR stops, structural prior-20-bar support stops and causal dynamic ATR trails at 1.5x/2x/2.5x/3x. The trailing stop applied to each bar uses only the previous bar's ATR and prior high-water mark. All stop models are experimental; none is a validated production stop.

Example:
```bash
python scripts/spot_radar_v2_replay.py --input data/BTC_USDT_1h.csv --symbol BTC/USDT --timeframe 1h --lookahead-bars 168 --stop-atr-multiple 2.0
```

This is a single-file/single-symbol replay primitive, not yet a broad point-in-time exchange-universe backtest. It does not yet inject historical trades, historical L2, tokenomics or news snapshots; those features remain unknown in replay rather than being backfilled from today's data.


## Separate DEX pool adapter

File: `scripts/spot_radar_dex_adapter_v2.py`

- Public DexScreener token-pairs endpoint; no API key.
- Requires explicit chain ID and token contract address; no ticker-only lookup or CEX/DEX symbol guessing.
- Aggregates pool count, liquidity, 24h volume, buy/sell transaction counts, top-pool liquidity concentration, pool age and FDV/market cap where returned.
- Holder distribution, organic-user quality, contract security and deployer risk remain unknown; the pool endpoint does not prove those properties.
- DEX data is kept in a separate universe and must be calibrated separately from centralized-exchange spot markets.


## Public DEX contract-risk flags

File: `scripts/spot_radar_contract_risk_adapter_v2.py`

- Queries GoPlus public token-security endpoint for explicitly mapped EVM chains (Ethereum, BNB Chain, Polygon, Arbitrum, Optimism, Base and Avalanche).
- Returns provider-reported honeypot, open-source, proxy, mintability, owner-control and tax fields where present.
- Unsupported chains or missing provider fields remain unknown.
- A clean set of returned flags is **not** a safety guarantee, independent audit or proof that a token cannot be rugged. The DEX candidate must retain the provider/source and timestamp and still undergo independent review.


Combined DEX orchestration: `scripts/spot_radar_dex_research_v2.py` calls the DexScreener pool adapter and GoPlus contract-risk adapter independently. A timeout or missing response from one provider does not erase the other provider's result; each side retains its own availability state.


## Deferred data readiness registry and point-in-time validation

Machine-readable registry: `config/spot_radar_deferred_data_sources_v2.json`.

It records the exact unresolved fields, acceptable source classes, identity keys, point-in-time requirements, prohibited substitutions and validation gates for on-chain MVRV/SOPR/whale/exchange flows; unlock/float/holder data; social/catalyst data; liquidation events; sequenced orderbooks; historical/delisted universe; and legacy integration. These families remain deferred until source and historical coverage are demonstrated. The registry is not a claim that the feeds have been implemented.

### Provenance guard

File: `scripts/spot_radar_point_in_time_records_v2.py`.

External observations must include feature, asset identity, source, observed time, as-of time and availability status. Future-dated observations are rejected. Stale and unknown values are not passed through as numeric zero or boolean false. Derived on-chain features can carry methodology version and raw source reference. This is a validation seam, not a data provider.

### Legacy scanner bridge

File: `scripts/spot_radar_legacy_bridge_v2.py`.

A read-only bridge maps the legacy scanner's `ts` OHLCV frame into the v2 shared pipeline. It rejects future candles and insufficient history. It does not change the legacy scanner, notifier, workflows or live behavior. Production/shadow integration remains a separate release gate requiring explicit approval.


## Public historical OHLCV collector (research-only)

File: `scripts/spot_radar_historical_collector_v2.py`.

The collector paginates public CCXT OHLCV from an explicit UTC start to an exclusive end, removes still-open candles, deduplicates timestamps, detects missing intervals, and writes CSV series plus a JSON manifest. It also records a timestamped snapshot of the currently active USDT spot universe. It uses public market endpoints only and has no credentials, order execution, scheduler or Telegram integration.

Example (manual run only):
```bash
python scripts/spot_radar_historical_collector_v2.py \
  --start 2024-01-01T00:00:00Z --end 2024-02-01T00:00:00Z \
  --top 100 --min-quote-volume 1000000 --timeframes 1h 4h
```

Important limitation: a current active-universe snapshot does not establish which instruments were listed at an earlier historical date and cannot recover delisted coins. Fetching old OHLCV for today's active symbols remains survivorship-biased. The manifest states this explicitly; no historical universe or delisted-asset coverage claim is made. For a defensible universe backtest, dated membership snapshots and delisting effective times must be collected/verified independently and replayed as-of each historical date.


## Manual sequenced market-stream recorder (research-only)

File: `scripts/spot_radar_market_stream_v2.py`.

- Records Binance Spot `@depth@100ms` diff-depth updates and `@aggTrade` executions to JSONL.
- Captures a REST depth snapshot after the websocket connection opens, then applies updates with update-ID continuity checks. Stale updates are ignored; sequence gaps are recorded and trigger a fresh snapshot.
- Persists the full sorted snapshot and raw depth deltas so a later deterministic book replay is possible.
- Optionally records the Binance USD-M `@forceOrder` stream for the exact supplied contract. This is a live observation stream only, not historical liquidation backfill; Binance's public stream is sampled/aggregated and must not be treated as a complete liquidation tape.
- Every event retains exchange event time and local receive time. A recorder outage means no data exists for that interval.

Manual example (not scheduled or activated):
```bash
python scripts/spot_radar_market_stream_v2.py --symbol BTCUSDT --duration-seconds 900 --include-liquidations
```

The recorder requires the free `websocket-client` dependency and public network access. No API key, private endpoint, order execution, Telegram or automated service is used. Unit tests validate the sequence reducer and event normalization; they do not prove that a live websocket session has been run or that historical coverage exists.


## Point-in-time exchange universe archive

File: `scripts/spot_radar_universe_archive_v2.py`.

This manual collector archives public Binance `exchangeInfo` snapshots with exact venue instrument IDs, observed timestamps, spot eligibility and exchange status. It compares consecutive snapshots and records first-seen/status-change/absence events. **Absence is never automatically labeled delisting.** Membership queries resolve only from the latest snapshot at or before the requested decision time; missing coverage returns unknown.

Official listing/delisting announcements can be normalized through `validate_official_lifecycle_event`, which requires an HTTPS source, publication/effective/observation timestamps and evidence text. Imported announcements remain `verified=false` until independently reviewed. The tool does not scrape announcements or infer effective dates.

Manual archive command:
```bash
python scripts/spot_radar_universe_archive_v2.py
```

Repeated manual runs create the dated archive needed for future point-in-time universe membership. This cannot reconstruct snapshots from before collection began. Delisted-asset coverage remains incomplete until verified historical snapshots or official event records are imported.


## Official catalyst RSS/Atom ingestion (source registry required)

Files: `scripts/spot_radar_catalyst_feed_v2.py` and `config/spot_radar_catalyst_sources_v2.json`.

The manual ingester supports RSS and Atom feeds only after a source is explicitly configured with an HTTPS URL, exact trusted hostname, official source class, project ID and canonical chain/venue asset identity. It preserves provider publication time separately from first-seen time, deduplicates repeated items, and leaves every event pending review (`verified=false`). Missing publication times are not replaced with collection time. The source registry is intentionally empty until official feed URLs and project-to-token mappings are verified.

This does not implement social listening, bot detection, broad catalyst discovery, or a complete historical news archive. No unverified feed is treated as a signal.


## Free Coin Metrics Community API adapter (limited on-chain coverage)

Files: `scripts/spot_radar_onchain_metrics_v2.py` and `config/spot_radar_onchain_assets_v2.json`.

The adapter requests `CapMrktCurUSD`, `CapRealUSD`, `SplyCur` and `PriceUSD` from the free Community API for exact configured provider asset IDs. It derives only the plain MVRV ratio (`CapMrktCurUSD / CapRealUSD`) when both inputs are returned. The configuration is intentionally empty until provider asset IDs and canonical chain identities are verified.

It does **not** claim MVRV Z-score, SOPR, whale balances, labeled exchange flows or broad altcoin coverage. Historical rows fetched today are marked `historical_pit_eligible=false` because the endpoint does not provide an archived publication/revision timestamp; they must not enter historical backtests as if known at the historical date. Provider coverage errors are isolated per asset.


## EVM ERC-20 holder concentration from public Transfer logs

File: `scripts/spot_radar_evm_holder_snapshot_v2.py`.

For an explicitly configured EVM chain, contract address, deployment block and HTTPS public JSON-RPC endpoint, the collector replays standard ERC-20 `Transfer` logs from deployment to a requested snapshot block. It reconstructs raw-unit balances, computes holder count/top-holder shares/HHI, and requires the reconstructed sum to match the contract's on-chain `totalSupply()` at that block before accepting the snapshot.

This is **not** whale or exchange attribution: addresses remain unlabeled. It does not support rebasing/reflection/fee tokens, proxy migrations without a verified mapping, incomplete log history, or non-standard Transfer semantics. Provider log-range limits may require smaller chunks. No RPC endpoint or token is preconfigured; users must supply an accessible free/public HTTPS endpoint and exact contract identity. No historical snapshots exist until the collector is manually run and archived.


## Token unlock schedule and point-in-time float assessment

File: `scripts/spot_radar_unlock_schedule_v2.py`.

This is a strict ingestion/assessment layer for manually reviewed official unlock records and separate circulating-float snapshots. It binds records to chain ID + exact EVM contract identity, validates source URL/domain and publication/observation times, preserves schedule revisions, and calculates unlock percentage of float only from a same-asset float snapshot both dated and observed by the decision time. Future announcements or later-observed float snapshots are excluded.

No unlock schedule or float source is preconfigured. The module does not discover vesting contracts, convert raw token units to USD, estimate unlock percentage of daily volume, or certify source authenticity. Those require verified official schedules, token decimals, and point-in-time price/volume data.


## Offline legacy/v2 shadow comparison harness

File: `scripts/spot_radar_shadow_compare_v2.py`.

This tool consumes normalized JSONL exports from the legacy scanner and v2 research pipeline, then joins only on exact `symbol + timeframe + decision_time_ms`. It reports matched decisions, legacy-only/v2-only timestamps, candidate agreement and engine names. It deliberately does not nearest-time join, combine unlike score scales, send alerts or alter either scanner. Input records must be exported separately; no live shadow deployment is active.

Example:
```bash
python scripts/spot_radar_shadow_compare_v2.py \
  --legacy-jsonl data/legacy_decisions.jsonl \
  --v2-jsonl data/v2_decisions.jsonl
```

Agreement is descriptive, not accuracy. Forward outcomes and an untouched test set are still required to determine which candidate decisions are useful.


## Free public Bluesky social attention collector

Files: `scripts/spot_radar_social_bluesky_v2.py` and `config/spot_radar_social_queries_v2.json`.

The collector uses Bluesky's public AppView search endpoint without login or paid API access. Queries must be project-specific and bound to an exact canonical asset identity; ticker-only/very short queries are rejected. It stores post URI, author DID/handle, publication/first-seen times, engagement counts and normalized text hash. Aggregates include unique authors/posts, engagement, repeated-text share and top-author concentration.

The source registry is intentionally empty. This is a Bluesky-only sample, not all social platforms. Bot likelihood remains unknown: repeated text and author concentration are descriptive automation-risk clues, not validated bot labels. Search results are not a complete historical social archive.


## Time-purged walk-forward evaluator

File: `scripts/spot_radar_walk_forward_v2.py`.

This evaluator applies fixed v2 rules to user-supplied per-symbol CSVs and reports baseline/candidate +10/+20/+30 outcomes separately for train, validation and test periods. Each decision is included only when its full forward label window matures inside the same period; boundary-crossing outcomes are purged. It uses next-bar-open entry, decision-time ATR stops, stop-first same-bar handling and explicit fee/slippage assumptions.

The script does not tune thresholds, fit a model, calibrate probabilities or correct a survivorship-biased universe. Period boundaries must be fixed before inspecting results. A valid independent OOS claim still requires a broad point-in-time universe, delisted coverage, enough independent events and a truly untouched test period.


The sequenced depth recorder also stores per-update displayed additions and reductions by price level, with quote notional. Reductions are deliberately named `reduced_quantity`, not cancellations: without matching exchange trade-level execution semantics and complete sequencing, a reduction cannot be attributed uniquely to a cancel or fill.


When `--include-liquidations` is supplied, the spot depth/trade stream and matching USD-M forceOrder stream are captured concurrently for the same requested duration. Each stream independently reconnects and records disconnect/error intervals; reconnects never imply continuity across the gap.


The walk-forward evaluator also skips any symbol file with missing or irregular candle intervals rather than treating a fixed number of rows as a fixed elapsed-time horizon. The skipped symbol and spacing audit are included in the report.


## Explicit Binance public archive manifest (research-only)

File: `scripts/spot_radar_binance_archive_index_v2.py`.

This utility constructs candidate public file URLs from exact user-supplied symbols, intervals and UTC date ranges. It does **not** enumerate the underlying bucket, and every generated key remains `candidate_unverified` until the official public ZIP and matching `.CHECKSUM` sidecar are downloaded and verified.

Example:
```bash
python scripts/spot_radar_binance_archive_index_v2.py \
  --symbols BTCUSDT,ETHUSDT --intervals 1h 4h \
  --start 2024-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \
  --kind monthly --output reports/spot_radar_v2_binance_explicit_archive_manifest.json
```

**Access-path restriction:** Binance's public-data README documents direct downloads from `data.binance.vision` and points to its official Python/shell helper scripts. Binance's reply in [official repository issue #511](https://github.com/binance/binance-public-data/issues/511) says the direct S3 bucket-listing hostname is not a supported endpoint and instructs users to rely on `data.binance.vision` and its listed endpoints/helpers. This project therefore does not use direct S3 bucket listing or guessed mirrors. The explicit manifest only builds documented file URLs; it does not assert that a file exists. A failed file request is an unknown/missing archive observation, not evidence of delisting.


## Checksum-verified Binance archive downloader (new research utility)

File: `scripts/spot_radar_binance_archive_downloader_v2.py`.

This downloads selected dated ZIPs from the public Data Vision archive and requires the matching `.CHECKSUM` sidecar. SHA-256 is verified before a ZIP is parsed. The parser expects exactly one CSV and the documented 12-column Binance spot-kline layout, retains actual quote volume and trade count (unlike the unified CCXT OHLCV estimate), validates OHLC/period boundaries, deduplicates timestamps and audits gaps. Failed downloads/checksums are recorded as failures and are not fed into output CSVs.

Example:
```bash
python scripts/spot_radar_binance_archive_downloader_v2.py \
  --index reports/spot_radar_v2_binance_archive_index.json \
  --symbols BTCUSDT,ETHUSDT --intervals 1h 4h \
  --start 2024-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \
  --kind monthly --output-dir data/spot_radar_v2_binance_archive
```

The downloader intentionally processes one archive kind per run. Do not mix daily and monthly archives in one replay because their time ranges overlap. Monthly archives are suitable for broad historical backfills; daily archives can be selected separately for finer edge-period coverage. The downloader was live-smoke-tested against one BTCUSDT 1h monthly archive. Broad downloads remain to be run manually in bounded batches; inspect the manifest and all failures, then run candle and membership audits before replay.


## Conservative historical universe evidence builder

File: `scripts/spot_radar_historical_universe_v2.py`.

This creates a point-in-time evidence inventory from checksum-verified archive CSVs. A candle timestamp is positive evidence that the instrument had an observed spot candle at that exact decision time. A missing candle remains unknown and is never treated as a delisting. Optional lifecycle JSONL entries are accepted only when a human has marked them verified, supplied reviewer and review time, and linked an official Binance announcement URL with publication, observation and effective timestamps. Verified delisting events apply only from their effective timestamp onward.

Example:
```bash
python scripts/spot_radar_historical_universe_v2.py \
  --input-dir data/spot_radar_v2_binance_archive \
  --interval 1h --lifecycle-jsonl config/spot_radar_reviewed_lifecycle_v2.jsonl
```

This deliberately reports positive activity evidence, not a complete historical active-market universe. First/last observed archive candles are not asserted to be exact listing/delisting times. No lifecycle registry is prepopulated; each event requires human source review.


### Live public archive smoke test

Files: `scripts/spot_radar_binance_archive_smoke_v2.py` and `.github/workflows/spot-radar-v2-binance-smoke.yml`.

A bounded, one-off GitHub Actions smoke test downloaded the public Binance BTCUSDT 1h January 2024 monthly Spot archive and its SHA-256 sidecar. The run succeeded: 744 candles, checksum verified, zero detected gaps and zero invalid rows. This confirms the public object path, checksum sidecar format and ZIP/CSV parser for this sample only; it does not establish broad historical archive coverage or any strategy performance. The smoke workflow is path-filtered to its own workflow file and is not scheduled.

### Binance timestamp-unit correction and bounded sample audit

The 2025 monthly archive sample exposed that Binance kline rows can carry microsecond timestamps. The downloader now detects epoch magnitudes at or above 10^14, requires exact microsecond alignment for candle open times, floors the final-microsecond close time to the project's millisecond contract, and reports the observed timestamp unit in each archive audit. An archive with a valid checksum but zero valid parsed candles is rejected rather than counted as usable data.

The first 2025 sample run checksum-verified 60 ZIPs but parsed zero valid candles because the original parser treated microseconds as milliseconds. That run is a failed data-ingestion attempt and must not be used for replay. A corrected rerun then exposed that Binance close timestamps can denote the final microsecond of the candle (not an exact millisecond boundary). The parser now floors close timestamps while still requiring aligned candle opens. A second corrected rerun is being performed with dedicated regression tests.
