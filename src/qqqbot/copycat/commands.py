"""CLI commands for the copycat bot (network wiring; the logic lives in the other modules)."""

import csv
from datetime import timedelta
from pathlib import Path

from qqqbot.copycat import edgar13f as e13
from qqqbot.copycat.backtest import run_copycat_backtest, summarize_curve
from qqqbot.copycat.config import load_copycat_config, load_sec_user_agent
from qqqbot.copycat.holdings import Filing, Snapshot, all_filings, load_snapshot
from qqqbot.copycat.sources import CachingFetcher, cached_figi

LOOKBACK = timedelta(days=140)  # include the filing already public on --start


def load_snapshots(fetcher, cik, min_pct, cache_dir: Path, start, end) -> list[Snapshot]:  # pragma: no cover - network
    index = e13.ticker_index(fetcher)
    resolver = cached_figi(e13.Fetcher(), cache_dir / "figi.json")
    snaps = []
    for f in all_filings(fetcher, cik):
        if not (start - LOOKBACK <= f.filed <= end):
            continue
        try:
            snaps.append(load_snapshot(fetcher, cik, f, index=index, min_pct=min_pct, resolver=resolver))
        except e13.EdgarError as e:
            print(f"  skipped filing {f.accession} ({f.period}): {e}")
    return snaps


