# Copycat C2-C4: backtest, live paper trading, news (TDD evidence)

**Source plan:** `docs/COPYCAT_PLAN.md`. User decisions (2026-11-25): "Do option A
and for now it can trade on its own especially for a paper account"; "Do option
2. Continue with development" (news digest + buy filter, never trading on headlines).

## User journeys
- As the owner, I want to see how copying Berkshire would have done vs SPY, so I
  know what to expect before paper trading it.
- As the owner, I want the bot to apply each new 13F once on its own paper
  account, safely (no margin, never on the QQQ bot's account), and finish by
  itself if something fails halfway.
- As the owner, I want a daily list of news on what it holds, and no buys of a
  company that just reported a bankruptcy or delisting notice.

## Checkpoints
| Phase | RED | GREEN | Evidence |
|---|---|---|---|
| C2 engine, SEC cache, OpenFIGI | 3c8a63f | 6c3a789 | RED: `ModuleNotFoundError: qqqbot.copycat.backtest`; GREEN: 14 passed, suite 254, 99% |
| C2b daily closes, SEC contact | b0dc12e | 20ef592 | RED: `ImportError: fetch_daily_closes`; GREEN: 21 passed, suite 261, 99% |
| C3 live rebalancing | e356887 | 18fa9a9 | RED: `ModuleNotFoundError: qqqbot.copycat.broker`; GREEN: 23 passed, suite 284, 98% |
| C4 news + buy filter | c3b8982 | 8d5502c | RED: `ModuleNotFoundError: qqqbot.copycat.news`; GREEN: 15 passed, suite 297, 98% |

Wiring (network, `# pragma: no cover`): adf07de `copycat-backtest`, b0a3cfd
`copycat-check/run/daemon` + `deploy/copycat/compose.yaml` (smoke-tested in a
locally built image), fe69b14 news in the daily check.

## Test specification (highlights)
| # | Guarantee | Test |
|---|---|---|
| 1 | A filing is used from the first trading day after it was filed | `test_cash_until_the_first_filing_is_public` |
| 2 | Holdings track prices; dropped stocks sold, new ones bought at the close | `test_holdings_track_prices_*`, `test_new_filing_sells_*` |
| 3 | Unpriced stocks are skipped and reported as coverage; delisted holdings keep their last price | `test_stock_without_a_price_*`, `test_held_stock_that_stops_trading_*` |
| 4 | CAGR / max drawdown computed correctly | `test_summarize_curve` |
| 5 | SEC archive files cached once; filing lists always fresh; OpenFIGI answers and misses cached | `test_archive_files_*`, `test_filing_lists_are_always_fresh`, `test_cached_figi_*` |
| 6 | Adjusted SIP daily bars in chunks; rejected tickers skipped | `test_fetch_daily_closes_*`, `test_daily_request_*` |
| 7 | SEC contact required, placeholder refused | `test_sec_user_agent_*` |
| 8 | A new 13F applied once; same filing again does nothing | `test_first_run_*`, `test_same_filing_again_does_nothing` |
| 9 | Sells first, buys re-planned from real cash (never negative cash) | `test_new_filing_sells_first_then_buys_with_the_real_cash` |
| 10 | Refuses an account holding options | `test_refuses_an_account_that_holds_options` |
| 11 | Kill switch; whole shares for non-fractionable; untradable/unknown tickers dropped | `test_kill_switch_*`, `test_whole_shares_*`, `test_untradable_*`, `test_ticker_alpaca_does_not_know_*` |
| 12 | Unfilled orders canceled, errors logged; finished on the next day | `test_unfilled_order_*`, `test_order_error_*` |
| 13 | Blocked stocks not bought; held blocked stocks left alone | `test_blocked_stocks_*` |
| 14 | Checks only on trading days, from 10:00 ET, not after 15:30 | `test_waits_until_ten_then_checks`, `test_skips_days_*`, `test_too_late_in_the_day` |
| 15 | News written once, serious 8-Ks flagged, errors logged not raised | `test_digest_writes_new_items_once`, `test_serious_filings_*`, `test_feed_errors_*` |
| 16 | 8-K 1.03 / 3.01 in 30 days blocks; older or other items don't; fails open | `test_recent_bankruptcy_or_delisting_blocks_buys`, `test_old_filings_*`, `test_earnings_8k_*`, `test_*_fails_open*` |

## Coverage and known gaps
- Suite: 297 passed, 98% total; copycat modules 99-100% except `commands.py`
  (network wiring, excluded like the QQQ bot's `_run`/`_daemon`).
- Vendored `edgar13f.py` and `trader_news.py` (trader-skill, MIT, unmodified)
  are omitted from coverage; upstream suite passed on review.
- Tests added after GREEN (coverage hardening, passed at once): 3 in C3, 3 in C4.
- **Not yet run for real:** `copycat-backtest` (needs `SEC_USER_AGENT`),
  `copycat-check`/daemon on the second paper account (needs its keys).
