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
