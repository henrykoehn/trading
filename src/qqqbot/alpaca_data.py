"""Historical QQQ minute bars from Alpaca, with a local CSV cache."""

from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from qqqbot.bars import Bar
from qqqbot.data import ET, load_bars_csv, save_bars_csv


def to_bars(items: Iterable) -> list[Bar]:
    """Convert Alpaca bar objects (UTC timestamps) to Eastern-time Bars."""
    return [
        Bar(
            start=i.timestamp.astimezone(ET),
            open=float(i.open),
            high=float(i.high),
            low=float(i.low),
            close=float(i.close),
            volume=float(i.volume),
        )
        for i in items
    ]


def fetch_minute_bars(
    client, symbol: str, start: date, end: date, feed: str = "sip", clip_recent: bool = True
) -> list[Bar]:
    """All 1-minute bars for trading dates start..end inclusive.

    Free Alpaca plans can't request the most recent 15 minutes of SIP data,
    so by default the end is clipped to 16 minutes ago. Live trading uses the
    real-time IEX feed with clip_recent=False.
    """
    end_dt = datetime.combine(end + timedelta(days=1), time(0), ET)
    if clip_recent:
        end_dt = min(end_dt, datetime.now(timezone.utc) - timedelta(minutes=16))
    req = StockBarsRequest(
        symbol_or_symbols=symbol,
        timeframe=TimeFrame.Minute,
        start=datetime.combine(start, time(0), ET),
        end=end_dt,
        feed=DataFeed(feed.lower()),
        adjustment=Adjustment.RAW,
    )
    return to_bars(client.get_stock_bars(req).data.get(symbol, []))


def fetch_option_minute_bars(client, symbol: str, day: date) -> list[Bar]:
    """1-minute trade bars for one option contract on one day (empty if none)."""
    from alpaca.data.requests import OptionBarsRequest

    req = OptionBarsRequest(
        symbol_or_symbols=symbol,
        timeframe=TimeFrame.Minute,
        start=datetime.combine(day, time(0), ET),
        end=datetime.combine(day + timedelta(days=1), time(0), ET),
    )
    return to_bars(client.get_option_bars(req).data.get(symbol, []))


def fetch_calendar(trading_client, start: date, end: date) -> dict[date, time]:
    """Market calendar: trading date -> regular-session close time (ET)."""
    from alpaca.trading.requests import GetCalendarRequest

    rows = trading_client.get_calendar(GetCalendarRequest(start=start, end=end))
    return {r.date: r.close.time() for r in rows}


def cached_fetch(fetch: Callable[[], list[Bar]], path: Path) -> list[Bar]:
    """Return bars from `path` if cached, else call `fetch` and cache them."""
    path = Path(path)
    if path.exists():
        return load_bars_csv(path)
    bars = fetch()
    save_bars_csv(bars, path)
    return bars
