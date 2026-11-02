# Spot Early Radar — Technical Scan and Evaluation

## Current architecture

The repository has two related paths:

- **Scheduled live monitor:** `.github/workflows/spot-early-radar-live.yml` refreshes the crypto-only MEXC spot universe, scans it and sends Telegram research alerts.
- **Manual technical/backtest path:** `.github/workflows/spot-early-radar-scan.yml` can run the deeper quality sample, regression tests, scan and separate historical backtest. It is manual-only and is not part of the recurring schedule.

No path places orders or uses exchange trading credentials.

## Live cadence and data

- Live monitor schedule: every three hours at minute 7 UTC (`00:07, 03:07, 06:07...`). Each run starts seven minutes after the matching 1h candle close.
- Türkiye time is UTC+3.
- The live scanner fetches only closed **1h, 4h and 1d** candles. The 15m module was removed because a 3h polling cadence cannot reliably monitor transient 15m events and the extra requests did not justify their cost.
- BTC/USDT and ETH/USDT provide market-regime context.
- Daily candles also provide derived weekly, monthly, quarterly and yearly context; these are context labels, not separate live API timeframes.
- The live universe is capped at 250 symbols: the 150 highest-liquidity eligible crypto pairs plus 100 rotating symbols from the remaining eligible universe.
- With roughly 1,200 eligible pairs, the rotating section takes about 33 hours to cycle. Actual time changes with the eligible universe size.
- Tokenized stocks/ETFs and commodity wrappers are excluded before liquidity ranking. The common filter is shared by quality screening, live scanning and Telegram notification. Real crypto tickers that happen to end in `ON` are kept only through the explicit allowlist.

## Signal stages

**Scores do not gate Telegram alerts.** The remaining research scores and pattern labels are diagnostic/report fields only.

1. **Preparation / accumulation:** at least two independent 1h clues among range compression, rising lows, rising highs and OBV-style signed-volume flow. The candidate also needs nearby overhead resistance, non-extended price, acceptable liquidity/spread and a valid structural invalidation.
2. **Trigger near / retest:** a closed 1h structure approaching a prior resistance area or watching a breakout retest. Liquidity and invalidation checks still apply.
3. **Confirmed breakout:** a closed 1h resistance break, at least 1.5x relative volume, positive 1h return and positive 4h relative strength versus BTC. Telegram additionally checks quality class, spread no greater than 0.5%, structural risk no greater than 12%, and a valid invalidation below price.

The Telegram batch is limited by `alert_budget_per_scan` (currently 3). Confirmed breakouts have priority. Same-stage repeats are deduplicated; a transition from early watch to confirmed breakout can bypass the 24-hour cooldown so the confirmation is not suppressed. Missing Telegram secrets now cause a visible workflow failure instead of a false successful run.

## Structural targets and invalidation

- TP1 is the nearest supported overhead structural resistance target, even if the upside is below +20%.
- TP2 and TP3 are later distinct structural levels. TP3 is shown only when the structure and trend support it.
- A separate `target_20_potential_eligible` field reports whether a structural +20% scenario exists. It is not a Telegram gate and is not the TP1 selection floor.
- Targets are placed before resistance with an ATR/price buffer. If no valid overhead level exists, no TP is fabricated.
- The stop/invalidation reference uses recent structural support with an ATR buffer. Structural risk is measured from the same invalidation reference.

These are research scenarios, not executable-fill guarantees or calibrated return probabilities.

## GitHub Actions budget policy

Only two workflows are scheduled:

- Live monitor: every three hours.
- Performance audit: twice weekly, Monday and Thursday at 03:17 UTC.

Regression tests run on code/config/test pushes, not on every live scan. Data validation, full quality/history sampling, manual technical/backtest scan and universe discovery are manual-only workflows. The live workflow skips the optional stratified OHLCV history sample.

The performance audit fetches forward outcomes only when a horizon is due, groups alerts by symbol so one OHLCV fetch can serve multiple alerts, and does not rewrite the outcome file when nothing changed. The live scan does not run the outcome tracker or performance report.

The precise monthly Actions counter is visible in GitHub billing, not through this repository's workflow API. The previous live workflow's successful run median was about 6.27 minutes and p90 about 7.37 minutes. At 240 runs/month that old p90 implies about 1,768 minutes before counting the small twice-weekly audit. The new live path removes the 15m timeframe, optional 60-symbol history sample, per-scan tests and per-scan outcome fetches, so it should run materially shorter. This remains an estimate; check GitHub billing after the first week of the new schedule.

## Quality and execution filters

- Quote volume and spread are quality/risk context, not bullish evidence.
- Very wide spread, invalid structural risk, insufficient candle history and high execution-risk classes are not silently promoted to alerts.
- BTC bearish regime is reported as a risk context; it is not an unconditional veto for every altcoin.
- Short history and missing fundamentals are marked unknown, not treated as positive evidence.
- Crypto-only filtering happens before ranking, so wrappers do not consume the 250-symbol budget.

## Historical evaluation and limitations

`scripts/early_radar_backtest.py` still uses a separate simpler 1h signal definition. It does **not** replay the exact live scanner, rotating historical universe, Telegram gates, or structural target logic point-in-time. Its results are contextual research, not validation of live signal performance.

`scripts/missed_mover_diagnostic.py` is a manual diagnostic and is not run in the scheduled live workflow. Exact missed-mover claims require a point-in-time replay using historical universe membership and only candles available at each signal timestamp.

Verified news, tokenomics/unlocks, holder concentration and on-chain trade-level CVD are not integrated. The OBV-style measure is only an OHLCV signed-volume proxy. Fibonacci, SAR, candle formations, head-and-shoulders and Libra-like pattern labels are descriptive heuristics; they do not independently open or block Telegram alerts.

The 3h cadence is a deliberate quota/coverage compromise. A move that starts and finishes between scans can still be missed. Do not increase scan frequency or relax execution checks until measured runtime and forward outcomes justify it.
