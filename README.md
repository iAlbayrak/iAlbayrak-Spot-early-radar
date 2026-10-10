# Spot Early Radar

Independent spot-market research project for detecting early bullish reversals and potentially large upside moves.

## Scope
- Spot markets only; no futures, leverage, or order execution.
- Start with public market data. No API keys are required for the first data checks.
- Keep this repository, its workflow, logs, Telegram bot, and alert channel separate from any futures project.
- Scores are research rankings, not probability guarantees or instructions to buy.

## Current milestone
1. Validate public spot-market data access.
2. Save a compact market-data health report as a GitHub Actions artifact.
3. Define reproducible technical features and backtests before enabling Telegram alerts.

## Initial data policy
- MEXC public spot OHLCV is the first validation source because the GitHub-hosted runner received HTTP 451 from Binance. Binance can be reconsidered as a market source later if accessible from the runner.
- BTC/USDT and ETH/USDT are market-regime references.
- 1h, 4h, and 1d candles provide entry context and broader structure.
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
