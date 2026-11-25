"""Indicators: opening range, ATR, VWAP, noise band. Pure functions, no I/O."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import time

from qqqbot.bars import Bar, DailyBar


def opening_range(
    bars: Sequence[Bar], start: time = time(9, 30), end: time = time(9, 45)
) -> tuple[float, float]:
    """(high, low) of bars lying fully inside [start, end]."""
    window = [b for b in bars if b.start.time() >= start and b.end.time() <= end]
    if not window:
        raise ValueError(f"no bars between {start} and {end}")
    return max(b.high for b in window), min(b.low for b in window)


def true_range(high: float, low: float, prev_close: float) -> float:
    return max(high - low, abs(high - prev_close), abs(low - prev_close))


def atr(daily: Sequence[DailyBar], length: int = 5) -> float:
    """Simple average true range of the last `length` daily bars.

    Needs `length + 1` bars: the extra oldest bar supplies the first prev_close.
    Pass only COMPLETED days (i.e. up to yesterday).
    """
    if len(daily) < length + 1:
        raise ValueError(f"need {length + 1} daily bars, got {len(daily)}")
    recent = daily[-(length + 1):]
    ranges = [
        true_range(cur.high, cur.low, prev.close) for prev, cur in zip(recent, recent[1:])
    ]
    return sum(ranges) / length


def vwap_series(bars: Sequence[Bar]) -> list[float]:
    """Running VWAP using typical price (H+L+C)/3. Pass bars from 09:30 only."""
    out: list[float] = []
    pv = vol = 0.0
    for b in bars:
        tp = (b.high + b.low + b.close) / 3
        pv += tp * b.volume
        vol += b.volume
        out.append(pv / vol if vol > 0 else tp)
    return out


def noise_sigma(history: Sequence[Sequence[Bar]], multiplier: float = 1.25) -> dict[time, float]:
    """sigma[t] = multiplier * mean over days of |close[d,t] / open[d] - 1|.

    `history` is one list of regular-session 1-minute bars per prior day.
    Keyed by bar END time-of-day. Days missing a minute are left out of that
    minute's average.
    """
    if not history or any(not day for day in history):
        raise ValueError("noise_sigma needs at least one non-empty day of bars")
    moves: dict[time, list[float]] = defaultdict(list)
    for day in history:
        day_open = day[0].open
        for b in day:
            moves[b.end.time()].append(abs(b.close / day_open - 1))
    return {t: multiplier * sum(m) / len(m) for t, m in moves.items()}


def noise_band(sigma_t: float, today_open: float, yesterday_close: float) -> tuple[float, float]:
    """(upper, lower) noise band for one minute."""
    upper = max(today_open, yesterday_close) * (1 + sigma_t)
    lower = min(today_open, yesterday_close) * (1 - sigma_t)
    return upper, lower
