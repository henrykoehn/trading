# TDD evidence: Phase 2 backtester

**Source plan:** the inline `/ecc:plan` output (Phase 2), branch `phase-2-backtester`. Open questions use `docs/DEFAULTS.md`.

## User journeys
1. As the user, I want to replay past QQQ days through the Phase 1 rules, so that I can see how often the strategy traded, won, and which exits fired.
2. As the user, I want every simulated trade written to a CSV, so that I can check it by hand or in a spreadsheet.
3. As the user, I want one command that downloads QQQ minute data from Alpaca (cached), so that I don't have to handle data files myself.

## RED / GREEN evidence
| Stage | Commit | Command | Result |
|---|---|---|---|
| RED: feature tests | `ac154cf` | `uv run pytest` | 4 collection errors: `ModuleNotFoundError: No module named 'qqqbot.data'` |
| GREEN: feature | `d1a9772` | `uv run pytest` | `86 passed`, coverage 98.61% |
| RED: half-day bug | `8601440` | `uv run pytest --continue-on-collection-errors` | `3 failed, 78 passed, 1 error` (`fetch_calendar` missing) |
| GREEN: half-day fix | `8b5972c` | `uv run pytest --cov=qqqbot` | `90 passed`, coverage 98.64% |

**Bug found by the real-data run:** the first 2-year backtest reported `skipped_days: {}`. On early-close days (e.g. 2024-11-29, 2025-11-28) Alpaca returns after-hours bars from 13:00 to 16:00, so half days looked like full sessions. Fixed by cutting each session at the close time from Alpaca's market calendar.

## Test specification
| # | What is guaranteed | Test | Type | Result |
|---|---|---|---|---|
| 1 | Sessions are grouped by ET date, sorted, extended hours dropped | `test_data.py::test_group_sessions_*` | unit | PASS |
| 2 | Half days are cut at their real close; non-calendar dates dropped | `test_data.py::test_group_sessions_cuts_after_hours_on_half_days`, `::..._drops_dates_not_in_calendar` | unit (regression) | PASS |
| 3 | Daily bar is built from the session's minutes; the CSV cache round-trips exactly | `test_data.py::test_daily_*`, `::test_bars_csv_round_trip` | unit | PASS |
| 4 | Entry fills at the next bar's open; time exit at 15:45 | `test_backtest.py::test_call_entry_fills_at_next_bar_open_and_time_exit` | integration | PASS |
| 5 | Put entry, trailing exit, emergency stop end to end on synthetic days | `test_backtest.py::test_put_entry`, `::test_trailing_exit`, `::test_emergency_stop_exit` | integration | PASS |
| 6 | Max one trade per day, even after an early exit | `test_backtest.py::test_at_most_one_trade_per_day_even_after_early_exit` | integration | PASS |
| 7 | No signal after 14:00; no fill without a next bar; end-of-data close-out | `test_backtest.py::test_no_trade_*`, `::test_signal_without_next_bar_*`, `::test_open_position_closed_at_end_of_data` | unit | PASS |
| 8 | Warmup (20 days), start date, half-day and missing-open skips | `test_backtest.py::test_run_backtest_*` | integration | PASS |
| 9 | Summary stats and trade CSV columns | `test_backtest.py::test_summarize*`, `::test_write_trades_csv` | unit | PASS |
| 10 | Alpaca UTC → ET conversion in winter and summer; request shape; empty response; cache avoids refetching; calendar mapping | `test_alpaca_data.py::test_to_bars_*`, `::test_fetch_*`, `::test_cached_fetch_*` | unit (fake client) | PASS |
| 11 | Settings read from `.env`, secrets hidden from repr, missing keys error, **live mode refused** | `test_alpaca_data.py::test_load_settings_*`, `::test_settings_repr_hides_secrets` | unit | PASS |
| 12 | CLI prints the summary, writes the CSV, uses the calendar, rejects end < start | `test_cli.py::*` | integration | PASS |

## Real-data run (not a test, for the record)
`uv run python -m qqqbot backtest --start 2024-11-01 --end 2026-10-31` (Alpaca SIP feed, free paper account):
495 days evaluated, 167 trades (76 calls / 91 puts), 51.5% win rate, +$72.55/share total QQQ move, **all 167 exits were the 15:45 time exit**. The best move in any trade reached 2.25× ATR; the trailing exit needs 4× and the emergency stop needs −10× (worst was −1.14×). See DEFAULTS.md Q1.

## Coverage and known gaps
- Coverage 98.64%. Uncovered: the `bad_data` skip branch in `run_backtest` and `__main__.py`. Network code is marked `pragma: no cover` and was exercised by the real run above.
- Results are in **QQQ $/share**, not option P&L. Estimating option prices (spread, time decay) is the planned Phase 2b.
- Fills are idealized: no slippage, exit at the signal bar's close.
