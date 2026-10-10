# Spot Early Radar

This repository is a manual, read-only research scanner for MEXC spot markets. It has no order execution, trading credentials, Telegram sends, or scheduled runs. All decisions and trades remain manual.

## Technical scan

Run `python scripts/quality_screen.py`, then `python scripts/early_radar_scan.py`. The scanner evaluates up to 200 symbols from the current MEXC spot universe ranked by 24h quote volume, using closed 1h/4h/1d candles and BTC/ETH context. This is a wider discovery scan, but it is still not a point-in-time historical universe and can miss lower-volume early movers.

- **Watch candidates:** setups clearing configured score and risk gates. Zero candidates is a valid result.
- **Research watchlist:** ranked observations even when no candidate clears the gates. Not a buy list.
- **Early watchlist:** a separate exploratory list for pre-move clues (range compression, positive OBV-style flow, relative strength, volume expansion before a large candle, and price near EMA20). It does not relax candidate vetoes and is not a buy signal.
- **Risk context:** EMA structure, RSI, ATR, support/resistance references excluding the current candle, relative strength vs BTC, range compression, spread and chase-risk flags.
- **Early setup scoring:** relative strength, range compression, and confirmed close above the prior 48h high with expanding volume now contribute score points. Volume expansion is graded rather than giving the same points to every ratio above 1.5x. These heuristic weights are not calibrated and may still miss moves.
- **Breakout logic:** a confirmed breakout above the prior 48h high with expanding volume is not automatically vetoed just because the prior resistance is now behind price. Higher-timeframe overhead supply still needs review.
- **Unknown fundamentals:** tokenomics are not integrated; a `fundamentals_unknown` risk flag is set and Tier A is disabled until verified coverage exists. This is a conservative data-quality gate, not proof that Tier B/C assets are safe.
- **Separated layers:** `score` includes BTC/ETH regime; `potential_score_excluding_market_regime` measures the technical setup without that regime adjustment; `risk_score_heuristic_0_100` is a transparent penalty index, not a probability.
- **Research tiers:** A = eligible setup with high technical score and lower heuristic risk; B = eligible but less clean; C = high-risk or unconfirmed observation; REJECT = weak setup. These are not buy instructions.
- **Quality veto:** `high_execution_risk` and `needs_data_review` classifications are barred from becoming watch candidates, though they can remain visible in the research watchlist. This prevents a high technical score from overriding severe liquidity/data concerns.
- **Tokenomics boundary:** market cap, circulating supply, FDV, unlocks, holder concentration and news are not yet included because this run does not fetch a verified, consistently covered source for them. Unknown must not be treated as safe.
- **Early volume anomaly:** current closed-candle volume is compared with the previous 20 closed candles, excluding the current candle from its own baseline. A >=2x ratio is a watch feature, not proof of accumulation or a standalone signal.
- Daily trend is optional when history is short: 1h/4h history remains required, while daily regime is explicitly marked unknown.
- Short daily history is unknown rather than positive evidence. Recent listings with insufficient 1h/4h history are skipped with explicit reasons.

## First-pass historical evaluation

Run `python scripts/early_radar_backtest.py` after the quality screen. The manual GitHub Actions workflow runs this step after the technical scan and includes its reports in the artifact.

The backtest currently uses a separate simple 1h signal definition and does **not** validate the scanner’s score, 4h/daily regime, quality veto, tier, or take-profit plan. Treat its metrics as context only until the scanner’s point-in-time signal/scoring function is shared with the backtest.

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
- The scan universe is expanded to 200 current high-volume symbols, but the historical backtest remains limited to 15 current high-volume symbols. This does not solve delisted-coin or historical-universe bias.
- `early_radar_candidates.csv` and `report["candidates"]` now contain only eligible watch candidates; all scanned results are preserved separately in `early_radar_all_results.csv` and `report["all_results"]`.
- Relative strength and range compression are context clues, not standalone signals.
- Robust geometric OBO/TOBO/double-bottom recognition and fundamental/news/unlock/on-chain inputs are not integrated. The next fundamental layer should use a documented source and explicit coverage/unknown states before it can influence tiering.
- Do not lower candidate thresholds simply to generate more signals. Evaluate out-of-sample results and sample size first.

## Safety

No exchange order endpoints, order placement, trading API credentials, account access, Telegram sends or scheduled runs. This is research only.


## Large-upside target evaluation

The backtest additionally measures whether +20%, +30% and +50% price levels were touched within each horizon, median hours-to-touch, and maximum adverse excursion before a target touch. Rates use complete horizons only; an incomplete recent observation is excluded. A candle high touching a level is a historical price-path observation, not a guarantee of an executable fill, not a probability forecast, and not net profit after fees. Compare target-touch rate with adverse excursion and sample size; large targets are expected to be rare.


## Optional concise commentary

The report always keeps calculated support/resistance references and distances as structured fields. The Turkish `analysis_comment_tr` is optional: it is left empty when it would only repeat existing fields. When useful, it adds at most two short cautions, such as overhead resistance being very close, price being extended, high volume without price progress, a bearish BTC crosswind, or conflicting 1h/4h trends. The goal is to keep alerts readable and surface only context that may change a manual review.


