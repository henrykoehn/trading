# Copycat bot plan: copy Berkshire Hathaway's 13F on a paper account

Second bot, same repo and Docker image as the QQQ bot, separate Alpaca
**paper** account. Fully automatic (user decision, 2026-11-25), paper only.

## Strategy
- Every quarter Berkshire files a 13F-HR with the SEC (up to 45 days after the
  quarter ends) listing its US stock holdings and their dollar value.
- Target portfolio = those stock holdings weighted by reported value
  (share classes combined; options/bonds ignored; stocks with no ticker skipped).
- On the first trading day the bot sees a *new* filing, it rebalances the
  paper account to the targets: sell what was dropped or is overweight first,
  then buy, using fractional "dollar amount" market orders.
- Between filings it does nothing (buy and hold for the quarter).

## Defaults (revisit later, like the QQQ bot's Q1-Q10)
| # | Question | Default |
|---|---|---|
| C1 | Whose 13F? | Berkshire Hathaway, CIK 0001067983 |
| C2 | How much to invest? | 98% of the paper account's equity (2% cash buffer) |
| C3 | Skip tiny holdings? | Skip positions under 0.5% of the 13F (dust) |
| C4 | Smallest trade | $10; smaller differences are left alone |
| C5 | When to check | Each trading day at 10:00 ET (after the opening rush) |
| C6 | Amendments (13F-HR/A) | Ignored; use the original filing for each quarter |
| C7 | Shared account guard | Refuse to trade if the account holds options (the QQQ bot's account) |

## Phases (TDD, like the QQQ bot)
| Phase | What | Needs |
|---|---|---|
| **C1** | 13F reader (vendored from trader-skill, MIT), full filing history, quarter -> target weights, rebalance planner, `copycat.toml` | nothing (offline fixtures) |
| **C2** | Backtest: replay every 13F since 2014 with Alpaca daily prices, vs SPY; CAGR, max drawdown, data coverage | `SEC_USER_AGENT` in `.env` |
| **C3** | Live: stock orders + positions in AlpacaBroker, daily runner, state, events.csv, `copycat-daemon`, second compose service | second paper account keys |
| **C4** | Daily news digest on held stocks (Yahoo headlines + SEC 8-Ks, vendored trader-news) to `news.csv`; serious 8-Ks flagged in events.csv; **safety filter:** no buys of a stock with a bankruptcy (8-K item 1.03) or delisting notice (3.01) in the last 30 days. Information only otherwise: never trades on headlines | `SEC_USER_AGENT` for the 8-K part |

## Known limits
- The 13F is old news: a snapshot of the quarter's last day, up to ~4.5 months
  stale when acted on. Berkshire may have sold since.
- Backtest tickers come from today's CUSIP -> ticker mapping; renamed or
  delisted companies may have no price history and are dropped (reported as
  coverage).
- Alpaca paper fills are simulated; real fills would differ slightly.
