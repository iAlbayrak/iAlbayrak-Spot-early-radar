# Spot Early Radar

Spot-only early-move research radar designed to find coins with a technically plausible +20% or greater upside scenario and produce a complete analysis card.

## Scope
- Spot markets only; no futures, leverage, or order execution.
- Start with public market data. No API keys are required for the first data checks.
- Keep this repository, its workflow, logs, Telegram bot, and alert channel separate from any futures project.
- Scores are research rankings, not calibrated probabilities or instructions to buy.
- Market-cap rank is not a direct score bonus or penalty; a lower-ranked coin can score highly if its setup and upside evidence are strong.
- The scanner never places orders. Alerts are analysis candidates, not automatic buy commands.

## Current milestone
1. Validate public spot-market data access.
2. Save a compact market-data health report as a GitHub Actions artifact.
3. Define reproducible technical features and backtests before enabling Telegram alerts.


## Multi-timeframe structure

The scanner now derives weekly and monthly context from closed daily candles, reports weekly/monthly trend state and distance to the 365-day high/low, and uses up to 400 daily candles where the exchange provides them. These are context labels, not forecasts. A short listing can legitimately remain `unknown`; the scanner does not fabricate missing history. This is not yet a full multi-year chart model, nor does it include verified fundamentals, token unlocks, holder concentration, or news.

## Spot +20% analysis objective

The live radar uses closed 15m candles for early momentum ignition, with 1h/4h/daily and derived weekly/monthly/quarterly/yearly context for confirmation. A 15m trigger combines unusual volume, positive but not already-extended price progress, prior-range breakout/proximity, relative strength vs BTC, and 1h context. Confirmed-entry setups retain the structural +20% scenario gate; early-watch and momentum-ignition notices do not get silently suppressed just because a distant +20% structural target is not yet visible. These are monitoring signals, not buy commands. Candidate ordering remains a relative within-scan rank, not a calibrated success probability.

- TP1 is the first structural resistance target at or above +20%, placed slightly before the observed level. It is not hardcoded to exactly +20%; if no structural target supports that minimum, TP1 is omitted and the candidate does not qualify for a confirmed-entry alert.
- TP2/TP3 use later distinct resistance levels and are omitted when the chart has no supporting levels. A confirmed breakout may use a measured-move projection from the prior 48h range. Target distances vary with the market structure; none is a calibrated probability or guaranteed forecast. The forward-outcome tracker also records whether each saved structural TP1/TP2/TP3 level was touched within the 1d/3d/7d/14d/30d observation windows, alongside MFE/MAE.
- Legacy raw score fields are retained for diagnostics only and do not gate confirmed alerts or appear as probability-like Telegram scores. The equal-weight percentile rank is for within-scan ordering only, not a probability.
- Confirmed-entry Telegram cards still require a structurally supported +20% target plus entry, breakout, spread and structural-stop checks. Separate early-watch and 15m momentum-ignition cards can be sent without a +20% target; missing targets are shown as unavailable rather than fabricated. These alerts are discovery/watch notices, not instructions to buy.
- Tokenized equity symbols are excluded from the crypto ranking/alert universe so stock-linked tickers do not crowd out altcoin candidates.
- Short-history listings are reported as skipped data coverage, not runtime errors. Actual exceptions are tracked separately.
- No market-cap rank bonus/penalty is applied.

## Technical analysis coverage

The scanner currently calculates multi-timeframe trend/EMA/RSI, ATR, relative volume, relative strength vs BTC, OBV-style signed-volume flow (an OHLCV proxy, not true CVD), range compression, support/resistance, breakout/retest readiness, Fibonacci retracement proximity, a Parabolic SAR estimate, basic bullish candlestick patterns, and heuristic head-and-shoulders / inverse head-and-shoulders states. These pattern detectors are deliberately conservative heuristics and need validation against chart-labelled data.

## Explicitly incomplete analysis layers

Verified news, tokenomics, supply/unlocks, holder concentration and on-chain flows are **not yet integrated** and must remain unknown rather than silently adding positive points. A first heuristic Libra-pattern module is now implemented: it detects a potential inverse head-and-shoulders bullish setup or head-and-shoulders bearish setup; breakout confirmation requires a closed candle close crossing the neckline, not a wick touch. It reports TP1 as the breakout candle close, TP2/TP3 as 1.272/1.618 extensions of the head-to-neckline impulse, an entry reference at the 78.6% retracement plus the first shoulder level, and a stop beyond the head with an ATR buffer. This is an explicit approximation of the user-provided Libra rules, not a universally standardized pattern definition; it requires chart-labelled validation before treating it as reliable. Fundamental/news integration and a point-in-time backtest of the actual combined radar score remain required milestones before interpreting 80/90+ as stronger empirical odds.

## Initial data policy
- MEXC public spot OHLCV is the first validation source because the GitHub-hosted runner received HTTP 451 from Binance. Binance can be reconsidered as a market source later if accessible from the runner.
- BTC/USDT and ETH/USDT are market-regime references.
- 15m candles detect early volume/price ignition; 1h, 4h, and 1d candles provide entry context and broader structure.
- Only closed candles are used for analysis.
- Additional exchanges (including Binance or Gate.io where accessible) and broader coin-universe sources are added only after coverage, regional access, and reliability are tested.

## Safety and research rules
- No exchange trading credentials; no order placement.
- Never commit tokens, API keys, account data, or private configuration.
- Historical tests must avoid look-ahead bias and include delisted/failed candidates where data is available.
- Report 6h, 24h, 3d, and 7d forward outcomes, including maximum adverse/favourable excursion and realistic costs.
- Do not describe a score such as 90/100 as a 90% chance of success unless probability calibration has been independently validated.

## Quality-screen milestone
- `scripts/quality_screen.py` classifies every eligible MEXC spot USDT pair by 24h quote-volume and observed bid/ask spread.
- It retains low-liquidity pairs in the discovery universe but flags execution risk instead of treating volume as a bullish signal.
- It tests closed-candle history on a deterministic, stratified sample of up to 60 pairs across 1h, 4h, and 1d. This is a sample, not proof that all pairs have sufficient history.
- Thresholds live in `config/quality_rules.json` and are initial research settings, not proven optimal values.
- Run manually through the **Spot Liquidity and History Quality Screen** workflow. It uploads JSON and CSV reports as artifacts and does not send Telegram messages or place orders.


## Live monitoring and Telegram

The hourly, read-only monitoring workflow is documented in [Telegram setup and live monitoring](docs/telegram-live-monitor-setup.md). It remains research-only: no exchange trading credentials, no orders, and no automated trading. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` as repository Actions secrets, then run the workflow manually once with `test_telegram` checked to verify the channel connection. Scheduled monitoring uses closed 1h candles and deduplicates unchanged early-watch alerts.
