"""Synthetic market data for tests. No real prices are used anywhere."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from qqqbot.bars import Bar

ET = ZoneInfo("America/New_York")


def et(day: date, hh: int, mm: int) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=ET)


def make_day(
    day: date,
    closes: list[float],
    day_open: float | None = None,
    volume: float = 1000.0,
    start: time = time(9, 30),
) -> list[Bar]:
    """Build consecutive 1-minute bars starting at `start`.

    Each bar opens at the previous close (the first at `day_open`, defaulting
    to the first close); high/low are the max/min of open and close.
    """
    bars: list[Bar] = []
    prev = closes[0] if day_open is None else day_open
    ts = datetime.combine(day, start, tzinfo=ET)
    for c in closes:
        bars.append(
            Bar(start=ts, open=prev, high=max(prev, c), low=min(prev, c), close=c, volume=volume)
        )
        prev = c
        ts += timedelta(minutes=1)
    return bars


SESSION_MINUTES = 390  # 09:30-16:00


def history_day(day: date) -> list[Bar]:
    """Quiet full session: opens 100, closes alternate 100.05 / 99.95.

    Gives daily high 100.05, low 99.95, close 99.95 -> true range 0.1, and
    |move from open| = 0.0005 every minute -> sigma = 1.25 * 0.0005.
    """
    closes = [100.05 if i % 2 == 0 else 99.95 for i in range(SESSION_MINUTES)]
    return make_day(day, closes, day_open=100.0)


def trade_day(day: date, signal_close: float, after: list[float]) -> list[Bar]:
    """Full session flat at 100 until 09:59, the 09:59 bar closes at
    `signal_close`, then `after` closes from the 10:00 bar on (padded with
    the last value to 16:00)."""
    closes = [100.0] * 29 + [signal_close] + list(after)
    closes += [closes[-1]] * (SESSION_MINUTES - len(closes))
    return make_day(day, closes[:SESSION_MINUTES], day_open=100.0)


def days(n: int, first: date = date(2026, 1, 5)) -> list[date]:
    return [first + timedelta(days=i) for i in range(n)]
