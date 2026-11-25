# TDD evidence: Phases 3–4 config, event log, paper orders

**Source plan:** the inline `/ecc:plan` output (Phase 3: config + CSV logging; Phase 4: broker adapter, paper only). Branch `phase-3-4-paper-orders`. Defaults for Q6–Q8 are in `docs/DEFAULTS.md`.

## User journeys
1. As the user, I set my contract count in one config file and can stop new trades with a kill switch.
2. As the user, I get a CSV of every signal, order, fill and cancel, so I can audit what the bot did.
3. As the bot, I buy the right contract with patient limit orders and give up cleanly if they don't fill.
4. As the bot, I always get out of a position, escalating up to a market order.

## RED / GREEN evidence
| Stage | Commit | Command | Result |
|---|---|---|---|
| RED | `51701c3` | `uv run pytest --continue-on-collection-errors` | `3 failed, 113 passed, 4 errors` (`qqqbot.broker` / `eventlog` / `execution` and `MAX_CONTRACTS` missing; `main()` lacks `broker`) |
| GREEN | `17f25e8` | `uv run pytest --cov=qqqbot` | `165 passed`, coverage 98% |

## Live paper verification (2026-11-25 14:24 ET, market open)
`uv run python -m qqqbot paper-check` then `... paper-check --test-order`:
```
account: PA30TQ76V  status=ACTIVE  buying_power=$200,000.00  (PAPER)
market: open
QQQ last trade: 633.725
contract: QQQ261127C00634000  bid=7.02  ask=7.03  mid=7.03
test order 10cec254-…: submitted at $0.01 and canceled (status: canceled)
```
The expiry skipped Thanksgiving (2026-11-26) correctly. Both test-order events were written to `logs/events.csv`.

## Test specification
| # | What is guaranteed | Test | Type | Result |
|---|---|---|---|---|
| 1 | `config.toml` loads; contracts must be an int from 1 to 10; kill_switch must be a bool; unknown keys (typos) and bad TOML are errors; the repo's config file is valid | `test_botconfig.py::*` | unit | PASS |
| 2 | Event CSV: header written once, appends, fixed columns, ET timestamps, unknown fields rejected | `test_eventlog.py::*` | unit | PASS |
| 3 | AlpacaBroker builds correct contract / quote / limit / market / calendar requests and converts orders, account and prices; untradable contracts are dropped | `test_broker.py::*` | unit (fake clients) | PASS |
| 4 | Mid price rounds to the cent; bad quotes (zero, crossed) are rejected | `test_execution.py::test_mid_price_*` | unit | PASS |
| 5 | Contract = nearest strike on the nearest 1–3 day expiry that lists one; None if none | `test_execution.py::test_choose_contract_*` | unit | PASS |
| 6 | Entry: mid → halfway to ask → ask, 60 s each, then cancel; partial fills kept; unfilled = None (does not count as the day's trade); a bad quote places no order | `test_execution.py::test_entry_*` | unit | PASS |
| 7 | Exit: mid → bid → market; reports `exit_unfilled`; a bad quote goes straight to market; the reason is logged | `test_execution.py::test_exit_*` | unit | PASS |
| 8 | `paper-check` is read-only by default; `--test-order` places and cancels a $0.01 bid; skipped when the market is closed | `test_cli.py::test_paper_check_*` | integration | PASS |

## Coverage and known gaps
- 98%. Uncovered: real-network constructors (`AlpacaBroker.from_settings`, CLI wiring) are `pragma: no cover` and were exercised by the live check above; one defensive line in `execution.py`.
- Quotes come from Alpaca's free **indicative** options feed, which can look tighter than the real market.
- Not yet wired together: the all-day loop (bars → signals → `enter_position` / `exit_position`, kill switch, restart recovery, 15:50 last-resort exit) is **Phase 5**.
