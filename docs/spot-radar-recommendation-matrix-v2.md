# Spot Radar v2 — Exhaustive Recommendation Inventory

**Status:** research architecture specification. This file is not evidence that every data feed or feature is implemented.  
**Strategy:** Volume-led Early Accumulation.  
**Operating mode:** spot research and alerts only; no order execution.  
**Scope:** recommendations from Grok, Claude, Google and all later user-supplied research. Duplicate ideas are consolidated, but every distinct idea is dispositioned below.

## Disposition vocabulary

- **ACCEPT** — belongs in the architecture as a required concept.
- **ACCEPT_MODIFIED** — retain the useful idea, change its implementation to avoid a false universal rule or weak proxy.
- **TEST** — implement as a candidate feature/parameter experiment; it cannot influence production ranking until ablation and out-of-sample validation.
- **DEFER_DATA** — accepted concept, but no verified free/public data adapter or sufficient historical point-in-time coverage is currently established.
- **REJECT** — do not carry into the new system in the proposed form; rationale is recorded.

## Source-by-source inventory

| Source / recommendation | Disposition | Engine / layer | Implementation contract and reason |
|---|---|---|---|
| Grok: abnormal volume before price expansion | ACCEPT | Volume Anomaly | Per-symbol RVOL, volume Z-score, quote-volume and trade-count surprise; normalize by asset and time-of-day where history permits. |
| Grok: compare volume with price response | ACCEPT | Early Accumulation | Measure return/range expansion per unit of quote volume; high turnover with little progress is ambiguous until taker flow and support behavior confirm absorption. |
| Grok: Spot CVD and taker buy/sell | ACCEPT / DEFER_DATA | Spot Demand | Trade-derived aggressor-side signed volume; OBV/candle estimates are explicitly not CVD. Requires exchange trade stream/history. |
| Grok: on-chain confirmation | ACCEPT / DEFER_DATA | On-chain | Exchange netflows, reserve changes, large-holder supply share and wallet cohort changes; chain/token coverage and timestamp quality must be reported. |
| Grok: social interest / attention | ACCEPT_MODIFIED / DEFER_DATA | Catalyst & narrative | Measure unique authors, post velocity, engagement velocity, sentiment dispersion and cross-source breadth; bot/duplicate filtering and source timestamps required. Social hype alone is not demand proof. |
| Grok: +20% target and filter 3–5% noise | ACCEPT_MODIFIED | Validation | Track +10/+20/+30% outcomes and noise separately. 3–5% is not a universal rejection threshold; test net outcomes, costs and time-to-target. |
| Claude: MEXC USDT universe | ACCEPT_MODIFIED | Universe | Exchange is a source, not a strategy constraint. Use broad eligible USDT spot universe with exchange-source provenance, listing age, symbol mapping and liquidity checks. |
| Claude: $1M 24h quote volume | TEST | Universe / liquidity | Test $1M as one universe boundary against lower/higher bands and dynamic liquidity percentiles. Never hard-code as universal proof of quality. |
| Claude: 4h Bollinger Band Width squeeze | ACCEPT / TEST | Breakout Preparation | BBW = (upper-lower)/middle; percentile versus its own rolling history. Test lookbacks and compression persistence. |
| Claude: 4h base / higher lows | ACCEPT | Structural Reversal | Confirmed pivots on closed bars; latest pivot sequence must be monotonic. Correlated swing/double-bottom clues count as one price-structure evidence family. |
| Claude: TOBO / inverse head-and-shoulders | ACCEPT_MODIFIED / TEST | Structural Reversal | Pattern is descriptive until neckline break/retest and independent flow confirmation. Never award a second independent vote to the same pivot structure. |
| Claude: BTC strength | ACCEPT_MODIFIED | Market regime | BTC 1h/4h/daily regime and coin relative strength vs BTC; context modifier, not a blanket gate that hides idiosyncratic strength. |
| Claude: 1h resistance break + 3x volume | TEST | Momentum Ignition / Breakout | Closed 1h breakout against prior rolling resistance; test 1.5x, 2x, 2.5x and 3x normalized volume. 3x is an experiment, not a universal requirement. |
| Google: $10–15M quote volume | TEST | Universe / liquidity | Compare fixed $1M and $10–15M thresholds with per-symbol liquidity percentile, depth and slippage. High volume alone does not guarantee executable liquidity. |
| Google: BTC strength | ACCEPT_MODIFIED | Market regime | Same regime module as Claude; avoid duplicate score contribution. |
| Google: BBW squeeze | ACCEPT / TEST | Breakout Preparation | Same normalized BBW feature; ablate separately by timeframe and lookback. |
| Google: 20-candle breakout | ACCEPT / TEST | Breakout / Momentum | Prior 20 closed bars' high/low; exclude current candle from reference; compare 20/48/96-bar windows and retest quality. |
| Google: 1.5–2.5x volume and 2.5x threshold | TEST | Volume / Breakout | Test a grid of 1.5x, 2x, 2.5x, 3x with time-of-day and asset normalization; no fixed universal cutoff. |
| Google: ADX / DI | ACCEPT / TEST | Trend quality | ADX(14), +DI/-DI and their spread on 1h/4h; use as trend-strength/context, not a standalone direction signal. |
| Google: dynamic ATR trailing | ACCEPT / TEST | Exit research | Compare ATR multiples and volatility-regime-aware trailing against structural invalidation and fixed target baselines. No live order management in this research-only project. |
| Later: MVRV Z-score | ACCEPT / DEFER_DATA | On-chain valuation | Chain-specific realized-cap data, point-in-time snapshots, asset applicability; not available for every token. |
| Later: SOPR | ACCEPT / DEFER_DATA | On-chain valuation | SOPR and sustained reclaim of 1.0 are context only; require cohort/chain methodology and timestamped source. |
| Later: whale wallets / supply share | ACCEPT / DEFER_DATA | On-chain holders | Cohort balances, concentration, exchange-linked entities and change over time; entity labels are uncertain and must carry confidence. |
| Later: exchange netflow / reserves | ACCEPT / DEFER_DATA | On-chain holders | Net deposits/withdrawals and reserve trend; distinguish exchange wallet relabeling from actual flows. |
| Later: CVD / absorption | ACCEPT | Spot Demand | Signed taker volume, CVD slope/divergence, price impact and support/VWAP defense. Flat price + rising CVD alone is insufficient. |
| Later: orderbook ±1% / ±2% depth | ACCEPT / DEFER_DATA | Execution quality | Bid/ask depth bands, spread, depth imbalance and estimated slippage. Snapshot data is ephemeral and not a spoof-proof directional signal. |
| Later: cancellation/fill behavior | ACCEPT / DEFER_DATA | Execution quality | Cancel-to-trade and replenishment/depletion rates; require sequence-level L2 data. |
| Later: BBW, ATR%, VWAP, RSI, MACD, ADX/DI | ACCEPT_MODIFIED | Technical context | Consolidate into volatility, trend, flow and structure families. Avoid correlated indicator double-counting. MACD is supporting only. |
| Later: Spring / sweep and reclaim | ACCEPT_MODIFIED | Structural Reversal | Closed-candle sweep below confirmed support followed by reclaim; Spot demand must confirm. |
| Later: RVOL / squeeze / trade count | ACCEPT | Volume Anomaly | Per-asset baselines, multiple timeframes and time-of-day normalization. |
| Later: BTC dominance, ETH/BTC, breadth, sector strength | ACCEPT / DEFER_DATA | Market regime | Context modifiers and sector-relative ranking; no universal market-wide veto. |
| Later: 5m / 15m observations | ACCEPT_MODIFIED / TEST | Event timing | Optional event-resolution windows for trade-flow and breakout timing. They do not replace 1h/4h/daily structure or become hard gates. |
| Later: weekly/daily structure, EMA50/200, ATH discovery | ACCEPT_MODIFIED | Higher timeframe | Daily/weekly context and EMA50/200; ATH discovery is a price-discovery state, not an automatic entry. Avoid requiring a 200D reclaim for early-base discovery. |
| Later: unlocks / circulating float | ACCEPT / DEFER_DATA | Tokenomics | 30/90/180-day unlock amount as % float, relative to average daily spot volume/depth, recipient type and concentration. No universal 70/75/80% float cutoff. |
| Later: market cap / 24h volume | TEST | Liquidity / manipulation | Diagnostic feature only; can be distorted by wash trading and low float. Validate incremental value. |
| Later: liquidation heatmaps | ACCEPT_MODIFIED / DEFER_DATA | Derivatives context | Positioning context only; do not infer market-maker intent or price magnet. Sweep/reclaim needs spot confirmation. |
| Later: OI / funding / long-short imbalance | ACCEPT_MODIFIED / DEFER_DATA | Derivatives context | Contextual leverage/crowding features; rising OI or positive funding is not directional proof. Compare spot vs perpetual flow. |
| Later: DEX pool liquidity / new wallets / holder growth | ACCEPT / DEFER_DATA | DEX engine | Separate DEX universe and score scale; pool depth, holder distribution, organic activity, deployer/contract risk and honeypot checks. |
| Later: catalyst / news / partnership / listing | ACCEPT_MODIFIED / DEFER_DATA | Catalyst | Verified primary source, publication timestamp, novelty, affected token, event time and confidence. Unverified social claims never count as verified catalysts. |
| Later: tokenomics, protocol revenue, TVL | ACCEPT_MODIFIED / DEFER_DATA | Fundamentals | Revenue/TVL only where token value capture is credible; market-cap/TVL below 1 is not standalone undervaluation. |
| Later: GitHub development | ACCEPT_MODIFIED / DEFER_DATA | Development | Active developer continuity and organic work; discount bots, forks, generated commits and empty commits. |
| Later: accumulation duration / range / support tests | ACCEPT | Early Accumulation | Base duration, range width, accumulated quote volume, support-test count and selling absorbed per test. |
| Later: breakout, retest and former resistance hold | ACCEPT | Breakout | Closed-bar breakout, former resistance retest/hold, renewed spot CVD and volume follow-through. |
| Later: MFE / MAE / target-before-stop | ACCEPT | Validation | Record +10/+20/+30, target-before-stop, MFE/MAE, time-to-target, fees/spread/slippage and false-positive cost. |
| Later: independent discovery engines | ACCEPT | Architecture | Five independent generators; do not force every feature into a single AND chain. |
| Later: risk/manipulation checks | ACCEPT | Risk | Wash-trade suspicion, low depth, concentrated holders, exchange inflows, unlocks, spoofing, extreme funding and source credibility. |

