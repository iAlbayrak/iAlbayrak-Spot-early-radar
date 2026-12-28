# Full Binance Spot universe scan

The research branch now has a dedicated all-active-market runner:
\`scripts/binance_spot_full_universe_scan.py\`.

## Coverage policy

- Reads Binance public Spot market metadata and the bulk 24h ticker snapshot.
- Includes every market explicitly marked Spot and currently trading.
- Does not restrict quote asset to USDT; BTC, USDC, FDUSD and other quote markets remain in scope.
- Does not apply a minimum quote-volume threshold or a top-N universe cap.
- A market with a missing ticker is still retained in the universe and receives unknown ticker fields.
- Quote volumes are retained in their native quote asset. BTC-quoted and USDT-quoted volumes are not compared as if they were the same unit.
- Current active listings are not a historical or delisted universe reconstruction.

## Scan stages

1. **Universe snapshot:** one timestamped record of all active Spot pairs and distinct base assets.
2. **Broad technical pass:** closed 5m, 15m, 1h and 4h OHLCV for every pair; the five independent discovery engines run on each available timeframe.
3. **Candidate-only deep pass:** recent public trades and an L2 snapshot are fetched only for candidates. \`--deep-candidate-limit\` limits this expensive enrichment only; it never removes symbols from the broad pass.
4. **Audit outputs:** timestamped universe JSON, per-symbol JSONL and summary JSON include market counts, distinct base assets, candidate counts by engine and symbol-level errors.

## Manual command

From the repository root:

\`\`\`bash
python scripts/binance_spot_full_universe_scan.py
\`\`\`

The default command scans all currently active Binance Spot pairs on 5m/15m/1h/4h, attempts recent trades for every symbol on 5m, then enriches up to 100 candidates with one order-book snapshot.

Optional controls:

\`\`\`bash
# Development-only sample; omit --max-symbols for the full universe.
python scripts/binance_spot_full_universe_scan.py --max-symbols 50

# Deep-enrich every candidate (may take substantial time/API weight).
python scripts/binance_spot_full_universe_scan.py --deep-candidate-limit -1

# Broad OHLCV scan only; no per-candidate trades or order books.
python scripts/binance_spot_full_universe_scan.py --deep-candidate-limit 0
\`\`\`

## Important limits and safeguards

- The runner is manual and read-only. It does not schedule itself, place orders, connect to Telegram or use account credentials.
- It uses CCXT rate limiting and retries transient public API/network errors. A full-universe run can take a long time and can still report individual symbol/timeframe errors; inspect the summary rather than assuming complete coverage.
- All active pairs are scanned even when liquidity is low. Liquidity remains a qualification/risk dimension, not an exclusion filter.
- Quote-volume units differ by quote asset; no cross-quote ranking is inferred from raw native quote volume.
- The broad OHLCV feature path estimates quote volume from close × base volume where the CCXT candle schema lacks quote volume. It is not Binance's exact executed quote volume.
- Recent trades are a rolling public sample, not a historical trade archive; symbols where the endpoint fails or returns no usable trades retain unknown Spot CVD. One L2 snapshot cannot establish cancellation, spoofing or replenishment behavior.
- The scan's current-universe results are not PIT-eligible historical data. Historical evaluation still requires archived membership, lifecycle events, and data observed at the historical decision time.
- On-chain whale attribution, SOPR, MVRV Z-score, verified unlock schedules, social bot classification, complete liquidation history and historical L2 remain unknown unless independently configured and validated. No placeholder or proxy is scored as positive evidence.
- No success rate or probability is produced by this scanner. Forward performance must be measured from timestamped post-installation decisions after outcomes mature.

## Release status

This is an all-active-pair scanning entry point on the research branch, not a claim that every external data family is now available. The scanner should first be run manually and its universe count, error count, data coverage and output integrity inspected before considering a recurring shadow process. No scan or test workflow is started automatically by adding this module.


## Post-installation forward performance

Each full-universe scan writes one JSONL decision file. After a candidate has had enough time to mature, evaluate those scan records against Binance public candles:

\`\`\`bash
python scripts/binance_spot_forward_outcomes.py \\
  --scan-jsonl reports/spot_radar_full_universe/scan_YYYYMMDDTHHMMSSZ.jsonl \\
  --horizon-bars 168 \\
  --atr-stop-multiple 2.0 \\
  --output reports/spot_radar_post_installation_forward.json
\`\`\`

The evaluator uses the next candle open as entry, a 2x decision-time ATR14 stop, 168 closed future bars, 0.1% fee and 0.1% slippage per side, and stop-first same-bar handling. It reports raw decision-level target-before-stop outcomes and separately deduplicated symbol/timeframe/engine episodes. Unmatured horizons and gaps remain pending/unmeasured; they are not counted as wins or losses.

This is the first measurement path that answers “how did the scanner perform after installation?” Historical 2025 replay is a separate backtest. Forward results only begin accumulating after actual scan JSONL records exist. The evaluator does not start scans or run on a schedule.


## All-market historical archive manifest

To prepare a broad archive plan for all currently trading Binance Spot pairs (all quote assets, no top-N or volume filter), run:

\`\`\`bash
python scripts/spot_radar_current_universe_archive_plan_v2.py \\
  --all-spot \\
  --start 2024-01-01T00:00:00Z \\
  --end 2026-01-01T00:00:00Z \\
  --intervals 1h \\
  --output reports/spot_radar_v2_all_spot_archive_plan.json
\`\`\`

The output is a candidate archive manifest, not downloaded data. Feed it to the existing checksum downloader only after reviewing its symbol/archive counts. Large all-market backfills can be substantial; no broad archive download is started automatically. The manifest reflects today's market list and still cannot establish past membership or recover all delisted symbols.


## Dynamic upside target scenarios (not capped at +30%)

Every snapshot now includes a \`target_plan\` from \`scripts/spot_radar_target_planner_v2.py\`. It proposes:
- The nearest overhead prior-high / prior-ATH structure as the first structural objective.
- A base-height measured-move objective only when breakout confirmation and a valid compressed-base width are present.
- ATR extension scenarios at 1.5x, 2.5x, 4x, 6x and 8x decision ATR.

The report classifies each computed level into below +20%, +20–30%, +30–50%, +50–100%, or +100%+ bands. There is no hard +30% ceiling. A +100%+ scenario appears only when the input price/ATR/structure arithmetic reaches that range; it is not a claim that the market will reach it. Liquidity/exit capacity, market regime, supply/unlock risk and actual order-book depth still need to support the scenario.

The forward evaluator now reads each recorded snapshot's dynamic target levels and measures all of them after the selected horizon matures. It retains the next-bar-open entry, decision-time ATR stop, fees/slippage and conservative same-bar policy. It does not force all coins to use the same percentage target and does not produce calibrated probabilities.


**Target floor policy:** overhead resistance levels below +20% are shown as intermediate checkpoints/barriers, not as the primary upside objective. The main \`base_case\` is selected only from objectives at or above +20%. If no evidence-based scenario reaches +20%, the planner reports \`below_minimum_upside_objective\` and leaves \`base_case\` empty rather than inventing a larger target.


The summary explicitly reports per-timeframe available/insufficient-history/error counts, percentage coverage, markets with any usable timeframe, and markets with complete coverage across all requested timeframes. A universe snapshot count is not the same as successful analysis coverage; use these fields to identify gaps.
