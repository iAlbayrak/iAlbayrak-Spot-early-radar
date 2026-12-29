# Full-universe Spot Radar scanning

## Coverage policy

The primary Spot Radar scanner now discovers the complete eligible active USDT crypto-spot universe from both configured venues in `config/settings.json` (currently OKX and Gate.io). It does not rank-truncate the universe to 250 or 600 symbols. Stablecoin-as-base markets, leveraged products and identified non-crypto wrappers remain excluded by the existing market-universe guards.

The scanner processes the universe in deterministic batches. `config/early_radar_rules.json:scan_batch_size` defaults to 600, so a universe of up to 600 eligible symbols is attempted in one scheduled scan; a larger universe is continued in later scheduled scans. This is a per-run throughput setting, not a maximum universe size.

## Batch integrity

- Batch order is stable by exchange source and symbol, not mutable quote-volume rank.
- The batch cursor and a SHA-256 fingerprint of the complete eligible universe are persisted in `config/radar_schedule_state.json`.
- The cursor advances only after a healthy batch (at least 90% of attempted symbols have valid analysis or an explicit insufficient-history result, and both configured exchange sources were available).
- A changed universe fingerprint resets the cursor to the beginning so new/delisted listings cannot silently inherit an old index.
- A failed/unhealthy run leaves the previous cursor intact and retries the same batch on the next scheduled attempt.
- `reports/early_radar_universe_audit.csv` marks each eligible market as `SELECTED_IN_CURRENT_BATCH` or `QUEUED_FOR_NEXT_BATCH`.

## Analysis depth and runtime

Each symbol in the current batch is still analyzed using closed 1h, 4h and 1d candles. The workflow timeout is 45 minutes. The 600-symbol default is a starting throughput target, not a guarantee that every exchange/API condition will finish in time. Monitor:
- `CRYPTO_ELIGIBLE_UNIVERSE`
- `SCAN_BATCH_INDEX`, `SCAN_BATCH_COUNT`, `SCAN_BATCH_SIZE`
- `SCAN_COMPLETION_RATIO`, `SCAN_SOURCE_COVERAGE_COMPLETE`
- `SCAN_HEALTHY`, `SCAN_BATCH_CURSOR_RESET`

If runtime or API errors are too high, reduce the batch size; this only increases the number of scheduled cycles needed for complete coverage. Increase it only after measured successful runs.

## Schedule and notifications

The existing workflow uses a 3-hour primary schedule plus an offset recovery trigger and a persisted UTC slot gate. Telegram is never sent by scheduled runs. A manual workflow dispatch defaults to no Telegram; the user must explicitly select either the one-time test or actionable alert option. No exchange credentials, order placement or trading actions are introduced by this scanner.

## Honest coverage boundary

“Full universe” means all eligible active USDT crypto Spot symbols discoverable from the two configured exchanges at the time of that run. It does not mean all quote currencies, all exchanges, historical delisted assets, or guaranteed historical coverage. Those require separate point-in-time datasets and explicit source evidence.
