# Early Radar Technical Scan

This is the first read-only technical screening stage. It selects up to 80 pairs by 24h USDT quote volume from the latest quality-universe CSV and evaluates closed 1h, 4h, and 1d candles plus BTC/ETH regimes.

It measures EMA structure, RSI, ATR, recent support/resistance, relative volume with candle response, breakout proximity, spread and extension/chase risk. The report contains reference entry area, ATR stop zone, structural invalidation reference and illustrative targets.

Limitations:
- Initial heuristic only; score is a ranking, not a win probability or a buy recommendation.
- No robust geometric TOBO/double-bottom/OBO recognition yet.
- No fundamental/news, unlock, on-chain or verified catalyst integration yet.
- No backtesting or calibration yet; all levels require manual review.
- The top-volume sample may miss small-cap early movers. Expand via tested stratified sampling later.
- Run the quality-screen workflow first and commit the generated reports/spot_quality_universe.csv snapshot into the repo before running this workflow.

Safety: manual workflow only. No API keys, account access, trading endpoints, orders, scheduled runs or Telegram sends.
