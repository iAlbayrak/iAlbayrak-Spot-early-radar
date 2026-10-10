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
- A symbol must reach at least 36 raw early-watch points (maximum 44 in the current heuristic) to qualify for Telegram. This is a selective initial threshold, not a calibrated probability or return forecast.
- At most two new/meaningfully upgraded cards are sent per hourly scan, highest score first; unchanged observations do not send the same alert every hour.
- Alerts are sent for a symbol entering the qualified early-watch list or its score rising by at least 5 points since the last active observation.
- Repeated unchanged observations do not send the same alert every hour.
- Alert scores are exploratory ranks, not calibrated probabilities or buy instructions. Early-watch clues can produce false positives; review liquidity, spread, chart structure and news manually.
- No orders, trading APIs, or automated buying/selling are present.

GitHub Actions schedules can start late during busy periods. If the workflow is disabled by repository inactivity, enable it again from the Actions page.
