"""Replay historical days through the Phase 1 rules (QQQ prices, per share)."""

import csv
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path

from qqqbot.bars import Bar, DailyBar
from qqqbot.data import daily_from_session
from qqqbot.indicators import atr, noise_sigma, opening_range
from qqqbot.params import PARAMS, StrategyParams
from qqqbot.signals import (
    DayLevels,
    PositionState,
    Side,
    check_times,
    entry_signal_at,
    evaluate_exit,
)


@dataclass(frozen=True)
class Trade:
    day: date
    side: Side
    signal_time: time
    signal_close: float
    entry_time: time
    entry_price: float
    exit_time: time
    exit_price: float
    exit_reason: str  # trailing | emergency_stop | time | end_of_data
    move: float  # QQQ $/share in the trade's favour
    best_move: float
    atr: float


@dataclass
class BacktestResult:
    trades: list[Trade] = field(default_factory=list)
    skipped: dict[date, str] = field(default_factory=dict)
    days_evaluated: int = 0


CSV_FIELDS = [
    "day", "side", "signal_time", "signal_close", "entry_time", "entry_price",
    "exit_time", "exit_price", "exit_reason", "move", "best_move", "atr",
]


def simulate_day(
    today: Sequence[Bar],
    history: Sequence[Sequence[Bar]],
    daily: Sequence[DailyBar],
    params: StrategyParams = PARAMS,
) -> Trade | None:
    """Simulate one session. At most one trade (spec: max 1 per day).

    Entry fills at the OPEN of the bar after the signal (Q5 default: price at
    fill). Exits are judged on each 1-minute close and filled at that close.
    """
    or_high, or_low = opening_range(today, params.or_start, params.or_end)
    levels = DayLevels(
        or_high=or_high,
        or_low=or_low,
        atr=atr(daily, params.atr_length),
        today_open=today[0].open,
        yesterday_close=daily[-1].close,
        sigma=noise_sigma(history, params.noise_multiplier),
    )
    checks = set(check_times(params))
    for i, bar in enumerate(today):
        t = bar.end.time()
        if t not in checks:
            continue
        side = entry_signal_at(today[: i + 1], t, levels, params)
        if side is None:
            continue
        if i + 1 >= len(today):
            return None  # no bar to fill on
        return _hold(today, i + 1, side, bar, levels.atr, params)
    return None


def _hold(
    today: Sequence[Bar],
    entry_idx: int,
    side: Side,
    signal_bar: Bar,
    day_atr: float,
    params: StrategyParams,
) -> Trade:
    entry_bar = today[entry_idx]
    state = PositionState(side=side, entry_price=entry_bar.open)
    reason = None
    bar = entry_bar
    for bar in today[entry_idx:]:
        state, exit_reason = evaluate_exit(state, bar.close, bar.end.time(), day_atr, params)
        if exit_reason is not None:
            reason = exit_reason.value
            break
    return Trade(
        day=entry_bar.start.date(),
        side=side,
        signal_time=signal_bar.end.time(),
        signal_close=signal_bar.close,
        entry_time=entry_bar.start.time(),
        entry_price=state.entry_price,
        exit_time=bar.end.time(),
        exit_price=bar.close,
        exit_reason=reason or "end_of_data",
        move=(bar.close - state.entry_price) if side is Side.CALL else (state.entry_price - bar.close),
        best_move=state.best_move,
        atr=day_atr,
    )


def run_backtest(
    sessions: dict[date, list[Bar]],
    params: StrategyParams = PARAMS,
    start: date | None = None,
    end: date | None = None,
) -> BacktestResult:
    """Run every session in [start, end]; earlier sessions still feed history."""
    res = BacktestResult()
    dates = sorted(sessions)
    daily = {d: daily_from_session(sessions[d]) for d in dates if sessions[d]}
    need = max(params.noise_lookback_days, params.atr_length + 1)
    for idx, d in enumerate(dates):
        if (start and d < start) or (end and d > end):
            continue
        bars = sessions[d]
        if idx < need:
            res.skipped[d] = "warmup"
            continue
        if not bars or bars[0].start.time() != params.or_start:
            res.skipped[d] = "missing_open"
            continue
        if bars[-1].end.time() < params.time_exit:
            res.skipped[d] = "short_session"  # half day or truncated data (Q10)
            continue
        history = [sessions[x] for x in dates[idx - params.noise_lookback_days: idx]]
        prior_daily = [daily[x] for x in dates[idx - params.atr_length - 1: idx]]
        try:
            trade = simulate_day(bars, history, prior_daily, params)
        except ValueError:
            res.skipped[d] = "bad_data"
            continue
        res.days_evaluated += 1
        if trade is not None:
            res.trades.append(trade)
    return res


def summarize(trades: Sequence[Trade], days_evaluated: int) -> dict:
    n = len(trades)
    total = sum(t.move for t in trades)
    return {
        "days_evaluated": days_evaluated,
        "trades": n,
        "calls": sum(t.side is Side.CALL for t in trades),
        "puts": sum(t.side is Side.PUT for t in trades),
        "win_rate": (sum(t.move > 0 for t in trades) / n) if n else 0.0,
        "total_move": total,
        "avg_move": total / n if n else 0.0,
        "exit_reasons": dict(Counter(t.exit_reason for t in trades)),
        "max_best_move_atr": max((t.best_move / t.atr for t in trades), default=0.0),
    }


def write_trades_csv(trades: Sequence[Trade], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_FIELDS)
        for t in trades:
            w.writerow([
                t.day.isoformat(), t.side.value,
                t.signal_time.strftime("%H:%M"), round(t.signal_close, 4),
                t.entry_time.strftime("%H:%M"), round(t.entry_price, 4),
                t.exit_time.strftime("%H:%M"), round(t.exit_price, 4),
                t.exit_reason, round(t.move, 4), round(t.best_move, 4), round(t.atr, 4),
            ])
