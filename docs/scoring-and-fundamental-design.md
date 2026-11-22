# Scoring and Fundamental-Analysis Design (Research Specification)

> This is a future research/design specification, not the current live alert policy. The live radar uses stage-based 1h/4h/1d structure and has no score threshold. Scores are diagnostic only. The 15m live module was removed to match the 3-hour schedule and reduce unnecessary API calls. Verified fundamentals/news remain unintegrated.

## Core objective
Find a small number of spot-only candidates with an actionable entry area and asymmetric upside over roughly 6 hours to 7 days. The system must not promise certainty or equate a score with win probability.

## Do not add indicator points naively
Many indicators measure overlapping information. For example, SAR, SuperTrend, moving averages, and candle momentum may all reflect the same recent price move. Treat them as grouped evidence and cap each group's contribution. Avoid counting the same event twice (e.g. a breakout candle's volume and the same candle's momentum as independent full bonuses).

## Candidate score dimensions (initial research hypothesis, not calibrated weights)
- Reversal / market structure: 25 points. TOBO, double bottom, OBO failure/rejection, well-defined 4h swing structure, liquidity sweep and support response. Pattern names alone earn no points; measurable geometry and confirmation are required. The heuristic Libra module is not part of the live system.
- Upside room / asymmetry: 25 points. Distance to meaningful resistance, multi-timeframe structure, measured-move scenario, volatility-adjusted target room, and realistic reward relative to invalidation. Penalize overhead supply and already-extended moves.
- Entry quality: 20 points. Is the current price actually inside a defensible entry zone? Include distance from support/retest, slippage/spread, invalidation distance, and avoid chasing a large candle.
- Volume / flow evidence: 15 points. Volume must be interpreted with candle close/location, wick/body, price response, taker-flow data when reliably available, CMF or related flow proxies, and evidence of absorption/distribution. Volume alone is never bullish evidence.
- Market regime / momentum confirmation: 15 points. BTC and ETH 1h/4h/1d regimes plus grouped confirmation from trend indicators and closed-candle structure. Avoid double-counting correlated indicators.

Weights must be evaluated by walk-forward tests and ablation tests. They are not claims of optimality. If tests show a different allocation generalizes better, change it.

## Fundamental layer: independent evidence, not a simple additive bonus
Fundamental analysis is a separate evidence layer. It should adjust eligibility, confidence, and risk flags, and only contribute a capped amount to the final score after its incremental value is validated.

Evaluate:
- Project/product progress and evidence of actual use.
- Tokenomics: circulating vs total/max supply, emissions, unlocks, vesting, concentration, treasury/team allocations where reliable.
- Catalysts: official listings, releases, integrations, upgrades, governance and other verifiable events.
- On-chain activity when applicable and from a trustworthy source.
- Source quality, timestamp, originality, corroboration, and whether the event was already priced in.
- Conflicts between the story and price/flow behaviour.

Missing data is marked unknown, not automatically positive or negative. Low-confidence claims must not create a positive score.

## News reaction and manipulation handling
A positive headline is not a buy signal. Classify each event by source quality, novelty, materiality, timestamp, and corroboration. Compare price, volume, spread, wick structure, and order-flow proxies before and after the event.
- Positive news + no reaction: label as unconfirmed/unpriced, not as a guaranteed future catalyst. Monitor only if structure and entry quality remain strong.
- Positive news + large upper wick, poor close, widening spread, or price failing to advance despite abnormal volume: flag possible distribution / sell-the-news.
- Anonymous, unverifiable, recycled, contradictory, or engagement-bait claims: do not award a positive catalyst score; raise a misinformation risk flag.
- Sudden pump with thin liquidity, concentrated holders, extreme spread, or abnormal volume without durable closes: flag possible manipulation and block high-priority status until risk is resolved.
- Confirm news from official project channels and independent reliable sources where possible. A project post verifies that the project said something, not that the claim itself is true.
- Never infer order-book imbalance or buyer/seller identity from candle volume alone.

## Gates before any alert
A candidate can have a strong structure score and still be rejected:
- stale/missing data or no usable closed candles;
- poor liquidity/spread for a plausible entry size;
- no defensible entry area or invalidation level;
- insufficient realistic upside after costs;
- price already extended or target space blocked by nearby resistance;
- severe BTC/ETH risk regime, unless a separately validated relative-strength exception applies;
- credible fraud/manipulation or unresolved material-news risk.

## Backtesting requirements
- Use only information available at the signal timestamp; no future news, future candle values, or revised labels.
- Use closed candles and realistic signal latency, spread, fees and slippage.
- Track 6h, 24h, 3d and 7d returns; maximum favourable/adverse excursion; target-before-invalidation outcomes; missed opportunities; and rejected-candidate reasons.
- Split by time (walk-forward), avoid random leakage, and evaluate bull, bear, sideways, and high-volatility regimes.
- Compare technical-only vs fundamental-only vs combined model. Keep the fundamental layer only if it adds out-of-sample value.
- Score is a ranking until calibrated. It must not be shown as a win probability unless independently calibrated and validated.
- Include delisted/failed tokens and historical universe membership where reliable data permits, to reduce survivorship bias.

## Alert policy
No automatic orders. Current Telegram eligibility is stage-based rather than score-based: actionable early entry requires independent preparation evidence with 4h structure, daily context, relative strength, liquidity, structural invalidation and at least 1.5R target room; confirmed breakout requires a closed 1h resistance break, relative-volume confirmation and positive 4h relative strength versus BTC. TP1 is the nearest supported structural resistance, not a fixed +20% floor. This policy is implemented separately from the future score dimensions above.
