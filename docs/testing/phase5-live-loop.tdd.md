# TDD evidence: Phase 5 live paper-trading loop

**Source plan:** the inline `/ecc:plan` output (Phase 5: scheduler, half days, missing data, restart with an open position). Branch `phase-5-live-loop`. Q5 (entry price) and Q10 (edge cases) defaults are in `docs/DEFAULTS.md`.

## User journeys
1. As the user, I start `python -m qqqbot run` in the morning, and it trades the strategy on paper by itself.
2. As the user, if the bot crashes or I restart it mid-trade, it picks up the open position and still exits correctly.
3. As the user, I can flip `kill_switch = true` while it's running to stop new trades.
4. As the bot, I never take a second trade in a day, I never trade on half days, and I always exit by 15:45, even if data is missing.

## RED / GREEN evidence
| Stage | Commit | Command | Result |
|---|---|---|---|
| RED: live loop | `78dfd0c` | `uv run pytest --continue-on-collection-errors` | `4 failed, 165 passed, 2 errors` (`qqqbot.live` / `qqqbot.state` missing, `position_qty` missing, live fetch clipped) |
| GREEN: live loop | `e2cafc4` | `uv run pytest --cov=qqqbot` | `198 passed`, 98% |
| RED: bad config edit | `47ea5e6` | `uv run pytest tests/test_live.py` | `ImportError: reloading_config` |
| GREEN: bad config edit + `run` command | `0ad489d` | `uv run pytest --cov=qqqbot` | `201 passed`, 99% |

**Safety bug found while wiring `run`:** the loop re-reads `config.toml` every minute so the kill switch works live. A typo saved mid-trade would have raised every minute and stopped exit management. `reloading_config` now keeps the last good config and logs `config_error` once.

## Live smoke test (2026-11-25 14:35 ET, after the entry window, so no orders were possible)
`timeout 130 uv run python -m qqqbot run` loaded SIP history and today's live IEX bars, wrote `levels_ready: OR 617.68-608.58 ATR 29.60 open 617.09 prev close 638.12`, logged no errors, and saved `state.json`. The ATR looked high, so it was checked: daily ranges of $16–37 and big gaps that week are real, and the IEX opening range matched SIP to within $0.11.

## Test specification
| # | What is guaranteed | Test | Type | Result |
|---|---|---|---|---|
| 1 | State file round-trips; written atomically; a new day resets the trade flag but keeps an open position; a corrupt file is an error | `test_state.py::*` | unit | PASS |
| 2 | Levels are built once after 09:45 and wait for late opening-range bars; a day without a 09:30 bar is skipped | `test_live.py::test_levels_*`, `::test_opening_range_waits_*`, `::test_day_without_0930_*` | unit | PASS |
| 3 | Full day: signal at 10:00 → buy (contract qty from config) → QQQ entry price from the broker at the fill → time exit at 15:45 | `test_live.py::test_full_day_*`, `::test_put_entry` | integration | PASS |
| 4 | No orders before 10:00; one trade per day even after an early trailing exit; best_move persisted | `test_live.py::test_no_trading_before_1000`, `::test_trailing_exit_and_only_one_trade_per_day`, `::test_best_move_is_persisted` | integration | PASS |
| 5 | An unfilled entry doesn't count (retries at the next check); kill switch logs the signal but never orders; no-contract case logged | `test_live.py::test_unfilled_*`, `::test_kill_switch_*`, `::test_no_contract_found` | integration | PASS |
| 6 | Time exit fires even when bars stop arriving; an incomplete exit keeps the remaining qty and retries next minute | `test_live.py::test_time_exit_even_if_bars_stop_arriving`, `::test_incomplete_exit_*` | integration | PASS |
| 7 | Restart: recovers and exits the open position; clears a position the broker no longer has; adjusts qty to the broker; sells a previous-day leftover on the first minute | `test_live.py::test_restart_*`, `::test_leftover_position_*` | integration | PASS |
| 8 | Scheduler: every minute 09:30–15:59, waits for the open, an exception is logged and the loop continues, keeps trying to exit until 16:15 | `test_live.py::test_run_day_*` | unit | PASS |
| 9 | Pre-market and still-forming bars are dropped from live data | `test_live.py::test_todays_session_bars_*` | unit | PASS |
| 10 | A bad config edit keeps the last good config and logs once | `test_live.py::test_bad_config_edit_*` | unit (regression) | PASS |
| 11 | History = 20 sessions + 6 daily bars; too little history errors; holidays and half days are skipped; **end-to-end simulated session** opens and closes a position | `test_live.py::test_load_history*`, `::test_run_session_*` | integration | PASS |
| 12 | Broker `position_qty` (404 → 0, other errors raise); live IEX fetch not clipped | `test_broker.py::test_position_qty*`, `test_alpaca_data.py::test_fetch_minute_bars_live_*` | unit | PASS |

## Coverage and known gaps
- 99% (201 tests). Uncovered: CLI network wiring (`pragma: no cover`, exercised by the smoke test) and one defensive line.
- **Not yet exercised live:** a real entry and exit. The first `run` started before 14:00 ET will be the first real paper trade; check `logs/events.csv` and the Alpaca dashboard afterwards.
- Live bars use the free IEX feed (a few percent of volume), so VWAP can differ slightly from the full-market VWAP.
- On a half day the bot exits without trading, which also means it would not manage a leftover position on that day. Very unlikely, since it never holds overnight.
- If the process dies while an entry order is being worked, that order is not in `state.json`; restart reconciliation only knows about filled positions it recorded.
