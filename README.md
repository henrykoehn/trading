# qqqbot: QQQ opening range + noise band options bot (paper trading)

A hobby bot that trades QQQ call/put options on an **Alpaca paper account** using
an opening-range breakout + noise-band strategy. Live trading is deliberately
disabled in the code.

> ⚠️ Backtest summary (Nov 2024 – Oct 2026, 1 contract): +$2,673, but the median
> trade lost $41, the max drawdown was $2,423, and **without the 3 best days the
> result was −$1,562**. See `docs/DEFAULTS.md`.

## How this was built

About half of the code is mine and half was written with [Claude Code](https://claude.com/claude-code). It was built phase by phase, with the tests for each phase written before the code (see `docs/testing/`).

## Setup (once)
```bash
uv sync
cp .env.example .env    # paste your Alpaca PAPER key + secret, keep ALPACA_PAPER=true
chmod 600 .env
uv run pytest           # everything should pass
```

## Daily use
```bash
uv run python -m qqqbot paper-check               # account, market, contract lookup (no orders)
uv run python -m qqqbot paper-check --test-order  # also place + cancel a $0.01 order
uv run python -m qqqbot run                       # trade today on paper; start any time before 14:00 ET
```
`run` waits for 09:30 ET, builds the opening range at 09:45, checks for a signal
every 10 minutes from 10:00 to 14:00, takes at most one trade, and sells by
15:45. It exits by itself after the close. It skips holidays and half days.

Leave the terminal open (or use `tmux` / `screen`). If it crashes or you restart
it, run it again: it reloads `logs/state.json`, checks the position with Alpaca,
and keeps managing it.

## Always-on (Docker, e.g. a home server)
`python -m qqqbot daemon` runs every trading day forever. The Docker image is
built by GitHub Actions for arm64 + amd64 and published to
`ghcr.io/henrykoehn/trading`. Setup on the Mac mini: **[docs/DEPLOY.md](docs/DEPLOY.md)**.

## Settings: `config.toml`
| Key | Meaning |
|---|---|
| `contracts` | Contracts per trade (1–10). |
| `kill_switch` | `true` = no new trades. Open positions still get closed. Takes effect within a minute while `run` is going. |
| `log_dir` | Where `events.csv` and `state.json` go. |

A typo in `config.toml` while the bot runs is logged as `config_error`, and the bot keeps the last good settings.

## What to look at
- `logs/events.csv`: every signal, order, fill, cancel and error, with timestamps.
- Your Alpaca paper dashboard: positions and order history.

## Backtesting
```bash
uv run python -m qqqbot backtest --start 2024-11-01 --end 2026-10-31 --options
```
Writes `logs/backtest_trades.csv` (QQQ moves) and `logs/backtest_option_trades.csv` (real option prices).

## Second bot: copycat (Berkshire Hathaway's 13F)
A slow bot that copies Berkshire Hathaway's quarterly holdings on its own paper
account, with a daily news digest. Same image, separate folder and keys:
see [docs/COPYCAT.md](docs/COPYCAT.md).

## Docs
- `docs/DEFAULTS.md`: how the spec's 10 open questions were answered, plus backtest findings
- `docs/testing/*.tdd.md`: test evidence per phase
