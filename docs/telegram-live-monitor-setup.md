# Telegram setup and live monitoring

The **Spot Early Radar Live Monitor** is a read-only research workflow. It scans public OKX and Gate.io spot market data on a fixed three-hour slot cadence using closed candles. The 100 highest-liquidity crypto pairs are checked each run; a rotating slice of another 150 pairs broadens discovery without increasing per-run scan size. It does not place orders, use exchange trading credentials, or share secrets with the exchange.

## 1. Create a separate Telegram destination

Use a dedicated channel for this spot project, separate from any futures-bot channel. Create a Telegram bot with BotFather, add it as an administrator to your channel with permission to post messages, and identify the channel's chat ID. For a private channel, the chat ID is often a negative number beginning with `-100`. Do not post the bot token in chat, source files, screenshots, or commits.

## 2. Add GitHub repository secrets

Open the repository's **Settings → Secrets and variables → Actions → New repository secret** and add:

- `TELEGRAM_BOT_TOKEN`: token provided by BotFather.
- `TELEGRAM_CHAT_ID`: the target channel's chat ID.

GitHub will not show the secret value after saving; a blank display later is normal. Do not put these values in `config/settings.json` or any committed file.

## 3. Test the connection

Open **Actions → Spot Early Radar Live Monitor → Run workflow**, choose branch `main`, tick `test_telegram`, then run it. A successful run sends one sample image card marked as a design test, not a real market signal. Untick it for ordinary scans.

If either secret is absent, the scan report is still uploaded, but the Telegram step fails visibly instead of silently reporting a successful run. A test run with missing secrets also fails visibly.

## 4. Live behavior

- Scheduled scan: fixed UTC 3-hour slots with a primary trigger at minute 17 and one offset recovery trigger at minute 47 in the middle of each slot. Both use the same persisted slot key, so scan duration cannot delay the next cycle.
- The live scanner fetches only closed 1h, 4h and daily candles. It does not fetch a separate 15m timeframe because a 3-hour schedule cannot reliably monitor transient 15m events.
- The live workflow refreshes the crypto-only ticker universe but skips the optional 60-symbol multi-timeframe history sample; that deeper quality sample remains available in the manual quality-screen workflow.
- Confirmed-breakout cards can recognize a valid break from the newest four closed 1h candles, require the breakout candle to have at least 1.5x relative volume and positive return, require the current price to hold the breakout area, plus positive 4h relative strength versus BTC, acceptable spread, valid structural invalidation, and a TP1 plan at minimum 1.5R reward/risk. No fixed +20% target is required; TP2/TP3 are later structural levels. No percentage target is fabricated when no valid resistance exists.
- Early preparation and trigger-near observations remain in scan reports and research watchlists only. They do not generate Telegram notifications, preserving early discovery without presenting unconfirmed setups as trade signals.
- At most three new confirmed-breakout cards are sent per scan. Unchanged observations are deduplicated. A confirmed breakout can bypass the cooldown after an earlier internal early-watch observation; unconfirmed observations never consume Telegram alert slots.
- Scores remain in research reports for diagnostics only. No score threshold or score-based upgrade is used to send Telegram alerts.
- Tokenized equities, ETFs and commodity wrappers are excluded before ranking; known crypto symbols are preserved through explicit guards.
- The 250-symbol scan budget keeps a liquid core and rotating discovery slice, while a bounded set of strong 24h ticker movers can be promoted inside the same fixed 250-symbol budget; no extra OHLCV scan budget is created. With roughly 1,200 eligible pairs, the rotating section cycles in about 24 hours without increasing API calls per run.
- Early preparation is recorded internally when at least two independent clues among compression, rising 1h lows, rising 1h highs and OBV-style accumulation appear near resistance, subject to risk checks. It is not sent to Telegram. Confirmed breakout requires a closed 1h resistance break, >=1.5x volume, positive 1h return and positive 4h relative strength versus BTC.
- No orders, trading APIs, or automated buying/selling are present.

GitHub Actions schedules can start late during busy periods. If the workflow is disabled by repository inactivity, enable it again from the Actions page.


## Puanları ve hedefleri doğru okuma

Telegram kartlarında puan gösterilmez ve puan eşiği kullanılmaz. Araştırma raporlarında kalan skorlar yalnızca sıralama/teşhis amaçlıdır; başarı olasılığı veya beklenen getiri değildir.

Kartta hedef fiyatın yanında son kapanış fiyatına göre yüzde mesafesi gösterilir. TP1/TP2/TP3 referans seviyeleridir, garanti değildir. TP2/TP3 için yeterli alan veya üst zaman dilimi teyidi yoksa seviye zorla üretilmez; kart bunun nedenini yazar.

Tarama başına en fazla üç teyitli kırılım kartı gönderilir. Erken hazırlık ve tetik-yakın adaylar raporda/watchlist'te tutulur, Telegram'a gönderilmez. Böylece erken hareketler araştırma tarafında izlenir ancak teyitsiz bildirimler işlem sinyali gibi görünmez. Teyitli bildirim için kapanmış 1 saatlik mumun direnç üzerinde olması, en az 1,5x hacim, pozitif 1 saatlik getiri, BTC'ye göre pozitif 4 saatlik göreceli güç, kabul edilebilir spread, geçerli yapısal stop ve en az 1,5R getiri/risk oranını sağlayan destekli TP1 gerekir. Sabit +%20 hedef şartı yoktur. Aynı sembolde tekrarlı bildirimler cooldown ile engellenir.

## Büyük yükseliş hedefi için kanıt durumu

Bu radarın ana hedefi, hareket başlamadan önce veya erken safhada %20–30 ve daha büyük yükseliş potansiyeli taşıyan spot coinleri bulmaktır. Mevcut aşama kuralları henüz geçmişte aynı canlı algoritmayla noktasal olarak yeniden oynatılıp doğrulanmadı. Bu nedenle sinyaller araştırma/izleme amaçlıdır; performans iddiası değildir.


## Missed-mover diagnosis

The scan exports `reports/early_radar_top10_potential.csv` each run, including a ranked top-ten list even when no candidate clears the stricter main gate. The `scripts/missed_mover_diagnostic.py` tool can replay historical closed candles for named coins or current top gainers and report when the scanner would first have alerted. Example: `python scripts/missed_mover_diagnostic.py --auto-top-gainers 15`. Historical spread is approximated and current quality ranks are not point-in-time ranks, so results are diagnostic rather than a complete unbiased backtest.


## Score transparency and evidence grouping

The scan report exposes score audits and grouped technical evidence for diagnosis only. These fields do not gate Telegram alerts. The live alert path is based on closed-candle structure, volume, relative strength, liquidity and invalidation checks; pattern outputs remain descriptive heuristics, not independent signal triggers.
