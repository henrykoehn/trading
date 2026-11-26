# Copycat bot: copy Berkshire Hathaway on a paper account

A second, much slower bot. Every quarter Berkshire Hathaway tells the SEC
which US stocks it owns (a "13F" filing). The bot copies those holdings,
weighted by dollar value, on its **own Alpaca paper account**, and holds them
until the next filing. It also keeps a daily news digest on what it holds.
Plan and defaults: `COPYCAT_PLAN.md`.

**What it does each trading day (10:00 ET):**
1. Looks for a new 13F. Usually there is none: it does nothing.
2. When there is one: sells what Berkshire dropped or trimmed, then buys up to
   the new weights with fractional "dollar amount" orders (98% invested).
   Stocks with a recent bankruptcy or delisting notice (8-K) are not bought.
3. Writes new headlines and SEC 8-K filings for its stocks to `news.csv`.

**What it never does:** trade on headlines, use margin, trade options, or run
on an account that holds options (that would be the QQQ bot's account; it
stops with `wrong_account`).

## 1. Things you set up once
1. **A second Alpaca paper account.** In the paper dashboard, open the account
   menu (top left) and create a new paper account. Switch to it and generate
   its API keys. Never use the QQQ bot's keys here.
2. **Your SEC contact line.** SEC requires a name and email on every request
   for its data: `SEC_USER_AGENT="Your Name your@email.com"`.

## 2. Try it on the laptop (optional)
```bash
nano .env.copycat     # ALPACA_API_KEY=... ALPACA_SECRET_KEY=... (SECOND paper account)
                      # SEC_USER_AGENT="Your Name your@email.com"
uv run python -m qqqbot copycat-backtest --start 2016-01-04   # how copying would have done vs SPY
uv run python -m qqqbot copycat-check                         # account + targets, no orders
```
(`copycat-backtest` uses the QQQ bot's `.env` for Alpaca price data plus
`SEC_USER_AGENT` from `.env`; it places no orders.)

## 3. Run it on the Mac mini
Its own folder, next to `~/qqqbot`, so the bots never share keys or data:
```bash
mkdir -p ~/copycat/data && cd ~/copycat
# copy from the repo:
#   deploy/copycat/compose.yaml -> ~/copycat/compose.yaml
#   copycat.toml                -> ~/copycat/data/copycat.toml
nano .env          # ALPACA_API_KEY=...  ALPACA_SECRET_KEY=...  (SECOND paper account)
                   # SEC_USER_AGENT="Your Name your@email.com"
chmod 600 .env
chmod 777 data     # the container runs as a non-root user
docker compose pull
docker compose run --rm copycat copycat-check --config /data/copycat.toml
docker compose up -d
docker compose logs -f     # "copycat daemon started (paper)"; Ctrl+C stops watching only
```
If `copycat-check` says **STOP: this account holds us_option**, the keys are the
QQQ bot's. Fix `.env` before `up -d`.

The first `up -d` buys the current portfolio at the next 10:00 ET check (it
starts from cash, so day one is the biggest day). After that, expect activity
only a few days a year: mid-February, mid-May, mid-August and mid-November,
when Berkshire files.

## Everyday
| Want to... | Do this |
|---|---|
| See what it did | `cat ~/copycat/data/logs/events.csv` and the Alpaca paper dashboard (second account) |
| Read the news on its stocks | `~/copycat/data/logs/news.csv` (open in Numbers/Excel); `news_alert` rows in events.csv mark serious 8-Ks |
| Stop new orders | `kill_switch = true` in `data/copycat.toml` (applies at the next daily check) |
| Update | `docker compose pull && docker compose up -d` (same image as the QQQ bot) |
| Stop it | `docker compose down` (positions stay in the paper account) |

## events.csv, in plain words
| event | meaning |
|---|---|
| `new_filing` | a 13F the bot hasn't applied yet |
| `order_filled` | a buy or sell went through (`notional` dollars, `qty` shares, `price`) |
| `rebalance_done` | the paper portfolio now matches the filing |
| `rebalance_incomplete` | something didn't fill; it finishes on the next trading day |
| `not_tradable` / `buy_blocked` | a stock skipped (Alpaca can't trade it / recent bankruptcy or delisting 8-K) |
| `news_alert` | a serious 8-K for a held stock (earnings, CEO change, bankruptcy, ...); information only |
| `wrong_account` | the account holds options: wrong keys, nothing was traded |
| `news_error`, `daemon_error` | a feed or network problem; it retries on its own |
