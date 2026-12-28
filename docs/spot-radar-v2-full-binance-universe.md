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

The default command scans all currently active Binance Spot pairs on 5m/15m/1h/4h, then enriches up to 100 candidates with recent trades and one order-book snapshot.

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
- Recent trades are a rolling public sample, not a historical trade archive. One L2 snapshot cannot establish cancellation, spoofing or replenishment behavior.
- The scan's current-universe results are not PIT-eligible historical data. Historical evaluation still requires archived membership, lifecycle events, and data observed at the historical decision time.
- On-chain whale attribution, SOPR, MVRV Z-score, verified unlock schedules, social bot classification, complete liquidation history and historical L2 remain unknown unless independently configured and validated. No placeholder or proxy is scored as positive evidence.
- No success rate or probability is produced by this scanner. Forward performance must be measured from timestamped post-installation decisions after outcomes mature.

## Release status

This is an all-active-pair scanning entry point on the research branch, not a claim that every external data family is now available. The scanner should first be run manually and its universe count, error count, data coverage and output integrity inspected before considering a recurring shadow process. No scan or test workflow is started automatically by adding this module.