## Canonical architecture

### Independent discovery engines
1. Volume Anomaly
2. Early Accumulation
3. Structural Reversal
4. Breakout Preparation
5. Momentum Ignition

Each engine may create a research candidate independently. Shared qualification then evaluates data quality, execution liquidity, manipulation risk, market regime and target/stop feasibility.

### Evidence layers
1. Broad spot universe and listing/data quality.
2. Volume anomaly and time-of-day baselines.
3. Executed spot demand, CVD and absorption.
4. On-chain holders, exchange flows and valuation.
5. Derivatives positioning and spot/perpetual divergence.
6. Orderbook depth, spread, cancellation/fill and slippage.
7. Technical structure, volatility, trend and breakout/retest.
8. Verified catalysts, tokenomics and development/fundamentals.
9. BTC/ETH regime, breadth, sector and relative strength.
10. Separate DEX discovery universe.
11. Manipulation, supply and execution risk.
12. Shared point-in-time outcome measurement and validation.

## Feature calculation contracts

| Feature family | Core calculations | Primary timeframe | Missing-data behavior |
|---|---|---|---|
| Volume surprise | RVOL = current quote volume / same-symbol baseline; rolling Z-score; trade-count Z-score; quote-volume change | 5m/15m/1h/4h | Unknown if baseline/history insufficient. |
| Time-of-day RVOL | Current bucket volume / median volume for same UTC bucket across prior comparable days | 5m/15m/1h | Unknown until enough same-bucket observations; no synthetic default. |
| Price/volume efficiency | Absolute return and true-range expansion per quote-volume unit; close location and wick rejection | 5m/15m/1h | Null when volume is zero or history incomplete. |
| Spot CVD | Signed executed notional from aggressor side; cumulative sum and rolling slope | Trade/1m/5m/15m/1h | Unknown without aggressor-side trade data; OBV is separate proxy. |
| Absorption | Sell taker pressure + defended support/VWAP + limited downside impact + subsequent recovery | 5m/15m/1h/4h | Unknown if any required evidence family is absent. |
| BBW | (BB upper - BB lower) / BB middle; rolling percentile and squeeze duration | 1h/4h/1d | Unknown until minimum lookback. |
| ADX/DI | Wilder ADX(14), +DI, -DI and DI spread | 1h/4h/1d | Unknown until valid true-range history. |
| Breakout | Close above prior N-bar high; N in {20,48,96}; current bar excluded; volume confirmation and retest hold | 1h/4h | Unknown if fewer than N closed bars. |
| ATR management | ATR(14) in price and %; trailing stop variants using tested multiples | 1h/4h | Research-only; never silently substitute for structural invalidation. |
| Relative strength | Coin return minus BTC/sector return over 4h/1d/7d/30d | 4h/1d/7d/30d | Unknown if either series is missing or timestamps do not align. |
| Accumulation base | Duration, range width, quote volume, support tests and absorbed sell pressure | 1h/4h/1d | Partial evidence; no candidate promotion solely from duration. |
| Token unlock pressure | Unlock notional / float and / average daily quote volume; recipient and vesting cohort | 30/90/180d | Unknown without dated unlock schedule and supply snapshot. |
| On-chain valuation | MVRV Z-score, SOPR, exchange netflow/reserve, whale share | Chain-specific | Unknown per asset/chain; never carry a cross-chain proxy. |
| Derivatives | OI change, funding, liquidation notional, long/short imbalance, spot/perp divergence | 5m/15m/1h/4h | Unknown if contract mapping or timestamp alignment is uncertain. |
| DEX | Pool liquidity/depth, holder growth, organic trade count, deployer/contract risk | 5m/1h/1d | Separate DEX candidate state; no CEX score blending. |
| Social/catalyst | Unique author velocity, engagement velocity, source breadth, sentiment dispersion, verified catalyst novelty | 1h/4h/1d | Unknown if source coverage or bot filtering is inadequate. |

