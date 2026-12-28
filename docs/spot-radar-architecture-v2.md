# Spot Radar — Research Architecture v2

## Mission

Find spot-market assets showing early, measurable demand absorption before a major move. The core strategy remains **Volume-led Early Accumulation**. The system is research/alerting only and must never place orders.

## Discovery engines

These engines are independent candidate generators, not a strict AND-chain:

1. **Volume anomaly** — per-asset and, when data permits, time-of-day-normalized relative volume, dollar volume and trade-count anomaly.
2. **Early accumulation** — price progress remains limited while executed spot demand improves, support holds and sell pressure is absorbed.
3. **Structural reversal** — base formation, support sweep/reclaim, higher lows and VWAP recovery.
4. **Breakout preparation** — compression, range contraction, resistance proximity and improving structure.
5. **Momentum ignition** — fresh spot-led expansion with relative strength, while avoiding late/chased moves.

A candidate from any engine is subsequently qualified by liquidity, manipulation risk, market regime and data-quality layers.

## Evidence layers and implementation status

The machine-readable status is in `config/early_radar_rules.json` under `research_architecture_v2.layers`.

| Layer | Required evidence | Current status |
|---|---|---|
| 1. Universe and execution quality | All active Binance Spot pairs across quote assets, 24h quote volume, spread/depth snapshot and data quality | Partial — all-active-pair broad scan plus candidate-only book enrichment; historical membership and full depth coverage remain incomplete |
| 2. Volume anomaly | RVOL, volume Z-score, UTC time-of-day baseline and trade-count anomaly | Partial — RVOL/Z-score/TOD; quote volume estimated, trade count unavailable |
| 3. Spot demand/absorption | Trade-derived Spot CVD, taker ratio, price impact and support/VWAP absorption | Partial — recent verified Binance aggressor-side sample and derived support/spring; no historical trade archive |
| 4. On-chain, holders and tokenomics | MVRV, SOPR, whale cohorts, exchange netflow/reserves, float, unlock pressure and concentration | Not integrated — free broad point-in-time source not established |
| 5. Derivatives and liquidation context | OI, funding, long/short imbalance, liquidations, sweep/reclaim and spot/perpetual divergence | Partial — public OI/funding and optional ratios; liquidations/history not validated |
| 6. Order-book liquidity | Spread, ±1%/±2% depth, cancellation/fill behavior and slippage curve | Partial — current spread/depth snapshot; no sequence/cancel-fill or impact model |
| 7. Technical structure | Weekly/daily/4h context, EMA50/200, bases, ATH price discovery, BBW, ADX/DI and breakout/retest | Partial — OHLCV BBW/ADX/DI/VWAP/EMA, RSI/MACD, ATR, base-range compression/duration, support-test count, spring, confirmed higher lows, breakout retest, prior-ATH context and 20/48/96 levels |
| 8. Catalysts and fundamentals | Verified news/listings, tokenomics events, organic development, protocol revenue and token value capture | Not integrated — primary-source and point-in-time registry pending |
| 9. Market and sector regime | BTC regime, BTC dominance, ETH/BTC, breadth, sector strength and coin relative strength | Partial — BTC EMA50/200, asset-vs-BTC and ETH-vs-BTC; dominance/breadth pending |
| 10. DEX discovery | Pool liquidity, holder growth, organic activity and contract/deployer risk | Partial — public pool/liquidity/volume/txns/age; holders and contract risk unknown |
| 11. Risk and manipulation | Wash-trading, spoofing, thin depth, concentrated supply, exchange inflows, unlock and leverage risk | Partial — public GoPlus EVM contract flags; wash-trading/spoofing and holder/deployer labels pending |
| 12. Outcome validation | Forward targets, target-before-stop, MFE/MAE, time-to-target and net-after-cost outcomes | Partial — single-symbol replay, next-bar entry, structural/fixed/dynamic ATR exits; broad universe pending |

**Status discipline:** partial means only the explicitly listed existing subset is present. A planned metric is not a live feature. Missing data is `unknown`, never a bullish score or an implicit pass.

## Token supply and unlock policy

Do not hard-reject a token solely because circulating supply is below 70–80%. Instead measure:
- circulating supply / total and maximum supply, with source and timestamp;
- unlock quantity and percentage of current float over 30, 90 and 180 days;
- unlock value relative to average daily spot dollar volume and available depth;
- recipient type, vesting schedule, concentration and whether unlocked tokens are actually transferable.

Large near-term unlocks can reduce candidate priority or increase risk. A completed unlock schedule is not proof of low sell pressure: treasury, foundation, insider and holder concentration still matter.

## Spot-flow and order-book interpretation

Spot CVD must come from executed trade/taker-side data where possible. OBV and candle-volume estimates are not equivalent to trade-derived CVD.

Potential absorption requires a combination of rising/improving Spot CVD, limited adverse price progress, defended support/VWAP and subsequent confirmation. High volume with flat price alone is ambiguous and may be distribution.

