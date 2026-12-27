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
| Universe and execution quality | Spot universe, dollar volume, spread, depth and slippage | Partial |
| Volume anomaly | RVOL, volume Z-score, trade count, time-of-day baseline | Partial |
| Spot demand/absorption | Trade-derived Spot CVD, taker ratio, price impact and absorption | Not integrated |
| Tokenomics/unlocks | Float ratio, 30/90/180-day unlocks, unlock vs float and daily liquidity, holder concentration | Not integrated |
| Derivatives context | OI, funding, liquidation and spot/perpetual divergence | Not integrated |
| Order-book liquidity | Spread, ±1%/±2% depth, cancellation/fill behavior | Partial |
| Technical structure | Weekly/daily/4h context, 200-day EMA, bases, ATH and breakout/retest | Partial |
| Development/fundamentals | Organic GitHub activity, developer continuity, protocol revenue and token value capture | Not integrated |
| Market/sector regime | BTC regime, BTC dominance, ETH/BTC, sector breadth and coin relative strength | Partial |
| DEX discovery | Pool liquidity, holder growth, organic activity and contract risk | Not integrated; separate universe |
| Liquidation sweeps | Sweep/reclaim and liquidation clusters | Not integrated |
| On-chain/valuation | TVL change, market-cap/TVL, exchange flows, MVRV and SOPR | Not integrated |
| Outcome validation | Forward targets, MFE/MAE and time-to-target | Partial |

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

**Integration status:** feature contracts and deterministic primitives exist; external feeds (on-chain, social, tokenomics, derivatives, L2 orderbook, DEX and fundamentals) are not connected. The new primitives are not yet the shared live/replay scoring path. This architecture is not production-complete until that shared path, point-in-time data adapters, broad historical replay and out-of-sample validation are implemented and pass.


The isolated shared research entry point is `scripts/spot_radar_v2_pipeline.py`. It consumes one symbol's closed OHLCV, optional aggressor-side trades and timestamp-aligned context, then calls the v2 feature primitives and independent discovery engines. A future live adapter and replay adapter can call this same entry point. It is not currently wired into the legacy live scanner or notifier.

The outcome evaluator `scripts/spot_radar_v2_outcomes.py` measures +10/+20/+30 target paths, target/stop ordering, MFE/MAE, time-to-target and round-trip fees/slippage. Same-bar stop/target collisions resolve stop-first. It is a research measurement primitive and is not yet wired to a broad point-in-time historical universe.
