# Spot Early Radar — Technical Scan and Evaluation

## Current architecture

- **Scheduled live monitor:** `.github/workflows/spot-early-radar-live.yml` refreshes the crypto-only spot universe, scans it and sends qualified Telegram entry cards.
- **Manual diagnostics:** `scripts/missed_mover_diagnostic.py` replays selected historical movers against the scanner. It is not part of the live schedule.
- **Manual backtest:** `scripts/early_radar_backtest.py` is a separate simplified study; it does not reproduce the exact live scanner.
- No path places orders or uses exchange trading credentials.

## Live cadence, data and quota

- Main data source: OKX public spot data. Gate.io is the fallback/secondary source.
- Scheduled cadence: one full scan per fixed **3-hour UTC slot**. The primary cron is at minute 17; an hourly recovery event at minute 47 checks whether the current 3-hour slot still needs a scan.
- The persisted slot gate prevents more than one scheduled full scan in the same slot. The workflow now reports how many slots elapsed since the last successful scan, so missed GitHub scheduled events are visible.
- The live scanner uses only closed **1h, 4h and 1d** candles. The 1h chart provides entry timing; 4h structure and daily trend are the main decision context. Weekly and monthly states are derived from the same fetched daily candles and are supporting context only.
- Weekly/monthly derivation adds no exchange requests. No 15m candles, extra symbol-by-symbol data sources, or additional OHLCV timeframes are added.
- Each full scan remains capped at **250 symbols**. The selection combines the liquid core, up to 30 dedicated priority-mover slots from already-fetched ticker metadata, and a rotating discovery pool. Priority-flagged coins may also enter through the core or rotation; the total OHLCV selection never exceeds 250.
- The live quality refresh already has ticker metadata for the eligible universe. The mover audit uses that same snapshot to record notable 24h gainers/rebounds that were not selected for OHLCV and those that were scanned but not confirmed. It creates no additional exchange calls.
- Current notable-mover audit thresholds are 24h change >=10% or rebound from the 24h low >=8%. The report is diagnostic, not a signal.
- GitHub's scheduled events can be delayed or skipped. The slot-gap diagnostic helps distinguish scheduling gaps from scanner misses; it does not justify increasing scan frequency.

## Signal stages

Scores do not gate Telegram alerts. Research scores and candle-pattern labels are diagnostic evidence, not calibrated probabilities.

1. **Actionable early entry:** A pre-breakout base may generate an entry card before resistance is touched, but only when independent preparation evidence, rising structure, supportive 4h trend, non-bearish daily context, positive 4h relative strength, adequate volume or positive OBV-style flow, acceptable spread/liquidity, a valid structural invalidation and at least 1.5R to a supported target agree.
2. **Trigger near / retest:** A closed 1h structure approaching a prior resistance area or holding a breakout retest. The 4h/daily context, execution quality and stop/target plan must still agree.
3. **Confirmed breakout:** A closed 1h resistance break with at least 1.5x relative volume, positive 1h return and positive 4h relative strength versus BTC. Current price must still hold the breakout area. Telegram applies quality, spread, stop-risk and target/RR checks.
4. **Low-confidence preparation:** Observations that do not meet entry, invalidation and reward/risk conditions remain in research reports only. They are not sent as "buy" cards.

The Telegram batch remains capped by `alert_budget_per_scan` (currently 3). Same-stage repeats are deduplicated; a move from early entry to a higher-confirmation stage can pass the cooldown. A Telegram card is a research entry plan, not an automatic order.

## Structural targets and invalidation

- TP1 is the nearest supported overhead structural resistance, even when upside is below +20%.
- TP2/TP3 are later distinct structural levels. A target is not fabricated when structure does not support it.
- A separate +20% scenario flag reports whether that much structural room exists; it is not a signal requirement.
- Stop/invalidation uses the nearest **strictly confirmed 1h swing low** with two closed candles to its right. Equal/flat lows are not accepted as swing pivots. If no pivot exists, the scanner may use a nearby 24h base low and then a nearby 48h low; distant supports are rejected. An ATR buffer is applied.
- The same invalidation distance is used for structural risk and R/R checks.

These are research scenarios, not executable-fill guarantees or calibrated return probabilities.

## GitHub Actions budget policy

Only the live monitor and the twice-weekly performance audit are scheduled. Regression tests run on code/config/test pushes, not on every live scan. Data validation, full quality/history sampling, manual backtest, universe discovery and missed-mover replay remain manual-only.

A recent 14-day Actions history window showed full live scans taking about **4 minutes median** (about 3.9 minutes average by workflow timestamps). This is runtime evidence, not a precise billing counter or an exchange API quota reading. GitHub billing remains the source of truth for Actions minutes. The current scan keeps the 250-symbol OHLCV cap and does not add API requests for weekly/monthly context or the live mover audit.

## Quality and execution filters

- Quote volume, spread and execution quality are risk checks, not bullish evidence.
- Wide spreads, missing/invalid structural stops, insufficient history and severe execution-risk classes are not silently promoted to entries.
- BTC/ETH regime is context, not an unconditional veto for every altcoin.
- Short history and missing fundamentals remain explicitly unknown.
- Tokenized stocks/ETFs and commodity wrappers are filtered before the 250-symbol selection.

## Historical evaluation and limitations

`scripts/missed_mover_diagnostic.py` is a manual historical replay. It can take explicit symbols or current top gainers, replay closed 1h/4h/daily candles at a configurable step, and report the first early-entry, structural-candidate and Telegram-eligible points. It does not add requests to the live schedule. Its current universe/quality and assumed spread are approximations; historical scan membership and historical order-book spread are not fully archived, so it must not claim exact historical selection or fills.

`scripts/early_radar_backtest.py` uses a separate simpler 1h signal definition. It is not validation of the live stages. Exact missed-mover claims require point-in-time historical universe membership, exchange-specific prices and only information available at each signal timestamp.

The OBV-style measure is an OHLCV signed-volume proxy, not trade-level CVD. Verified news, tokenomics/unlocks, holder concentration and on-chain trade-level flow are not integrated. Fibonacci, Parabolic SAR and the heuristic Libra module have been removed from the live scanner. Candle evidence and OBO/TOBO pivot structure remain supporting context only; they do not independently trigger Telegram entries.

The 3-hour cadence and 250-symbol budget are deliberate quota/coverage constraints. A move that starts and finishes between scans can still be missed. Do not increase scan frequency or relax execution checks until missed-mover diagnostics and forward outcomes justify it.
