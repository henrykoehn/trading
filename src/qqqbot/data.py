"""Turning raw minute bars into per-day sessions, plus a CSV cache."""

import csv
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from qqqbot.bars import Bar, DailyBar

ET = ZoneInfo("America/New_York")
SESSION_OPEN = time(9, 30)
SESSION_CLOSE = time(16, 0)
_FIELDS = ["start", "open", "high", "low", "close", "volume"]


def group_sessions(
    bars: Iterable[Bar], closes: Mapping[date, time] | None = None
) -> dict[date, list[Bar]]:
    """Regular-session bars grouped by date, both sorted.

    `closes` is the market calendar (date -> close time). When given, only
    calendar dates are kept and each is cut at its real close, which removes
    after-hours bars on half days (13:00 close). Without it, 16:00 is assumed.
    """
    days: dict[date, list[Bar]] = defaultdict(list)
    for b in bars:
        d = b.start.date()
        if closes is not None and d not in closes:
            continue
        close = closes[d] if closes is not None else SESSION_CLOSE
        if SESSION_OPEN <= b.start.time() < close:
            days[d].append(b)
    return {d: sorted(days[d], key=lambda b: b.start) for d in sorted(days)}


def daily_from_session(bars: Sequence[Bar]) -> DailyBar:
    """Regular-session daily bar built from that day's minute bars."""
    if not bars:
        raise ValueError("empty session")
    return DailyBar(
        day=bars[0].start.date(),
        open=bars[0].open,
        high=max(b.high for b in bars),
        low=min(b.low for b in bars),
        close=bars[-1].close,
    )


def save_bars_csv(bars: Iterable[Bar], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(_FIELDS)
        for b in bars:
            w.writerow([b.start.isoformat(), b.open, b.high, b.low, b.close, b.volume])


def load_bars_csv(path: Path) -> list[Bar]:
    with Path(path).open(newline="") as f:
        return [
            Bar(
                start=datetime.fromisoformat(r["start"]).astimezone(ET),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=float(r["volume"]),
            )
            for r in csv.DictReader(f)
        ]
