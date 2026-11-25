"""Command line: `uv run python -m qqqbot backtest --start 2025-01-01 --end 2025-12-31`."""

import argparse
import sys
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from qqqbot.backtest import run_backtest, summarize, write_trades_csv
from qqqbot.bars import Bar
from qqqbot.config import ConfigError, load_settings
from qqqbot.data import group_sessions

Fetch = Callable[[date, date], list[Bar]]
WARMUP_CALENDAR_DAYS = 45  # enough to cover 20 trading days of history


def _alpaca_fetcher(feed: str, cache_dir: Path) -> Fetch:  # pragma: no cover - network
    from alpaca.data.historical import StockHistoricalDataClient

    from qqqbot.alpaca_data import cached_fetch, fetch_minute_bars

    s = load_settings()
    client = StockHistoricalDataClient(s.api_key, s.secret_key)

    def fetch(start: date, end: date) -> list[Bar]:
        path = cache_dir / f"QQQ_1min_{feed}_{start}_{end}.csv"
        return cached_fetch(lambda: fetch_minute_bars(client, "QQQ", start, end, feed), path)

    return fetch


def main(argv: list[str] | None = None, fetch: Fetch | None = None) -> int:
    p = argparse.ArgumentParser(prog="qqqbot")
    sub = p.add_subparsers(dest="cmd", required=True)
    bt = sub.add_parser("backtest", help="replay history through the strategy")
    bt.add_argument("--start", type=date.fromisoformat, required=True)
    bt.add_argument("--end", type=date.fromisoformat, required=True)
    bt.add_argument("--out", type=Path, default=Path("logs/backtest_trades.csv"))
    bt.add_argument("--feed", choices=["sip", "iex"], default="sip")
    bt.add_argument("--cache-dir", type=Path, default=Path("data"))
    args = p.parse_args(argv)

    if args.end < args.start:
        print("error: --end is before --start", file=sys.stderr)
        return 2
    try:
        fetch = fetch or _alpaca_fetcher(args.feed, args.cache_dir)
    except ConfigError as e:  # pragma: no cover - needs real env
        print(f"error: {e}", file=sys.stderr)
        return 1

    bars = fetch(args.start - timedelta(days=WARMUP_CALENDAR_DAYS), args.end)
    res = run_backtest(group_sessions(bars), start=args.start, end=args.end)
    write_trades_csv(res.trades, args.out)

    for k, v in summarize(res.trades, res.days_evaluated).items():
        print(f"{k:>18}: {round(v, 4) if isinstance(v, float) else v}")
    skipped = {r: list(res.skipped.values()).count(r) for r in set(res.skipped.values())}
    print(f"{'skipped_days':>18}: {skipped}")
    print(f"{'trade_log':>18}: {args.out}")
    return 0
