"""Command line: `uv run python -m qqqbot backtest --start 2025-01-01 --end 2025-12-31`."""

import argparse
import sys
from collections.abc import Callable
from datetime import date, time, timedelta
from pathlib import Path

from qqqbot.backtest import run_backtest, summarize, write_trades_csv
from qqqbot.bars import Bar
from qqqbot.config import ConfigError, load_settings
from qqqbot.data import group_sessions
from qqqbot.options import OptionBars, price_trades, summarize_options, write_option_trades_csv

Fetch = Callable[[date, date], list[Bar]]
Calendar = Callable[[date, date], dict[date, time]]
WARMUP_CALENDAR_DAYS = 45  # enough to cover 20 trading days of history
EXPIRY_LOOKAHEAD_DAYS = 10  # calendar days past --end, for 1-3 trading-day expiries


def _alpaca_sources(feed: str, cache_dir: Path) -> tuple[Fetch, Calendar, OptionBars]:  # pragma: no cover - network
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.historical.option import OptionHistoricalDataClient
    from alpaca.trading.client import TradingClient

    from qqqbot.alpaca_data import (
        cached_fetch,
        fetch_calendar,
        fetch_minute_bars,
        fetch_option_minute_bars,
    )

    s = load_settings()
    data_client = StockHistoricalDataClient(s.api_key, s.secret_key)
    option_client = OptionHistoricalDataClient(s.api_key, s.secret_key)
    trading_client = TradingClient(s.api_key, s.secret_key, paper=True)

    def fetch(start: date, end: date) -> list[Bar]:
        path = cache_dir / f"QQQ_1min_{feed}_{start}_{end}.csv"
        return cached_fetch(lambda: fetch_minute_bars(data_client, "QQQ", start, end, feed), path)

    def calendar(start: date, end: date) -> dict[date, time]:
        return fetch_calendar(trading_client, start, end)

    def option_bars(symbol: str, day: date) -> list[Bar]:
        path = cache_dir / "options" / f"{symbol}_{day}.csv"
        return cached_fetch(lambda: fetch_option_minute_bars(option_client, symbol, day), path)

    return fetch, calendar, option_bars


def main(
    argv: list[str] | None = None,
    fetch: Fetch | None = None,
    calendar: Calendar | None = None,
    option_bars: OptionBars | None = None,
) -> int:
    p = argparse.ArgumentParser(prog="qqqbot")
    sub = p.add_subparsers(dest="cmd", required=True)
    bt = sub.add_parser("backtest", help="replay history through the strategy")
    bt.add_argument("--start", type=date.fromisoformat, required=True)
    bt.add_argument("--end", type=date.fromisoformat, required=True)
    bt.add_argument("--out", type=Path, default=Path("logs/backtest_trades.csv"))
    bt.add_argument("--feed", choices=["sip", "iex"], default="sip")
    bt.add_argument("--cache-dir", type=Path, default=Path("data"))
    bt.add_argument("--options", action="store_true", help="also price trades with real option data")
    bt.add_argument("--options-out", type=Path, default=Path("logs/backtest_option_trades.csv"))
    bt.add_argument("--contracts", type=int, default=1)
    bt.add_argument("--slippage", type=float, default=0.01, help="$ per share per side")
    args = p.parse_args(argv)

    if args.end < args.start:
        print("error: --end is before --start", file=sys.stderr)
        return 2
    if fetch is None:  # pragma: no cover - needs real env
        try:
            fetch, calendar, option_bars = _alpaca_sources(args.feed, args.cache_dir)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    first = args.start - timedelta(days=WARMUP_CALENDAR_DAYS)
    bars = fetch(first, args.end)
    # Calendar runs past --end so the last trades still have expiries to pick.
    closes = calendar(first, args.end + timedelta(days=EXPIRY_LOOKAHEAD_DAYS)) if calendar else None
    res = run_backtest(group_sessions(bars, closes), start=args.start, end=args.end)
    write_trades_csv(res.trades, args.out)

    for k, v in summarize(res.trades, res.days_evaluated).items():
        print(f"{k:>18}: {round(v, 4) if isinstance(v, float) else v}")
    skipped = {r: list(res.skipped.values()).count(r) for r in set(res.skipped.values())}
    print(f"{'skipped_days':>18}: {skipped}")
    print(f"{'trade_log':>18}: {args.out}")

    if args.options:
        if option_bars is None or closes is None:  # pragma: no cover - defensive
            print("error: --options needs option data and a market calendar", file=sys.stderr)
            return 1
        priced, missing = price_trades(
            res.trades, sorted(closes), option_bars,
            contracts=args.contracts, slippage=args.slippage,
        )
        write_option_trades_csv(priced, args.options_out)
        print(f"\n--- options ({args.contracts} contract(s), ${args.slippage}/share slippage per side) ---")
        for k, v in summarize_options(priced, len(res.trades)).items():
            print(f"{k:>20}: {round(v, 2) if isinstance(v, float) else v}")
        reasons = [r for _, r in missing]
        print(f"{'not_priced':>20}: { {r: reasons.count(r) for r in set(reasons)} }")
        print(f"{'option_trade_log':>20}: {args.options_out}")
    return 0
