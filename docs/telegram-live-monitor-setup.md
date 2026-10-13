# Telegram setup and live monitoring

The **Spot Early Radar Live Monitor** is a read-only research workflow. It scans public MEXC spot market data once per hour, shortly after the hour, using closed 1h candles. It does not place orders, use exchange trading credentials, or share secrets with the exchange.

## 1. Create a separate Telegram destination

Use a dedicated channel for this spot project, separate from any futures-bot channel. Create a Telegram bot with BotFather, add it as an administrator to your channel with permission to post messages, and identify the channel's chat ID. For a private channel, the chat ID is often a negative number beginning with `-100`. Do not post the bot token in chat, source files, screenshots, or commits.

## 2. Add GitHub repository secrets

Open the repository's **Settings → Secrets and variables → Actions → New repository secret** and add:

- `TELEGRAM_BOT_TOKEN`: token provided by BotFather.
- `TELEGRAM_CHAT_ID`: the target channel's chat ID.

GitHub will not show the secret value after saving; a blank display later is normal. Do not put these values in `config/settings.json` or any committed file.

## 3. Test the connection

Open **Actions → Spot Early Radar Live Monitor → Run workflow**, choose branch `main`, tick `test_telegram`, then run it. A successful run sends one sample image card marked as a design test, not a real market signal. Untick it for ordinary scans.

If the secrets are absent, ordinary scanning still runs but Telegram sends are skipped. A test run with missing secrets fails to send a test message and reports that secrets are missing.

## 4. Live behavior

- Scheduled scan: once an hour at minute 7 UTC, after the previous 1h candle should have closed.
- Telegram sends two distinct card types: confirmed entry candidates (closed-candle breakout, current entry range, +20% scenario, acceptable spread and structural stop) and early-watch research alerts (accumulation/compression or trigger-near, score at least 30/44, acceptable spread/stop and current price still in the reference range).
- Early-watch cards are not buy instructions and do not claim a breakout is confirmed. Already-moving/chase-risk setups are not sent as early-watch alerts.
- At most three new/meaningfully upgraded cards are sent per scan. Confirmed-entry cards have priority; early-watch cards follow by raw early-watch score. Unchanged observations are deduplicated.
- Alert state tracks the actual research-rank percentile for confirmed entries and the 0–44 early-watch score for early-watch cards; neither is a calibrated probability.
- Tokenized equity symbols are excluded from this crypto radar so they do not dominate the ranking.
- Alert scores are exploratory ranks, not calibrated probabilities or buy instructions. Early-watch clues can produce false positives; review liquidity, spread, chart structure and news manually.
- No orders, trading APIs, or automated buying/selling are present.

GitHub Actions schedules can start late during busy periods. If the workflow is disabled by repository inactivity, enable it again from the Actions page.


## Puanları ve hedefleri doğru okuma

Telegram kartındaki erken izleme puanı `0–44 ham puan` ölçeğindedir. Örneğin `36/44`, erken hareket ipuçlarının mevcut eşik seviyesini geçtiğini söyler; `%36` başarı olasılığı, `%36` yükseliş beklentisi veya `%30` hedef tahmini değildir. Ana tarayıcının `0–100` puanı farklı bir modeldir ve doğrudan bu ham puanla karşılaştırılamaz. İki puan ölçeği, tarihsel testlerle doğrulanana kadar olasılık olarak yorumlanmamalıdır.

Kartta hedef fiyatın yanında son kapanış fiyatına göre yüzde mesafesi gösterilir. TP1/TP2/TP3 referans seviyeleridir, garanti değildir. TP2/TP3 için yeterli alan veya üst zaman dilimi teyidi yoksa seviye zorla üretilmez; kart bunun nedenini yazar.

Tarama başına en fazla üç kart gönderilir. Teyitli giriş kartları önceliklidir; ayrıca eşik ve risk kontrollerini geçen erken birikim/sıkışma veya tetik-yakın adaylar açıkça “ERKEN İZLEME” olarak gönderilebilir. Erken izleme kartı alım talimatı değildir. Yalnızca yeni uygun adaylar ve anlamlı puan artışları bildirilir; aynı aday her taramada tekrar tekrar gönderilmez.

## Büyük yükseliş hedefi için kanıt durumu

Bu radarın ana hedefi, hareket başlamadan önce veya erken safhada %20–30 ve daha büyük yükseliş potansiyeli taşıyan spot coinleri bulmaktır. Mevcut puanlar bu sonucu henüz tahmin olasılığına dönüştürmez. Bunu iddia edebilmek için gerçek radar puanlamasını geçmiş mumlarda aynı kurallarla yeniden hesaplayan, geleceği görmeyen ve sonraki 14 gündeki +20%/+30% temasını, önceki olumsuz hareketi, karşılaştırma taban oranını ve örneklem büyüklüğünü raporlayan bir test gerekir. Mevcut basit momentum backtest'i gerçek radar puanının doğrulaması değildir.


## Missed-mover diagnosis

The scan exports `reports/early_radar_top10_potential.csv` each run, including a ranked top-ten list even when no candidate clears the stricter main gate. The `scripts/missed_mover_diagnostic.py` tool can replay historical closed candles for named coins or current top gainers and report when the scanner would first have alerted. Example: `python scripts/missed_mover_diagnostic.py --auto-top-gainers 15`. Historical spread is approximated and current quality ranks are not point-in-time ranks, so results are diagnostic rather than a complete unbiased backtest.


## Score transparency and evidence grouping

The scan report now exposes `score_model_audit` and `analysis_evidence_groups` per symbol. This is a reporting-only update: it does not change existing candidate gates, rank weights, Telegram filters, or the current score formula. The audit explicitly shows the four direct inputs to the main score (structure, volume/price, entry-room adjustment and BTC/ETH regime) and labels pattern outputs (Fibonacci, SAR, candles, head-and-shoulders and Libra) as reported evidence rather than direct score contributions. It also groups price/volume/early-flow evidence, benchmark context, and risk/data-quality information separately. This helps identify duplicated evidence before changing weights; it does not prove which indicator predicts better outcomes. That requires point-in-time replay and forward-outcome comparison.