## Threshold experiments — not universal gates

The following values are experimental candidates, not defaults that automatically qualify or reject a coin:

- 24h quote volume: $1M, $10M, $15M; compare against dynamic liquidity percentiles and executable depth.
- Relative volume: 1.5x, 2x, 2.5x, 3x; compare per asset, timeframe and UTC time bucket.
- Breakout lookback: 20, 48 and 96 closed bars.
- BBW lookbacks/percentiles and squeeze duration: walk-forward parameter grid.
- ADX/DI: test strength bands and DI spread; do not select thresholds from the final test period.
- ATR trailing: multiple grid and volatility-regime variants; compare with structural stop.
- 3–5% noise filter: compare no filter vs several thresholds using net outcomes.
- +10/+20/+30 targets: report separately; do not make +20% a mandatory signal gate.
- Float ratio: continuous feature only; no universal 70/75/80% rejection line.

## Evidence aggregation and conflict rules

- Correlated indicators are grouped into evidence families. RSI/MACD/ADX are not three independent votes; higher lows and double-bottom/TOBO are one price-structure family.
- An engine creates a candidate; shared qualification can downgrade or veto for execution risk, data quality or manipulation. Absence of an optional data source is unknown, not a penalty and not a pass.
- Executed spot flow outranks displayed orderbook walls for directional evidence.
- Spot CVD + flat price is ambiguous unless support/VWAP is defended and subsequent price response confirms.
- Derivatives data modifies confidence/context; it cannot overrule contrary executed spot demand by itself.
- BTC/sector regime modifies context; it cannot automatically suppress a coin demonstrating independent relative strength.
- DEX and CEX candidates remain separate populations until independently calibrated.
- Scores are ranks/heuristics until probabilities are calibrated on independent out-of-sample data.

