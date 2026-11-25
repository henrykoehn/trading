# TDD evidence: Phase 1 indicator and signal engine

**Source plan:** the inline `/ecc:plan` output in the 2026-11-25 session (Phase 1). Open questions use the defaults in `docs/DEFAULTS.md`.

## User journeys
1. As the bot, I want the opening range, ATR, VWAP and noise band computed correctly from minute bars, so that entries match the spec.
2. As the bot, I want a clear CALL/PUT/none decision at each 10-minute check, so that I only trade valid breakouts.
3. As the bot, I want an exit decision every minute while in a trade, so that trailing, emergency and time exits fire as defined.

## RED / GREEN evidence
| Stage | Command | Result |
|---|---|---|
| RED (compile) | `uv run pytest` | 2 collection errors: `ModuleNotFoundError: No module named 'qqqbot'` |
| RED (runtime, stubs raise `NotImplementedError`) | `uv run pytest` | `51 failed, 3 passed`. The 3 passing tests check data definitions only (Bar.end, the parameter values, immutability). |
| GREEN | `uv run pytest` | `54 passed in 0.06s` |
| Coverage | `uv run pytest --cov=qqqbot --cov-report=term-missing` | `TOTAL 150 stmts, 0 miss, 100%` (threshold 80%) |

Not a git repository, so there are no checkpoint commits.

## Test specification
| # | What is guaranteed | Test | Type | Result |
|---|---|---|---|---|
| 1 | Parameters equal the spec and cannot be changed at runtime | `test_signals.py::test_default_params_match_spec`, `::test_params_are_immutable` | unit | PASS |
| 2 | Opening range uses only 09:30–09:45 bars, using bar highs/lows, and ignores premarket | `test_indicators.py::test_opening_range_*` | unit | PASS |
| 3 | True range handles gaps; ATR = simple mean of the last 5 TRs and needs 6 days | `test_indicators.py::test_true_range_*`, `::test_atr_*` | unit | PASS |
| 4 | VWAP is cumulative volume-weighted typical price, with zero volume and empty input handled | `test_indicators.py::test_vwap_*` | unit | PASS |
| 5 | Noise sigma = 1.25 × average absolute % move from each day's own open, per minute, with missing minutes handled | `test_indicators.py::test_noise_sigma_*` | unit | PASS |
| 6 | Noise band uses max/min of today's open and yesterday's close | `test_indicators.py::test_noise_band_*` | unit | PASS |
| 7 | Checks happen at 10:00–14:00 every 10 minutes, inclusive (25) | `test_signals.py::test_check_times_*`, `::test_is_check_time` | unit | PASS |
| 8 | CALL/PUT only when all 3 conditions hold, with strict thresholds | `test_signals.py::test_call_*`, `::test_put_*`, `::test_no_*` | unit | PASS |
| 9 | A check uses only the bar closing at that time (no look-ahead) and skips on missing data | `test_signals.py::test_entry_signal_at_*` | integration | PASS |
| 10 | Trailing exit (4× ATR activation, 50% giveback) for calls and puts | `test_signals.py::test_*trailing*` | unit | PASS |
| 11 | Emergency stop at −10× ATR; time exit at or after 15:45; priority order | `test_signals.py::test_emergency_*`, `::test_time_exit_*` | unit | PASS |

## Known gaps / follow-ups
- Max-one-trade-per-day is **not** enforced here. The Phase 2 day simulator or the Phase 5 live loop owns that state.
- Real-data checks (e.g. our VWAP vs TradingView's) are planned for Phase 2.