## Review-driven early-detection and evaluation updates

- The discovery scan now considers up to 200 current symbols ranked by current 24h quote volume. This broadens coverage but does not remove historical-universe or survivorship bias; the scanner can still miss coins that were quiet before their move.
- Relative strength versus BTC, range compression and a volume-confirmed close above the previous 48-hour high contribute explicit heuristic score points. Volume anomalies are graded by size instead of receiving identical points at 1.5x and 2x. This is an unvalidated research adjustment, not proof of earlier or better signals.
- The current candle is excluded from the 48-hour support/resistance calculation. A close above that previous high with expanding volume is not automatically rejected by the limited-resistance-room flag.
- The RSI calculation now handles monotonic gains, monotonic losses and flat-price series explicitly.
- Tokenomics/fundamental data remain unavailable in the current pipeline. Each scan records `fundamentals_unknown` and blocks Tier A while this information is unknown; it no longer adds the same arbitrary risk points to every asset. This is a data-quality precaution, not a claim that lower tiers are safe.
- The normalized score scale and candidate threshold were adjusted together; the current threshold is an initial setting and still needs forward-test evidence.
- `early_radar_candidates.csv` now contains eligible candidates only. All evaluated symbols are retained in `early_radar_all_results.csv` for auditing.
- Backtest reports now purge training observations whose evaluation horizon crosses the 70/30 boundary and include a simple slippage sensitivity table (0.1%, 0.3%, 0.5%, 1.0% per side). These are assumptions, not measured execution costs.
- Critical limitation remains: the backtest signal is still not the same point-in-time, multi-timeframe scoring function as the live research scan. Do not treat its metrics as validation of scanner scores or tiers. A shared signal definition and longer point-in-time historical universe are still required.


## Claude review follow-up

- Range compression now compares non-overlapping 20-bar windows, reducing false squeeze flags caused by overlapping windows. Its score contribution is reduced from 6 to 3 points.
- Structural invalidation is now the single stop reference and R-based targets use the exact distance to it. Candidates with structural risk above 12% are excluded rather than pairing a narrow ATR risk with a much wider structural stop.
- Unknown tokenomics still veto Tier A but no longer add the same arbitrary risk penalty to every coin.
- The scanner/backtest signal mismatch remains a major limitation and is not claimed to be solved by this change. Current-volume ranking and a 15-symbol current-universe backtest still create selection bias. Multi-year point-in-time coverage and a shared scanner/backtest signal module remain required before score thresholds can be calibrated.


## Follow-up validation implementation

- Scanner and backtest import shared deterministic technical helpers. The baseline signal predicate is shared, but the full multi-timeframe candidate/tier decision is still not replayed historically; scanner score/tier validation remains incomplete.
- Scanner computes 30/60/90-day relative strength versus BTC when enough closed daily bars exist. Persistent strength over at least two long horizons scores more than a single 4h burst.
- Backtest requests up to 1,095 days of hourly candles using CCXT `since` pagination, subject to MEXC history/API availability. Actual candle count is authoritative.
- A deterministic matched-count random-entry baseline is reported with the same evaluation/cost assumptions, minimum spacing and complete-horizon eligibility.
- Stop/target outcome summaries include fee/slippage scenarios for 0.1%, 0.3%, 0.5% and 1.0% slippage per side. Costs are modeled assumptions, not measured fills.


## OBV proxy and rolling out-of-sample review (2026-10-10)

- The scanner now calculates a 20-candle signed-volume ratio from closed OHLCV candles. If the signed-volume ratio is at least 0.20 while the 20-candle price return stays between -2% and +4%, it records an `obv_accumulation_watch` and adds only 3 heuristic points. This is a research flag, not proof of hidden/whale accumulation; candle direction is only a proxy for buy/sell aggressor volume.
- True CVD is not calculated: it requires trade-level aggressor-side information. The scan must not label the OHLCV proxy as CVD.
- The backtest records the OBV proxy at baseline signal time and adds fixed-parameter rolling out-of-sample fold summaries over later portions of each symbol's history. These folds assess stability only. No threshold/weight optimization is performed, and the baseline trigger remains distinct from the scanner's full multi-timeframe score/tier engine.
- The OBV feature is intentionally low-weight and separately reported. Its usefulness must be assessed against sample size, adverse excursion, transaction-cost scenarios, and the matched-count random-entry baseline before increasing its influence.


## Early watchlist (exploratory layer)

The early watchlist is separate from eligible watch candidates. It scores several point-in-time clues that can appear before a breakout: non-overlapping range compression, positive OHLCV-derived OBV-style flow while price is contained, persistent relative strength, moderate volume expansion before a large 1h candle, and price near EMA20. It requires a score of 15 (initial uncalibrated threshold) and reports its reasons. It does not relax candidate vetoes or imply a buy recommendation. More false positives are expected; a move with no observable precursor can still be missed. Evaluate this layer on a broad historical universe, including missed movers and adverse excursion.