Order-book walls are ephemeral and can be spoofed or cancelled. Use depth and spread to estimate executable liquidity, but weight executed trades and realized price impact more heavily than displayed walls.

## Regime, sector and relative strength

BTC trend, BTC dominance, ETH/BTC, market breadth and sector relative strength are context modifiers, not universal hard gates. Coin resilience during BTC weakness is useful evidence, but a single intraday divergence is not proof of institutional accumulation.

Narrative/sector labels require timestamped, source-attributed evidence. Do not infer a narrative from social hype alone.

## Higher-timeframe and fundamental context

Weekly and daily structure, the 200-day EMA and ATH price discovery are confirmation/context modules. They must not suppress early-base discovery merely because a coin has not yet reclaimed its 200-day average. ATH breakout is not automatically an entry: liquidity, retest quality and chase risk still apply.

GitHub activity should measure sustained, organic development rather than raw commit counts. Protocol revenue and TVL matter only when the token has a credible value-accrual mechanism. Market-cap/TVL below 1 is not a standalone undervaluation signal.

## Liquidation and DEX data

Liquidation heatmaps are optional positioning context, not evidence of market-maker intent or a reliable price magnet. A support sweep is relevant only when price reclaims the level and spot demand confirms.

DEX assets are analyzed in a separate universe and scale. Pool liquidity, holder distribution, organic trade activity, deployer links and contract risks must be checked before a DEX candidate can be compared with CEX spot assets.

## Validation gate

Before any feature affects production ranking or Telegram eligibility:
1. Use point-in-time data and closed candles; enter no earlier than the next executable bar.
2. Use the same feature/scoring implementation in live scan and replay.
3. Include broad historical universe and delisted assets where obtainable; disclose coverage gaps.
4. Run walk-forward and untouched out-of-sample tests across distinct market regimes.
5. Resolve same-bar stop/target ambiguity conservatively and include fees, spread, slippage and impact.
6. Run ablations for each metric and discovery engine.
7. Report precision, recall/capture of +20%/+30% moves, lift over base rate, false-positive cost, MFE/MAE, time-to-target and net outcomes.
8. Do not display probabilities until calibrated on sufficient independent out-of-sample observations.

No external paid data dependency is introduced by this architecture. Any unavailable public metric remains explicitly unavailable rather than being fabricated.


## Exhaustive recommendation mapping and feature implementation

The source-by-source disposition, full feature calculation contracts, threshold experiment grid, evidence-family conflict rules and explicit rejected forms are maintained in:
- `docs/spot-radar-recommendation-matrix-v2.md`
- `config/spot_radar_feature_contracts_v2.json`

Research-only OHLCV/trade primitives are in `scripts/spot_radar_features_v2.py`. They calculate past-only volume baselines, BBW, ADX/DI, VWAP, EMA50/200, prior 20/48/96-bar levels, ATR comparison levels and signed executed-trade CVD when aggressor-side semantics are verified. They do not rank candidates or affect Telegram.

**Integration status:** a free/public CCXT spot adapter, optional Binance USD-M perpetual context adapter, public DexScreener pool adapter, shared point-in-time research pipeline and single-symbol replay now exist on this branch. The spot adapter supplies closed OHLCV, a recent verified aggressor-side trade sample, order-book spread/depth and BTC/ETH benchmark context. The DEX adapter is separate from CEX spot and is complemented by public GoPlus EVM token-security flags (risk indicators only, not a safety guarantee). The derivatives adapter supplies OI/funding where supported. On-chain MVRV/SOPR, whale labels, unlocks, social attention, verified catalysts, protocol fundamentals and GitHub continuity remain deferred because broad, reliable, free, point-in-time data coverage is not yet established.

The shared research entry point `scripts/spot_radar_v2_pipeline.py` is called by both the public spot collector and `scripts/spot_radar_v2_replay.py`. The replay uses only the decision-time historical prefix, enters at the next bar open, and compares fixed ATR, prior-20-bar structural support and causal dynamic ATR trails. Dynamic stops use only prior-bar ATR and prior high-water marks. This is a shared research path, not a live production scanner path.

Measurement limitations remain material: CCXT unified OHLCV quote volume is estimated as close × base volume; trade count is unknown; recent trades are not a historical tick archive; current order-book depth cannot measure cancellation/spoofing; DEX pool activity does not prove organic users, and GoPlus flags do not guarantee contract safety; and the replay is currently one symbol/CSV at a time. No broad historical point-in-time universe or out-of-sample performance claim exists. The modules remain isolated from the legacy scanner and Telegram notifier.


## Multi-symbol batch replay

`scripts/spot_radar_v2_batch_replay.py` accepts a directory containing one CSV per symbol and reuses the existing single-symbol replay for candidate generation. It evaluates the baseline on every eligible decision bar using the same closed-bar prefix, next-bar-open entry, decision-time ATR stop, forward outcome evaluator, costs and conservative same-bar stop-first policy.

