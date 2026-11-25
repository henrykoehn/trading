"""Entry and exit decisions. Pure functions; all prices are QQQ prices."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from enum import Enum

from qqqbot.bars import Bar
from qqqbot.indicators import noise_band, vwap_series
from qqqbot.params import PARAMS, StrategyParams


class Side(Enum):
    CALL = "call"
    PUT = "put"


class ExitReason(Enum):
    TRAILING = "trailing"
    EMERGENCY_STOP = "emergency_stop"
    TIME = "time"


@dataclass(frozen=True)
class DayLevels:
    """Everything fixed for the day once the opening range is done."""

    or_high: float
    or_low: float
    atr: float
    today_open: float
    yesterday_close: float
    sigma: dict[time, float]


@dataclass(frozen=True)
class PositionState:
    side: Side
    entry_price: float
    best_move: float = 0.0


# ---------- schedule ----------

def check_times(params: StrategyParams = PARAMS) -> list[time]:
    """10:00, 10:10, ... 14:00 inclusive."""
    anchor = datetime(2000, 1, 1)
    t = datetime.combine(anchor, params.entry_start)
    end = datetime.combine(anchor, params.entry_end)
    step = timedelta(minutes=params.check_interval_min)
    out = []
    while t <= end:
        out.append(t.time())
        t += step
    return out


def is_check_time(t: time, params: StrategyParams = PARAMS) -> bool:
    return t in check_times(params)


# ---------- entry ----------

def entry_signal(
    close: float,
    or_high: float,
    or_low: float,
    atr: float,
    upper: float,
    lower: float,
    vwap: float,
    params: StrategyParams = PARAMS,
) -> Side | None:
    buffer = params.breakout_atr_mult * atr
    if close > or_high + buffer and close > upper and close > vwap:
        return Side.CALL
    if close < or_low - buffer and close < lower and close < vwap:
        return Side.PUT
    return None


def entry_signal_at(
    bars: Sequence[Bar],
    check_time: time,
    levels: DayLevels,
    params: StrategyParams = PARAMS,
) -> Side | None:
    """Evaluate entry at a scheduled check using the bar that closes at `check_time`.

    `bars` are today's regular-session bars from 09:30. Returns None off
    schedule or when the needed bar / sigma value is missing (skip the check).
    Does NOT enforce max-trades-per-day; the caller tracks that.
    """
    if not is_check_time(check_time, params):
        return None
    upto = [b for b in bars if b.end.time() <= check_time]
    if not upto or upto[-1].end.time() != check_time:
        return None
    sigma_t = levels.sigma.get(check_time)
    if sigma_t is None:
        return None
    upper, lower = noise_band(sigma_t, levels.today_open, levels.yesterday_close)
    return entry_signal(
        close=upto[-1].close,
        or_high=levels.or_high,
        or_low=levels.or_low,
        atr=levels.atr,
        upper=upper,
        lower=lower,
        vwap=vwap_series(upto)[-1],
        params=params,
    )


# ---------- exits ----------

def position_move(side: Side, entry_price: float, close: float) -> float:
    return close - entry_price if side is Side.CALL else entry_price - close


def evaluate_exit(
    state: PositionState,
    close: float,
    now: time,
    atr: float,
    params: StrategyParams = PARAMS,
) -> tuple[PositionState, ExitReason | None]:
    """Update best_move with this close and decide whether to sell.

    Priority when several fire at once: emergency stop, trailing, time.
    """
    if atr <= 0:
        raise ValueError("atr must be positive")
    move = position_move(state.side, state.entry_price, close)
    state = replace(state, best_move=max(state.best_move, move))

    if move <= -params.emergency_stop_atr * atr:
        return state, ExitReason.EMERGENCY_STOP
    if (
        state.best_move >= params.trail_activation_atr * atr
        and move <= params.trail_giveback * state.best_move
    ):
        return state, ExitReason.TRAILING
    if now >= params.time_exit:
        return state, ExitReason.TIME
    return state, None