## Validation and release gates

1. One shared point-in-time feature and scoring library must serve live scan and replay.
2. Closed candles only; signal at time t may enter no earlier than the next executable bar.
3. No survivorship/future leakage; include delisted assets and point-in-time universe where obtainable.
4. Same-bar stop/target ambiguity resolves conservatively.
5. Include fee, spread, slippage and market impact.
6. Walk-forward and untouched out-of-sample periods across bull, bear and sideways regimes.
7. Compare current baseline, simple momentum/volume baselines, each engine, and combined engines.
8. Feature and engine ablations measure incremental lift.
9. Report precision, recall/capture of +20/+30 movers, lift over base rate, false-positive cost, alert volume, net return after costs, drawdown, MFE/MAE and time-to-target.
10. No probability display until calibration and sufficient independent samples.
11. No production rank/Telegram influence from a new data feature until coverage, point-in-time validity and out-of-sample incremental value are demonstrated.

## Explicitly rejected in proposed form

- Treating OBV or OHLCV-derived estimates as true trade-derived Spot CVD.
- Treating rising CVD with flat price as automatic accumulation.
- Treating orderbook walls or liquidation heatmaps as proof of intent.
- Universal $1M / $10–15M volume, 1.5x / 2.5x / 3x RVOL, 70–80% float or 3–5% noise cutoffs.
- Requiring every layer to pass (strict AND-chain), which would suppress early discovery when optional data is unavailable.
- Displaying heuristic scores as probabilities.
- Using market-cap/TVL <1 as standalone undervaluation.
- Counting correlated technical indicators or pivot patterns as independent evidence.
- Applying DEX scoring thresholds directly to CEX spot tokens.
- Any automated order execution in Spot Radar.


