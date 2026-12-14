# Rate tracker (with accounts)

    py -m pip install -r requirements.txt        # Windows (use python3 -m pip on Mac/Linux)
    py -m streamlit run rate_tracker.py

Open http://localhost:8501, choose **Create account**, then sign in. Every account has its own
watchlist, alert rules, display settings and alert history.

## Files
- `rate_core.py`    APIs, shared offline cache, per-user settings, alert logic
- `auth.py`         accounts (PBKDF2-SHA256 hashes with per-user salt, lockout after 5 bad tries)
- `rate_tracker.py` the Streamlit app
- `check_alerts.py` alert checker for all accounts (cron)
- `tests/`          `py -m pip install -r requirements-dev.txt` then `py -m pytest`

Data created next to the code: `users.json` (hashes, never passwords), `users/<name>/` (settings,
alert log), `.rate_cache.json` (public price data, shared by all users).

## Alerts while you are away (Telegram)
1. Create a bot with @BotFather. On the server set `TELEGRAM_BOT_TOKEN`.
2. Each user messages the bot once and pastes their chat id in **Account -> Telegram chat id**
   (get it from @userinfobot). "Send test message" checks it.
3. Schedule the checker on the machine that holds the data, for example every 15 minutes:

       */15 * * * * cd /path/to/rate-tracker && TELEGRAM_BOT_TOKEN=123:abc python3 check_alerts.py >> alerts.out 2>&1

   Windows: Task Scheduler running `py check_alerts.py`. Use `--no-send` for a dry run, `--user NAME` for one account.

## Good to know
- Streamlit keeps your sign-in in the browser session, so a browser refresh signs you out. The cron
  checker is what covers "page closed".
- Set `ALLOW_REGISTRATION=0` to stop new sign-ups once your users exist.
- Run behind HTTPS if you host it publicly (Streamlit Community Cloud does this for you, but its disk
  resets on restart, so accounts would be lost; use a VPS or add a real database for that).
- `COINGECKO_DEMO_KEY` (free) raises CoinGecko's limits. Cards fetch history for sparklines; turn that
  off in the sidebar if you track many coins on the keyless tier.
- Live prices are cached 5 minutes. After a failure or HTTP 429 the app waits 60 s, then serves the last
  cached data with a banner. Cache entries older than 14 days are dropped.
