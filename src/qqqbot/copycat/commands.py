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