## Implementation snapshot — research branch

The dispositions above are the architecture decisions. The following records what is actually implemented in this branch; it does not imply production activation.

| Capability | Implementation | Remaining boundary |
|---|---|---|
| OHLCV volume/technical features | `scripts/spot_radar_features_v2.py` | CCXT quote volume is estimated from close × base volume; trade count unavailable from unified OHLCV |
| Support/spring/confirmed higher lows | `support_defended_20`, `spring_reclaim_20`, and right-bar-confirmed pivot logic in the feature module | Pattern thresholds and incremental value still require ablation |
| Five independent discovery engines | `scripts/spot_radar_engines_v2.py` | Experimental thresholds only; no probability |
| Shared feature-to-engine path | `scripts/spot_radar_v2_pipeline.py` | Not wired to legacy live scanner/notifier |
| Public CEX spot data | `scripts/spot_radar_exchange_adapter_v2.py` via CCXT/Binance public endpoints | Recent trade sample, estimated per-candle quote volume, current book snapshot |
| BTC/ETH regime context | Same spot adapter: BTC EMA50/200, asset-vs-BTC and ETH-vs-BTC returns | BTC dominance, sector breadth and versioned sector membership not integrated |
| Perpetual OI/funding | `scripts/spot_radar_derivatives_adapter_v2.py` via public Binance USD-M endpoints | Contract mapping exact/unique; liquidation feed and historical PIT validation pending |
| Orderbook spread/depth | Same spot adapter: spread and ±1%/±2% depth snapshots | No sequenced L2, cancel/fill, replenishment or impact calibration |
| DEX pool activity | `scripts/spot_radar_dex_research_v2.py` combining public DexScreener token-pairs and GoPlus EVM security endpoints | Separate DEX universe; holders and organic-user quality unknown |
| EVM contract-risk flags | `scripts/spot_radar_contract_risk_adapter_v2.py` via public GoPlus endpoint | EVM chain mapping only; provider flags are not an audit or safety guarantee; history not stored |
| Forward outcome measurement | `scripts/spot_radar_v2_outcomes.py` | Research evaluator only |
| Historical replay | `scripts/spot_radar_v2_replay.py` | Single-symbol CSV; next-bar entry; no broad point-in-time universe, delisted assets or historical external feeds |
| Dynamic ATR exit experiments | Causal 1.5x/2x/2.5x/3x trail grid using prior-bar ATR/high-water mark, compared with fixed ATR and prior-20 support | No selected production exit rule; compare only through out-of-sample net outcomes |

### Still explicitly deferred

- MVRV Z-score, SOPR, whale cohorts, exchange reserve/netflow and address labels.
- Circulating float, unlock schedules and recipient-level vesting.
- Social attention, bot/duplicate filtering and source-attributed sentiment.
- Verified news/listings/catalysts and official event-time history.
- Protocol revenue/TVL with token value-capture mapping.
- Organic GitHub developer continuity.
- Liquidation heatmaps and complete liquidation history.
- Holder/deployer attribution and independent DEX contract audits beyond GoPlus's current provider flags.
- Sequenced L2 cancel/fill/spoofing and market-impact curves.
- Broad sector breadth and BTC dominance history.

These remain `unknown` until a free/public source with suitable historical timestamps, coverage and reproducibility is verified. No paid data dependency is introduced.
