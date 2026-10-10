# Early Radar Technical Scan

This is a manual, read-only technical research scan. It refreshes the MEXC spot quality universe, then evaluates up to 80 symbols selected by 24h quote volume using closed 1h, 4h, and 1d candles plus BTC/ETH context.

## Output layers
- **Watch candidates:** setups clearing the configured score and risk gates. Zero candidates is a valid result in a weak or unclear market.
- **Research watchlist:** a ranked shortlist of the best observations even when no candidate clears the gates. This is for monitoring/review, not a buy list.
- **Risk flags:** limited resistance room, volume without price progress, wide/unknown spread, extension/chase risk, BTC regime and short daily history.
- **Context:** EMA structure, RSI, ATR, support/resistance, relative strength versus BTC, range compression, observed spread and illustrative entry/stop/target references.

## Limitations
- Initial heuristic only; score is a ranking, not a win probability or recommendation.
- Relative strength and range compression are contextual clues, not standalone signals.
- No robust geometric TOBO/double-bottom/OBO recognition yet.
- No integrated fundamental/news/unlock/on-chain feed yet.
- No backtest or calibration yet. Next research phase should implement point-in-time historical signal evaluation with forward returns, maximum favourable/adverse excursion, target-before-invalidation, fees/slippage and walk-forward splits.
- Top-volume sampling can miss smaller early movers. Improve universe sampling with tested stratification rather than simply lowering the score threshold.
- Recent listings with insufficient 1h/4h history are skipped with explicit reasons; short daily history is flagged unknown and does not count as positive evidence.

## Safety
No trading credentials, account access, exchange order endpoints, order placement, Telegram sends or scheduled runs. Every decision and trade remains manual.
