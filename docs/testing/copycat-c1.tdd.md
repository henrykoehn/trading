# Copycat C1: 13F history, target weights, rebalance planner (TDD evidence)

**Source plan:** `docs/COPYCAT_PLAN.md`, phase C1. User decision (2026-11-25):
"Do option A and for now it can trade on its own especially for a paper account."

## User journeys
- As the bot owner, I want the bot to know every quarterly 13F Berkshire has
  filed, so that a backtest can replay them and the live bot can spot a new one.
- As the bot owner, I want a quarter turned into "what % of my money goes in
  each stock", so that my paper portfolio mirrors Berkshire's.
- As the bot owner, I want the exact buy/sell dollar amounts to get from my
  current holdings to those targets, without overspending my cash.
- As the bot owner, I want one small settings file I can edit safely.

## Checkpoints
| Stage | Commit | Evidence |
|---|---|---|
| RED | 11107a1 | `pytest tests/test_copycat.py` -> `ModuleNotFoundError: No module named 'qqqbot.copycat.config'` (vendored reader imported fine) |
| GREEN | 60b5919 | `pytest tests/test_copycat.py` -> 35 passed; `pytest --cov=qqqbot` -> 240 passed, 98.83% |

## Test specification
| # | What is guaranteed | Test |
|---|---|---|
| 1 | Only original 13F-HRs, oldest first; amendments and Form 4s ignored | `test_all_filings_are_originals_oldest_first` |
| 2 | Older SEC submission pages are read; duplicates dropped | `test_all_filings_reads_older_pages_and_drops_duplicates` |
| 3 | A filing is used only from the day after it was filed (no look-ahead) | `test_latest_filed_before` (4 cases) |
| 4 | Q2 2026 weights: 16 stocks, sum to 1, AAPL largest at 22.44%, share class LLYVK mapped, ALLY (<0.5%) skipped and reported | `test_snapshot_weights_follow_the_13f` |
| 5 | OpenFIGI tickers fill CUSIPs the name match missed (Chubb) | `test_snapshot_uses_figi_tickers_for_unmatched_cusips` |
| 6 | Fresh account: buys to 98% of equity | `test_fresh_account_buys_targets_keeping_a_cash_buffer` |
| 7 | Sells first; stocks that left the 13F are closed in full | `test_sells_come_first_and_dropped_symbols_close_fully` |
| 8 | Overweight positions trimmed | `test_overweight_is_trimmed` |
| 9 | Differences under min_trade are left alone | `test_small_differences_are_left_alone` |
| 10 | Buys never exceed cash after sells; sub-$1 orders dropped | `test_buys_are_scaled_to_the_cash_available`, `test_buys_under_one_dollar_after_scaling_are_dropped` |
| 11 | Amounts round down to cents; weights normalised | `test_amounts_round_down_to_cents`, `test_weights_are_normalised` |
| 12 | Bad inputs (no equity, bad fraction, empty/negative weights) raise | `test_rejects_bad_inputs` (5 cases) |
| 13 | copycat.toml defaults, values, repo file valid, typos/bad types rejected | `test_config_*` (14 cases) |

## Coverage and known gaps
- New modules 100% (config, holdings, rebalance). Total 98.83%.
- `edgar13f.py` is vendored unmodified from trader-skill (MIT, commit 5189e79)
  and omitted from coverage; its upstream suite (175 tests) passed on review.
- Not yet covered (later phases): real SEC/Alpaca calls (C2 backtest, C3 live),
  13F-HR/A amendments (ignored by design, default C6).