def backtest_command(args) -> int:  # pragma: no cover - network
    from alpaca.data.historical import StockHistoricalDataClient

    from qqqbot.alpaca_data import fetch_daily_closes
    from qqqbot.config import load_settings

    cfg = load_copycat_config(args.config)
    fetcher = CachingFetcher(ua=load_sec_user_agent(), cache_dir=args.cache_dir)
    settings = load_settings()
    print(f"reading 13F filings for CIK {cfg.cik} from SEC ...", flush=True)
    snaps = load_snapshots(fetcher, cfg.cik, cfg.min_pct, Path(args.cache_dir), args.start, args.end)
    symbols = sorted({s for sn in snaps for s in sn.weights} | {"SPY"})
    print(f"{len(snaps)} filings, {len(symbols)} tickers; fetching daily prices from Alpaca ...", flush=True)
    client = StockHistoricalDataClient(settings.api_key, settings.secret_key)
    closes = fetch_daily_closes(client, symbols, args.start, args.end)
    days = sorted(d for d in closes.get("SPY", {}) if args.start <= d <= args.end)
    if len(days) < 2:
        print("error: not enough price history in that range")
        return 1

    res = run_copycat_backtest(snaps, closes, days, args.cash, cfg.invest_fraction, cfg.min_trade)
    spy = Snapshot(Filing("SPY", filed=days[0] - timedelta(days=1), period=days[0]), {"SPY": 1.0})
    bench = run_copycat_backtest([spy], {"SPY": closes["SPY"]}, days, args.cash, 1.0, cfg.min_trade)

    print("\nrebalances (date, quarter, stocks, share of 13F with a price, skipped):")
    periods = {s.filing.accession: s.filing.period for s in snaps}
    stocks = {s.filing.accession: len(s.weights) for s in snaps}
    for r in res.rebalances:
        miss = f"  no price: {', '.join(r.missing)}" if r.missing else ""
        print(f"  {r.day}  {periods[r.accession]}  {stocks[r.accession]:>3}  {r.coverage:6.1%}{miss}")

    print(f"\n{'':>14} {'copycat':>12} {'SPY':>12}")
    a, b = summarize_curve(res.curve), summarize_curve(bench.curve)
    print(f"{'start':>14} {a['start']!s:>12} {b['start']!s:>12}")
    print(f"{'end value':>14} {a['end_value']:>12,.0f} {b['end_value']:>12,.0f}")
    for k in ("total_return", "cagr", "max_drawdown"):
        print(f"{k:>14} {a[k]:>12.1%} {b[k]:>12.1%}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "copycat", "spy"])
        for (d, v), (_, s) in zip(res.curve, bench.curve):
            w.writerow([d.isoformat(), f"{v:.2f}", f"{s:.2f}"])
    print(f"\n{'curve':>14}: {out}")
    return 0


# ---------------------------------------------------------------- live paper trading

def _live_parts(args):  # pragma: no cover - network
    import time as _time
    from datetime import datetime

    from qqqbot.config import load_settings
    from qqqbot.copycat.broker import AlpacaStockBroker
    from qqqbot.copycat.holdings import latest_filed_before
    from qqqbot.copycat.live import COPYCAT_FIELDS, CopycatStateStore
    from qqqbot.data import ET
    from qqqbot.eventlog import EventLog

    cfg = load_copycat_config(args.config)
    settings = load_settings(args.env_file)
    broker = AlpacaStockBroker.from_settings(settings)
    fetcher = CachingFetcher(ua=load_sec_user_agent(args.env_file), cache_dir=cfg.log_dir)
    log = EventLog(cfg.log_dir / "events.csv", fields=COPYCAT_FIELDS)
    store = CopycatStateStore(cfg.log_dir / "state.json")

    def latest_snapshot(day, cfg_now=None):
        c = cfg_now or load_copycat_config(args.config)
        filing = latest_filed_before(all_filings(fetcher, c.cik), day)
        if filing is None:
            return None
        resolver = cached_figi(e13.Fetcher(), c.log_dir / "figi.json")
        return load_snapshot(fetcher, c.cik, filing, index=e13.ticker_index(fetcher),
                             min_pct=c.min_pct, resolver=resolver)

    def clock():
        return datetime.now(ET)

    return cfg, broker, log, store, latest_snapshot, clock, _time.sleep


def check_command(args) -> int:  # pragma: no cover - network
    """Show the account and what the bot would do. Places no orders."""
    from qqqbot.copycat.live import _plan

    cfg, broker, _, store, latest_snapshot, clock, _ = _live_parts(args)
    acct = broker.account()
    held = broker.positions()
    print(f"account: equity=${acct.equity:,.2f}  cash=${acct.cash:,.2f}  positions={len(held)}  (PAPER)")
    foreign = [h for h in held if h.asset_class != "us_equity"]
    if foreign:
        print(f"STOP: this account holds {foreign[0].asset_class} ({foreign[0].symbol}). "
              "It looks like the QQQ bot's account; give the copycat bot its own paper account.")
        return 1
    snap = latest_snapshot(clock().date(), cfg)
    if snap is None:
        print("no 13F filed yet")
        return 0
    f = snap.filing
    applied = store.load().applied
    print(f"latest 13F: quarter {f.period}, filed {f.filed} ({f.accession})"
          f"  {'already applied' if applied == f.accession else 'NOT applied yet'}")
    print(f"targets ({len(snap.weights)} stocks):")
    for sym, w in sorted(snap.weights.items(), key=lambda kv: -kv[1]):
        print(f"  {sym:<7} {w:6.2%}")
    orders = _plan(broker, snap.weights, cfg, {})
    print(f"a rebalance now would place {len(orders)} orders "
          f"(sells ${sum(o.notional for o in orders if o.side == 'sell'):,.0f}, "
          f"buys ${sum(o.notional for o in orders if o.side == 'buy'):,.0f})")
    print(f"config: invest_fraction={cfg.invest_fraction}  min_pct={cfg.min_pct}  "
          f"min_trade={cfg.min_trade}  kill_switch={cfg.kill_switch}  log={cfg.log_dir / 'events.csv'}")
    return 0


def _run_one(args):  # pragma: no cover - network
    from qqqbot.copycat.live import run_check, run_copycat_day

    from datetime import datetime, timezone

    from qqqbot.copycat import trader_news
    from qqqbot.copycat.news import blocked_by_filings, news_digest

    _, broker, log, store, latest_snapshot, clock, sleep = _live_parts(args)
    news = trader_news.Fetcher(sec_ua=load_sec_user_agent(args.env_file))

    def blocked(symbols):
        errors: list[str] = []
        out = blocked_by_filings(news, symbols, datetime.now(timezone.utc), errors=errors)
        for e in errors:
            log.log("news_error", reason=f"buy filter: {e}"[:300])
        return out

    def run_one(day):
        def check():
            cfg = load_copycat_config(args.config)  # edits apply on the next check
            result = run_check(day, broker, lambda d: latest_snapshot(d, cfg), cfg, store, log, sleep,
                               blocked=blocked)
            print(f"{day}: {result}", flush=True)
            if result != "wrong_account":
                try:  # information only; a news problem never affects trading
                    held = [h.symbol for h in broker.positions() if h.asset_class == "us_equity"]
                    new = news_digest(news, held, cfg.log_dir / "news.json", cfg.log_dir / "news.csv",
                                      log, datetime.now(timezone.utc))
                    print(f"{day}: {len(new)} new news items", flush=True)
                except Exception as e:
                    log.log("news_error", reason=f"digest: {type(e).__name__}: {e}"[:300])
            return result
        return run_copycat_day(day, broker, check, clock, sleep, log)

    return run_one, clock, sleep, log


def run_command(args) -> int:  # pragma: no cover - network
    run_one, clock, _, _ = _run_one(args)
    print(f"{clock().date()}: {run_one(clock().date())}")
    return 0


def daemon_command(args) -> int:  # pragma: no cover - network
    from datetime import time as dtime

    from qqqbot.live import daemon_loop

    run_one, clock, sleep, log = _run_one(args)
    print("copycat daemon started (paper). Checks each trading day at 10:00 ET.", flush=True)
    daemon_loop(run_one, clock, sleep, log, wake=dtime(9, 55))
    return 0
