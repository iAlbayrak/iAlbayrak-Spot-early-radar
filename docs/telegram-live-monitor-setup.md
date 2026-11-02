# Telegram setup and live monitoring

The **Spot Early Radar Live Monitor** is a read-only research workflow. It scans public MEXC spot market data every three hours using closed candles. The 150 highest-liquidity crypto pairs are checked each run; a rotating slice of another 100 pairs broadens discovery without increasing per-run scan size. It does not place orders, use exchange trading credentials, or share secrets with the exchange.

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

- Scheduled scan: every three hours at minute 7 UTC (00:07, 03:07, 06:07 UTC, etc.). This is seven minutes after each matching 1h candle close. In Türkiye time the schedule is 03:07, 06:07, 09:07, etc.
- The live scanner fetches only closed 1h, 4h and daily candles. It does not fetch a separate 15m timeframe because a 3-hour schedule cannot reliably monitor transient 15m events.
- The live workflow refreshes the crypto-only ticker universe but skips the optional 60-symbol multi-timeframe history sample; that deeper quality sample remains available in the manual quality-screen workflow.
- Confirmed-breakout cards require a closed 1h resistance break, at least 1.5x relative volume, positive 1h return, positive 4h relative strength versus BTC, acceptable spread and a valid structural invalidation. TP1 is the nearest supported overhead resistance (even if below +20%); TP2/TP3 are later structural levels. No percentage target is fabricated when no valid resistance exists.
- Early-watch cards require a valid 1h structural setup, at least two independent preparation clues or a nearby trigger/retest, plus spread, liquidity and stop-risk checks. Accumulation-only cards must also be inside their reference zone.
- Early-watch cards are not buy instructions and do not claim a breakout is confirmed. Already-moving/chase-risk setups are not sent as early-watch alerts.
- At most three new cards are sent per scan. Confirmed-breakout cards have priority; early-watch cards are ordered by independent evidence count and relative volume. Unchanged observations are deduplicated, and a transition from early watch to confirmed breakout can bypass the cooldown so the confirmation is not suppressed; same/lower stages remain subject to the 24-hour cooldown.
- Scores remain in research reports for diagnostics only. No score threshold or score-based upgrade is used to send Telegram alerts.
- Tokenized equities, ETFs and commodity wrappers are excluded before liquidity ranking. MEXC's `ON` wrapper suffix is blocked by default, with a small explicit allowlist for genuine crypto tickers such as NEON, ELON, SOON and AUCTION.
- The 250-symbol scan budget is split into a 100-symbol high-liquidity core plus 150 rotating symbols from the rest of the crypto universe. With roughly 1,200 eligible pairs, the rotating section cycles in about 24 hours without increasing API calls per run.
- Early accumulation requires at least two independent clues among compression, rising 1h lows, rising 1h highs and OBV-style accumulation, plus nearby resistance and risk checks. Confirmed breakout requires a closed 1h resistance break, >=1.5x volume, positive 1h return and positive 4h relative strength versus BTC.
- No orders, trading APIs, or automated buying/selling are present.

GitHub Actions schedules can start late during busy periods. If the workflow is disabled by repository inactivity, enable it again from the Actions page.


## Puanları ve hedefleri doğru okuma

Telegram kartlarında puan gösterilmez ve puan eşiği kullanılmaz. Araştırma raporlarında kalan skorlar yalnızca sıralama/teşhis amaçlıdır; başarı olasılığı veya beklenen getiri değildir.

Kartta hedef fiyatın yanında son kapanış fiyatına göre yüzde mesafesi gösterilir. TP1/TP2/TP3 referans seviyeleridir, garanti değildir. TP2/TP3 için yeterli alan veya üst zaman dilimi teyidi yoksa seviye zorla üretilmez; kart bunun nedenini yazar.

Tarama başına en fazla üç kart gönderilir. Teyitli kırılım kartları önceliklidir; ayrıca sıkışma + yükselen dipler/tepeler + OBV benzeri akış işaretlerinden en az ikisini taşıyan erken hazırlık veya tetik-yakın adaylar “ERKEN İZLEME” olarak gönderilebilir. Puan eşiği kullanılmaz; yapı, hacim, direnç, likidite ve stop riski kontrolleri kullanılır. Erken izleme kartı alım talimatı değildir. Aynı aşamadaki adaylar tekrar tekrar gönderilmez; yeni aşamaya geçiş yeni bildirim üretebilir.

## Büyük yükseliş hedefi için kanıt durumu

Bu radarın ana hedefi, hareket başlamadan önce veya erken safhada %20–30 ve daha büyük yükseliş potansiyeli taşıyan spot coinleri bulmaktır. Mevcut aşama kuralları henüz geçmişte aynı canlı algoritmayla noktasal olarak yeniden oynatılıp doğrulanmadı. Bu nedenle sinyaller araştırma/izleme amaçlıdır; performans iddiası değildir.


## Missed-mover diagnosis

The scan exports `reports/early_radar_top10_potential.csv` each run, including a ranked top-ten list even when no candidate clears the stricter main gate. The `scripts/missed_mover_diagnostic.py` tool can replay historical closed candles for named coins or current top gainers and report when the scanner would first have alerted. Example: `python scripts/missed_mover_diagnostic.py --auto-top-gainers 15`. Historical spread is approximated and current quality ranks are not point-in-time ranks, so results are diagnostic rather than a complete unbiased backtest.


## Score transparency and evidence grouping

The scan report exposes score audits and grouped technical evidence for diagnosis only. These fields do not gate Telegram alerts. The live alert path is based on closed-candle structure, volume, relative strength, liquidity and invalidation checks; pattern outputs remain descriptive heuristics, not independent signal triggers.