The JSON report includes per-symbol data-quality counts (invalid numeric/OHLC rows, duplicate timestamps and detected gaps), baseline target hit rates, candidate precision, descriptive lift, candidate capture relative to all baseline hits, and a greedy non-overlapping candidate-event sensitivity subset. Candidate events are also exported to CSV.

**Interpretation limits:** decision windows overlap and are correlated. The report marks this explicitly; raw hit rates, lift and capture are descriptive only, not independent-trial estimates or calibrated probabilities. The non-overlapping subset is a sensitivity check and does not replace point-in-time universe reconstruction, walk-forward testing, or untouched out-of-sample validation. The batch tool processes user-supplied CSVs only; it does not fetch historical market data or establish broad-universe coverage.


## All-active Binance Spot universe integration

A dedicated read-only runner is available at \`scripts/binance_spot_full_universe_scan.py\`. Unlike the legacy USDT/top-N adapter helper, this entry point includes every market marked active Spot by Binance market metadata, across all quote assets, with no minimum-volume or top-N filter. Missing ticker fields do not remove a market. Liquidity is retained as a qualification/risk dimension rather than a universe exclusion.

The broad pass requests closed 5m/15m/1h/4h candles for every discovered pair and evaluates the five discovery engines. Recent public trades and one order-book snapshot are requested only for selected candidates to control request weight. The candidate enrichment limit never changes broad-universe membership. The runner writes timestamped universe JSON, per-symbol JSONL and a summary with counts/errors.

This closes the **current Binance Spot active-pair coverage path**, but does not create a historical/delisted universe. Nor does it make unavailable external evidence appear: whale labels, SOPR/MVRV Z-score, verified historical float/unlocks, social bot ground truth, complete liquidation history and historical L2 remain unknown until source-specific data is configured and validated. See \`docs/spot-radar-v2-full-binance-universe.md\` for the operator contract and manual command.

The scanner is not scheduled and does not start on commit. It does not use account credentials, place orders or send Telegram messages. A full run can take substantial time; actual universe count, per-timeframe coverage and symbol errors must be read from its output before claiming that a run covered every market successfully.


## Post-installation forward measurement

The all-market scanner writes timestamped per-symbol/per-timeframe JSONL decisions. \`scripts/binance_spot_forward_outcomes.py\` consumes those logs only after the forward horizon has matured, fetches future public Binance candles, enters at the next bar open, applies a decision-time 2x ATR14 stop, and evaluates +10/+20/+30 target-before-stop outcomes with fees/slippage and conservative same-bar handling. Raw overlapping decision metrics and separately deduplicated symbol/timeframe/engine episode metrics are both reported.

This is distinct from historical replay: it measures only decisions actually recorded after the scanner is installed and run. Until such scan logs exist and their horizons mature, post-installation success rates are **not available**. The evaluator is manual; no schedule or live scan is enabled.


The historical archive planner also supports \`--all-spot\` in \`scripts/spot_radar_current_universe_archive_plan_v2.py\`, generating explicit Binance Data Vision archive candidates for all currently trading Spot symbols across quote assets without a top-N or quote-volume cutoff. It only creates a manifest; archive objects still require checksum-verified downloads, and today's active universe does not reconstruct delisted historical membership.


## Uncapped, evidence-qualified upside objectives

The shared pipeline now attaches \`target_plan\` using \`scripts/spot_radar_target_planner_v2.py\`. The plan is not restricted to +20/+30: it considers nearest overhead prior-high/ATH levels, a pre-breakout 48-bar base-height measured move only after breakout confirmation, and 1.5x/2.5x/4x/6x/8x decision-time ATR extensions. Output bands include below +20%, +20–30%, +30–50%, +50–100% and +100%+.

The planner also attaches supporting/missing evidence for volume expansion, positive executed Spot flow, relative strength, ADX/DI, VWAP, BTC regime, breakout confirmation and liquidity. A +100%+ level is explicitly an extreme-stretch scenario; it is not a forecast or calibrated probability. Missing supply/unlock, contract, liquidity or market evidence remains a risk flag. The prior base width is shifted one candle so the breakout candle cannot inflate its own measured-move projection.

The post-installation evaluator reads each recorded snapshot's own target levels and measures those exact percentage scenarios against matured future candles, with next-bar-open entry, decision-time ATR stop, fees/slippage and conservative same-bar handling. Until enough post-installation decisions mature, no forward success rate exists.


Primary upside objectives start at +20%. Any sub-20% prior-high/resistance levels are retained as intermediate checkpoints, not presented as the main target. If no computed scenario reaches +20%, the system reports that no qualifying objective is currently supported and does not fabricate one. Forward target-before-stop statistics use only recorded primary objectives at or above +20%; MFE/MAE and stop outcomes remain available even when no qualifying objective exists.
