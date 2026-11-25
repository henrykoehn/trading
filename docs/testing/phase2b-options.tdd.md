# TDD evidence: Phase 2b real option pricing

**Source plan:** the inline `/ecc:plan` Phase 2 ("then with estimated option prices"), branch `phase-2b-options`. Instead of a model estimate it uses **real historical option trade prices** from Alpaca (available since Feb 2024 on the free plan).

## User journey
As the user, I want each backtest trade priced with the option contract the spec would actually buy, so that I can see whether the QQQ edge survives option costs.

## RED / GREEN evidence
| Stage | Commit | Command | Result |
|---|---|---|---|
| RED | `2f8ef3d` | `uv run pytest --continue-on-collection-errors` | `1 failed, 81 passed, 2 errors` (`qqqbot.options` and `fetch_option_minute_bars` missing; `main()` lacks `option_bars`) |
| GREEN | `fc22d4a` | `uv run pytest --cov=qqqbot` | `113 passed`, coverage 98.53% |

The first GREEN run had 1 failure caused by a **test** mistake: the fixture assumed EST on 2024-11-01, but DST ran until Nov 3, so 14:30Z is 10:30 EDT. The code was right; the fixture was corrected to 13:30Z.

## Test specification
| # | What is guaranteed | Test | Type | Result |
|---|---|---|---|---|
| 1 | OCC symbols are correct for calls, puts and half-dollar strikes | `test_options.py::test_occ_symbol` | unit | PASS |
| 2 | Strike = nearest dollar, halves round up | `test_options.py::test_pick_strike_nearest_dollar` | unit | PASS |
| 3 | Expiry = next 1–3 trading days, skips holidays, never same-day (no 0DTE) | `test_options.py::test_expiry_candidates_*` | unit | PASS |
| 4 | Entry = option open in the entry minute; exit = close of the bar ending at exit time; ≤5-minute stale fallback, else None | `test_options.py::test_entry_*`, `::test_exit_*` | unit | PASS |
| 5 | Falls back to the next expiry when a contract has no data; P&L = (exit − entry − 2×slippage) × 100 × contracts | `test_options.py::test_price_trades_*` | unit | PASS |
| 6 | Summary (win rate, total/avg, best/worst, max drawdown) and CSV columns | `test_options.py::test_summarize_options*`, `::test_write_option_trades_csv` | unit | PASS |
| 7 | Alpaca option bar request covers one ET day; missing contract → [] | `test_alpaca_data.py::test_fetch_option_minute_bars_*` | unit (fake client) | PASS |
| 8 | CLI `--options --contracts N` prices trades and writes the option CSV | `test_cli.py::test_backtest_with_options_prices_trades` | integration | PASS |

## Real-data run (for the record)
`uv run python -m qqqbot backtest --start 2024-11-01 --end 2026-10-31 --options` (1 contract):

| Slippage / share / side | Total P&L | Avg / trade | Win rate |
|---|---|---|---|
| $0.01 (default) | **+$2,673** | +$16.01 | 40% |
| $0.03 | +$2,005 | +$12.01 | 40% |
| $0.05 | +$1,337 | +$8.01 | 38% |

- All 167 trades were priced (123 used next-day expiry). Average premium paid: **$360** per contract. Max drawdown: **$2,423**.
- **Concentration:** median trade **−$41**. The best trade (2025-04-09 tariff-pause rally, +$2,207) is 83% of the total. **Without the top 3 trades the result is −$1,562.**
- Calls +$1,832 (46% win), puts +$841 (35% win).

## Coverage and known gaps
- 98.53%. Uncovered: the defensive `--options` without calendar branch and `__main__.py`.
- Prices are **trades**, not bid/ask quotes, so the limit-at-mid fill is approximated. Fills are assumed instant at that minute's price.
- Fees (regulatory, ~$0.02–0.03/contract) are not modelled separately; they're small next to the slippage values tested.
