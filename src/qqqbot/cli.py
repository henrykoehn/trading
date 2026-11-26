"""Command line: `uv run python -m qqqbot backtest --start 2025-01-01 --end 2025-12-31`."""

import argparse
import sys
import time as _time
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

from qqqbot.backtest import run_backtest, summarize, write_trades_csv
from qqqbot.bars import Bar
from qqqbot.broker import AlpacaBroker
from qqqbot.config import ConfigError, load_bot_config, load_settings
from qqqbot.data import ET, group_sessions
from qqqbot.eventlog import EventLog
from qqqbot.execution import choose_contract, mid_price
from qqqbot.options import OptionBars, price_trades, summarize_options, write_option_trades_csv
from qqqbot.signals import Side

Fetch = Callable[[date, date], list[Bar]]
Calendar = Callable[[date, date], dict[date, time]]
WARMUP_CALENDAR_DAYS = 45  # enough to cover 20 trading days of history
EXPIRY_LOOKAHEAD_DAYS = 10  # calendar days past --end, for 1-3 trading-day expiries


def _alpaca_sources(feed: str, cache_dir: Path | None) -> tuple[Fetch, Calendar, OptionBars]:  # pragma: no cover - network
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
        if cache_dir is None:  # live mode: don't let a daily cache file fill the disk
            return fetch_minute_bars(data_client, "QQQ", start, end, feed)
        path = cache_dir / f"QQQ_1min_{feed}_{start}_{end}.csv"
        return cached_fetch(lambda: fetch_minute_bars(data_client, "QQQ", start, end, feed), path)

    def calendar(start: date, end: date) -> dict[date, time]:
        return fetch_calendar(trading_client, start, end)

    def option_bars(symbol: str, day: date) -> list[Bar]:
        path = cache_dir / "options" / f"{symbol}_{day}.csv"
        return cached_fetch(lambda: fetch_option_minute_bars(option_client, symbol, day), path)

    return fetch, calendar, option_bars


def _paper_check(args, broker, today: date, sleep) -> int:
    """Verify the paper account, market data and contract lookup. Orders only with --test-order."""
    cfg = load_bot_config(args.config)
    log = EventLog(cfg.log_dir / "events.csv")
    acct = broker.account_summary()
    print(f"account: {acct['account_number']}  status={acct['status']}  "
          f"buying_power=${acct['buying_power']:,.2f}  (PAPER)")
    is_open = broker.market_open()
    print(f"market: {'open' if is_open else 'closed'}")
    price = broker.stock_price("QQQ")
    print(f"QQQ last trade: {price}")
    days = broker.trading_days(today, today + timedelta(days=EXPIRY_LOOKAHEAD_DAYS))
    symbol = choose_contract(broker, Side.CALL, price, today, days)
    if symbol is None:
        print("no call contract found 1-3 trading days out")
        return 1
    q = broker.quote(symbol)
    try:
        mid = f"{mid_price(q):.2f}"
    except ValueError:
        mid = "n/a (no usable quote)"
    print(f"contract: {symbol}  bid={q.bid:.2f}  ask={q.ask:.2f}  mid={mid}")
    print(f"config: contracts={cfg.contracts}  kill_switch={cfg.kill_switch}  log={log.path}")

    if args.test_order:
        if not is_open:
            print("market closed: skipping test order")
            return 0
        oid = broker.buy_limit(symbol, 1, 0.01)  # a penny bid can't fill at a real market
        log.log("test_order_submitted", contract=symbol, qty=1, limit_price=0.01,
                order_id=oid, reason="paper-check")
        sleep(2)
        broker.cancel(oid)
        st = broker.order(oid)
        log.log("test_order_canceled", contract=symbol, order_id=oid, reason=st.status)
        print(f"test order {oid}: submitted at $0.01 and canceled (status: {st.status})")
    return 0


