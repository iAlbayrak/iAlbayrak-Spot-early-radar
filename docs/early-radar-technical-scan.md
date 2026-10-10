# Spot Early Radar

This repository is a manual, read-only research scanner for MEXC spot markets. It has no order execution, trading credentials, Telegram sends, or scheduled runs. All decisions and trades remain manual.

## Technical scan

Run `python scripts/quality_screen.py`, then `python scripts/early_radar_scan.py`. The scanner evaluates up to 80 liquid symbols with closed 1h/4h/1d candles and BTC/ETH context.

- **Watch candidates:** setups clearing configured score and risk gates. Zero candidates is a valid result.
- **Research watchlist:** ranked observations even when no candidate clears the gates. Not a buy list.
- **Risk context:** EMA structure, RSI, ATR, support/resistance, relative strength vs BTC, range compression, spread and chase-risk flags.
- **Separated layers:** `score` includes BTC/ETH regime; `potential_score_excluding_market_regime` measures the technical setup without that regime adjustment; `risk_score_heuristic_0_100` is a transparent penalty index, not a probability.
- **Research tiers:** A = eligible setup with high technical score and lower heuristic risk; B = eligible but less clean; C = high-risk or unconfirmed observation; REJECT = weak setup. These are not buy instructions.
- **Quality veto:** `high_execution_risk` and `needs_data_review` classifications are barred from becoming watch candidates, though they can remain visible in the research watchlist. This prevents a high technical score from overriding severe liquidity/data concerns.
- **Tokenomics boundary:** market cap, circulating supply, FDV, unlocks, holder concentration and news are not yet included because this run does not fetch a verified, consistently covered source for them. Unknown must not be treated as safe.
- **Early volume anomaly:** current closed-candle volume is compared with the previous 20 closed candles, excluding the current candle from its own baseline. A >=2x ratio is a watch feature, not proof of accumulation or a standalone signal.
- Daily trend is optional when history is short: 1h/4h history remains required, while daily regime is explicitly marked unknown.
- Short daily history is unknown rather than positive evidence. Recent listings with insufficient 1h/4h history are skipped with explicit reasons.

## First-pass historical evaluation

Run `python scripts/early_radar_backtest.py` after the quality screen. The manual GitHub Actions workflow runs this step after the technical scan and includes its reports in the artifact.

The backtest currently:
- uses up to 15 high-volume USDT pairs and up to 1,000 available 1h candles per pair;
- identifies a transparent test signal using EMA20/EMA50 trend, RSI 45–68, relative volume >=1.5, a green candle, and proximity to the prior 20-candle high;
- enters at the next candle open after the signal candle closes;
- reports 6h, 24h, 3d and 7d close returns, estimated fee/slippage-adjusted returns, maximum favourable/adverse excursion (MFE/MAE), and first touch of a 1.5 ATR stop versus a 2R target;
- uses the first 70% of each symbol's candle history for a chronological training segment and the last 30% for a test segment. This is a simple holdout, not a parameter-optimized walk-forward system.

Costs default to 0.1% fee per side and 0.1% slippage per side; these are assumptions, not measured fills. If both stop and target are touched in the same candle, the outcome is conservatively classified as stop-first. The report includes incomplete-horizon flags so recent signals are not mistaken for complete 7-day observations.

## Evidence-labelled take-profit planning

The scan now emits a `take_profit_plan` with separate TP1/TP2/TP3 references and management notes. These are research references only; the scanner does not place orders or decide for the user.

- **TP1:** conservative reference capped at 1R and/or just before the nearest detected overhead resistance. If there is no clean target room, the plan can explicitly return `NO_CLEAN_TP1`. If no overhead resistance is detected, the 1R reference is labelled provisional rather than certain.
- **TP2:** issued only when a distinct higher-timeframe (4h/1d) resistance reference leaves enough room beyond TP1. Otherwise it is omitted instead of inventing a distant target.
- **TP3:** a speculative runner reference only when a daily resistance reference exists and the 4h trend is bullish. Otherwise it is omitted.
- **Partial profit management:** TP1 should trigger a deliberate review and consideration of a partial exit, not an automatic assumption that TP2 will arrive. Keep a remainder only while the breakout/support structure and 4h momentum remain healthy. If the breakout fails or structural invalidation is reached, protect remaining capital rather than keeping old targets unchanged.
- **Evidence vs certainty:** no target is guaranteed. The current TP rules are heuristic and are not yet calibrated against historical TP1/TP2/TP3 hit rates, time-to-hit, fees/slippage, and maximum adverse excursion. They must be evaluated out of sample before being treated as reliable.

The intended next validation step is a target-specific backtest: for each emitted target, measure hit rate by setup tier and market regime, time-to-hit, maximum adverse move before hit, and whether price revisits/breaks the entry before the target. Only complete horizons count in target-hit rates.

## Limitations

- Neither scanner scores nor backtest results are validated predictors of future returns.
- The backtest is a narrow first pass: bounded liquid-symbol sample, possible survivorship/selection bias, overlapping market observations, and no historical spread/order-book reconstruction.
- Relative strength and range compression are context clues, not standalone signals.
- Robust geometric OBO/TOBO/double-bottom recognition and fundamental/news/unlock/on-chain inputs are not integrated. The next fundamental layer should use a documented source and explicit coverage/unknown states before it can influence tiering.
- Do not lower candidate thresholds simply to generate more signals. Evaluate out-of-sample results and sample size first.

## Safety

No exchange order endpoints, order placement, trading API credentials, account access, Telegram sends or scheduled runs. This is research only.


## Large-upside target evaluation

The backtest additionally measures whether +20%, +30% and +50% price levels were touched within each horizon, median hours-to-touch, and maximum adverse excursion before a target touch. Rates use complete horizons only; an incomplete recent observation is excluded. A candle high touching a level is a historical price-path observation, not a guarantee of an executable fill, not a probability forecast, and not net profit after fees. Compare target-touch rate with adverse excursion and sample size; large targets are expected to be rare.


## Support/resistance commentary in each scan result

Each symbol result includes the recent 48-hour support and resistance references, percentage distance above support, percentage room to resistance when resistance remains overhead, and a concise Turkish `analysis_comment_tr`. The comment describes whether overhead room is narrow/moderate/wider, summarizes 1h/4h trend context, and flags bearish BTC or an extended move when relevant. If price is already above the recent resistance reference, the wording switches to breakout-hold context rather than claiming there is still room up to that resistance. These levels are recent-candle references, not guaranteed barriers or trade instructions.