def _live_runner(args):  # pragma: no cover - live network
    """Build (run_one(day), clock, log) wired to Alpaca paper. Logic lives in qqqbot.live."""
    from alpaca.data.historical import StockHistoricalDataClient

    from qqqbot.alpaca_data import fetch_minute_bars
    from qqqbot.live import reloading_config, run_session
    from qqqbot.state import StateStore

    settings = load_settings()
    cfg = load_bot_config(args.config)
    log = EventLog(cfg.log_dir / "events.csv")
    broker = AlpacaBroker.from_settings(settings)
    fetch, calendar, _ = _alpaca_sources("sip", cache_dir=None)
    live_client = StockHistoricalDataClient(settings.api_key, settings.secret_key)
    config_loader = reloading_config(lambda: load_bot_config(args.config), log)

    def live_bars(now: datetime) -> list[Bar]:
        return fetch_minute_bars(live_client, "QQQ", now.date(), now.date(), feed="iex", clip_recent=False)

    def clock() -> datetime:
        return datetime.now(ET)

    def run_one(day: date) -> int:
        return run_session(
            broker=broker, fetch=fetch, calendar=calendar, live_bars=live_bars,
            config_loader=config_loader, log=log, store=StateStore(cfg.log_dir / "state.json"),
            clock=clock, sleep=_time.sleep, today=day,
        )

    return run_one, clock, log


def _run(args) -> int:  # pragma: no cover - live network
    run_one, clock, _ = _live_runner(args)
    return run_one(clock().date())


def _daemon(args) -> int:  # pragma: no cover - live network
    from qqqbot.live import daemon_loop

    run_one, clock, log = _live_runner(args)
    print("qqqbot daemon started (paper). Runs each trading day; Ctrl+C / docker stop to quit.", flush=True)
    daemon_loop(run_one, clock, _time.sleep, log)
    return 0


def main(
    argv: list[str] | None = None,
    fetch: Fetch | None = None,
    calendar: Calendar | None = None,
    option_bars: OptionBars | None = None,
    broker=None,
    today: date | None = None,
    sleep: Callable[[float], None] = _time.sleep,
) -> int:
    p = argparse.ArgumentParser(prog="qqqbot")
    sub = p.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("paper-check", help="check the Alpaca paper account and contract lookup")
    pc.add_argument("--config", type=Path, default=Path("config.toml"))
    pc.add_argument("--test-order", action="store_true",
                    help="place and cancel a $0.01 buy (cannot fill) to test order plumbing")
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
    rn = sub.add_parser("run", help="trade today's session on the Alpaca PAPER account")
    rn.add_argument("--config", type=Path, default=Path("config.toml"))
    dm = sub.add_parser("daemon", help="run every trading day forever (for the container)")
    dm.add_argument("--config", type=Path, default=Path("config.toml"))
    cb = sub.add_parser("copycat-backtest", help="replay a famous investor's 13F filings vs SPY")
    cb.add_argument("--start", type=date.fromisoformat, default=date(2016, 1, 4))
    cb.add_argument("--end", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    cb.add_argument("--cash", type=float, default=100_000.0)
    cb.add_argument("--config", type=Path, default=Path("copycat.toml"))
    cb.add_argument("--cache-dir", type=Path, default=Path("data"))
    cb.add_argument("--out", type=Path, default=Path("logs/copycat_curve.csv"))
    for name, text in (("copycat-check", "show the copycat paper account and targets (no orders)"),
                       ("copycat-run", "run today's copycat check on its PAPER account"),
                       ("copycat-daemon", "run the copycat check every trading day (for the container)")):
        cp = sub.add_parser(name, help=text)
        cp.add_argument("--config", type=Path, default=Path("copycat.toml"))
        cp.add_argument("--env-file", type=Path, default=Path(".env.copycat"),
                        help="keys of the copycat's own paper account (environment variables win)")
    args = p.parse_args(argv)

    if args.cmd.startswith("copycat-"):  # pragma: no cover - live network
        from qqqbot.copycat import commands

        run = {"copycat-backtest": commands.backtest_command, "copycat-check": commands.check_command,
               "copycat-run": commands.run_command, "copycat-daemon": commands.daemon_command}[args.cmd]
        try:
            return run(args)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    if args.cmd in ("run", "daemon"):  # pragma: no cover - live network
        try:
            return _run(args) if args.cmd == "run" else _daemon(args)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    if args.cmd == "paper-check":
        try:
            if broker is None:  # pragma: no cover - needs real env
                broker = AlpacaBroker.from_settings(load_settings())
            return _paper_check(args, broker, today or datetime.now(ET).date(), sleep)
        except ConfigError as e:  # pragma: no cover - needs real env
            print(f"error: {e}", file=sys.stderr)
            return 1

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
