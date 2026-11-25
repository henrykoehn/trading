"""Phase 5: the minute-by-minute paper-trading loop.

`Trader.on_minute` is called once per minute with today's completed bars. It
builds the day's levels after the opening range, checks entries on the
10-minute schedule, and manages the open position on every 1-minute close.
`run_day` drives it from a clock; `run_session` wires a whole trading day.
"""

import time as _time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from qqqbot.bars import Bar, DailyBar
from qqqbot.config import BotConfig, ConfigError
from qqqbot.data import SESSION_CLOSE, SESSION_OPEN, daily_from_session, group_sessions
from qqqbot.eventlog import EventLog
from qqqbot.execution import choose_contract, enter_position, exit_position
from qqqbot.indicators import atr, noise_sigma, opening_range
from qqqbot.params import PARAMS, StrategyParams
from qqqbot.signals import DayLevels, PositionState, Side, entry_signal_at, evaluate_exit, is_check_time
from qqqbot.state import Position, StateStore

LAST_EXIT_ATTEMPT = time(16, 15)  # QQQ options trade until 16:15
WAKE_OFFSET_S = 5  # wake a few seconds after each minute so its bar is published
HISTORY_CALENDAR_DAYS = 45
EXPIRY_LOOKAHEAD_DAYS = 10


def reloading_config(load: Callable[[], BotConfig], log: EventLog) -> Callable[[], BotConfig]:
    """Re-read config each call; on a bad edit keep the last good config so a
    typo can never stop the bot from managing an open position."""
    last = load()  # must be valid at startup
    broken = False

    def get() -> BotConfig:
        nonlocal last, broken
        try:
            last = load()
            broken = False
        except ConfigError as e:
            if not broken:
                log.log("config_error", reason=f"using last good config: {e}"[:300])
            broken = True
        return last

    return get


def todays_session_bars(bars: Sequence[Bar], now: datetime) -> list[Bar]:
    """Regular-session bars that have finished by `now` (drops pre-market and the forming bar)."""
    return [b for b in bars if b.start.time() >= SESSION_OPEN and b.end <= now]


class Trader:
    def __init__(
        self, broker, day: date, trading_days: Sequence[date], history: Sequence[Sequence[Bar]],
        daily: Sequence[DailyBar], log: EventLog, store: StateStore,
        config_loader: Callable[[], BotConfig], params: StrategyParams = PARAMS,
        sleep: Callable[[float], None] = _time.sleep, underlying: str = "QQQ",
    ):
        self.broker, self.day, self.trading_days = broker, day, list(trading_days)
        self.log, self.store, self.config_loader = log, store, config_loader
        self.params, self.sleep, self.underlying = params, sleep, underlying
        self.atr = atr(daily, params.atr_length)
        self.yesterday_close = daily[-1].close
        self.sigma = noise_sigma(history, params.noise_multiplier)
        self.levels: DayLevels | None = None
        self.skip_day = False
        self.state = None

    @property
    def has_position(self) -> bool:
        return bool(self.state and self.state.position)

    # ----- startup / recovery -----
    def start(self) -> None:
        self.state = self.store.load(self.day)
        pos = self.state.position
        if pos:
            held = self.broker.position_qty(pos.symbol)
            if held <= 0:
                self.log.log("position_missing", side=pos.side, contract=pos.symbol, qty=pos.qty,
                             reason="broker shows no position; clearing")
                self.state.position = None
            else:
                if held != pos.qty:
                    self.log.log("position_qty_adjusted", contract=pos.symbol, qty=held,
                                 reason=f"state had {pos.qty}")
                    pos.qty = held
                self.log.log("position_recovered", side=pos.side, contract=pos.symbol, qty=pos.qty,
                             qqq_price=pos.entry_price, option_price=pos.opt_entry)
        self.store.save(self.state)

    # ----- every minute -----
    def on_minute(self, now: time, bars: Sequence[Bar]) -> None:
        cfg = self.config_loader()  # re-read so the kill switch works while running
        if self.levels is None and not self.skip_day and now >= self.params.or_end:
            self._build_levels(bars)
        if self.state.position:
            self._manage(now, bars)
            return
        if self.state.traded_today or self.skip_day or self.levels is None:
            return
        if is_check_time(now, self.params):
            self._try_enter(now, bars, cfg)

    def _build_levels(self, bars: Sequence[Bar]) -> None:
        if not bars or bars[0].start.time() != self.params.or_start:
            self.skip_day = True
            self.log.log("day_skipped", reason="missing 09:30 bar")
            return
        if bars[-1].end.time() < self.params.or_end:
            return  # opening-range bars not all in yet; try next minute
        hi, lo = opening_range(bars, self.params.or_start, self.params.or_end)
        self.levels = DayLevels(or_high=hi, or_low=lo, atr=self.atr, today_open=bars[0].open,
                                yesterday_close=self.yesterday_close, sigma=self.sigma)
        self.log.log("levels_ready", reason=f"OR {hi:.2f}-{lo:.2f} ATR {self.atr:.2f} "
                                            f"open {bars[0].open:.2f} prev close {self.yesterday_close:.2f}")

    def _try_enter(self, now: time, bars: Sequence[Bar], cfg: BotConfig) -> None:
        side = entry_signal_at(bars, now, self.levels, self.params)
        if side is None:
            return
        close = bars[-1].close
        self.log.log("signal", side=side, qqq_price=close)
        if cfg.kill_switch:
            self.log.log("entry_skipped", side=side, qqq_price=close, reason="kill_switch")
            return
        symbol = choose_contract(self.broker, side, close, self.day, self.trading_days)
        if symbol is None:
            self.log.log("no_contract", side=side, qqq_price=close)
            return
        fill = enter_position(self.broker, symbol, cfg.contracts, self.log, side, sleep=self.sleep)
        if fill is None:
            return  # unfilled entries don't count as the day's trade (Q7)
        qqq = self.broker.stock_price(self.underlying)  # Q5: QQQ price at the fill
        self.state.position = Position(symbol=symbol, side=side.value, qty=fill.qty, entry_price=qqq,
                                       best_move=0.0, opt_entry=fill.avg_price, opened=self.day)
        self.state.traded_today = True
        self.store.save(self.state)
        self.log.log("position_opened", side=side, contract=symbol, qty=fill.qty,
                     qqq_price=qqq, option_price=fill.avg_price)

    def _manage(self, now: time, bars: Sequence[Bar]) -> None:
        pos = self.state.position
        side = Side(pos.side)
        close = bars[-1].close if bars else None
        reason = None
        if pos.opened != self.day:
            reason = "stale_position"
        elif close is not None:
            ps, exit_reason = evaluate_exit(PositionState(side, pos.entry_price, pos.best_move),
                                            close, now, self.atr, self.params)
            if ps.best_move != pos.best_move:
                pos.best_move = ps.best_move
                self.store.save(self.state)
            reason = exit_reason.value if exit_reason else None
        if reason is None and now >= self.params.time_exit:
            reason = "time"  # even if bars stopped arriving
        if reason:
            self._exit(pos, side, reason, close)

    def _exit(self, pos: Position, side: Side, reason: str, close: float | None) -> None:
        fill = exit_position(self.broker, pos.symbol, pos.qty, self.log, side, reason, sleep=self.sleep)
        left = pos.qty - fill.qty
        if left <= 0:
            self.state.position = None
            self.log.log("position_closed", side=side, contract=pos.symbol, qty=fill.qty,
                         qqq_price=close, option_price=fill.avg_price, reason=reason)
        else:
            pos.qty = left
            self.log.log("exit_incomplete", side=side, contract=pos.symbol, qty=left, reason=reason)
        self.store.save(self.state)


def run_day(trader, get_bars: Callable[[datetime], Sequence[Bar]], clock: Callable[[], datetime],
            sleep: Callable[[float], None], log: EventLog) -> None:
    """Call trader.on_minute once per minute from 09:30 until 16:00 (or until
    the position is closed, trying until 16:15). Errors are logged, never fatal."""
    while True:
        now = clock()
        minute = now.replace(second=0, microsecond=0)
        t = minute.time()
        if t < SESSION_OPEN:
            open_at = datetime.combine(now.date(), SESSION_OPEN, tzinfo=now.tzinfo)
            sleep((open_at - now).total_seconds() + WAKE_OFFSET_S)
            continue
        if t >= LAST_EXIT_ATTEMPT:
            if trader.has_position:
                log.log("position_left_open", reason="could not exit by 16:15")
            break
        if t >= SESSION_CLOSE and not trader.has_position:
            break
        try:
            trader.on_minute(t, get_bars(now))
        except Exception as e:  # keep managing the position no matter what
            log.log("error", reason=f"{type(e).__name__}: {e}"[:300])
        sleep(_seconds_until(minute + timedelta(minutes=1, seconds=WAKE_OFFSET_S), clock()))


DAEMON_WAKE = time(9, 0)
DAEMON_RETRY_S = 300


def _seconds_until(target: datetime, now: datetime) -> float:
    """Real elapsed seconds (UTC-based, so DST changes are handled)."""
    return max((target.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds(), 0)


def daemon_loop(run_one: Callable[[date], int], clock: Callable[[], datetime],
                sleep: Callable[[float], None], log: EventLog, wake: time = DAEMON_WAKE,
                retry_s: float = DAEMON_RETRY_S, max_runs: int | None = None) -> None:
    """Run today's session now, then each following day at `wake` (ET), forever.

    A failed run (e.g. history download) is retried every `retry_s` until
    16:15; after that the day is given up and the loop waits for tomorrow.
    """
    runs = 0
    while max_runs is None or runs < max_runs:
        day = clock().date()
        runs += 1
        try:
            run_one(day)
        except Exception as e:
            log.log("daemon_error", reason=f"{type(e).__name__}: {e}"[:300])
            if clock().date() == day and clock().time() < LAST_EXIT_ATTEMPT:
                sleep(retry_s)
                continue
        now = clock()
        tomorrow = datetime.combine(now.date() + timedelta(days=1), wake, tzinfo=now.tzinfo)
        sleep(_seconds_until(tomorrow, now))


@dataclass(frozen=True)
class History:
    sessions: list[list[Bar]]
    daily: list[DailyBar]
    trading_days: list[date]
    close_today: time | None


def load_history(fetch, calendar, today: date, params: StrategyParams = PARAMS) -> History:
    start = today - timedelta(days=HISTORY_CALENDAR_DAYS)
    closes = calendar(start, today + timedelta(days=EXPIRY_LOOKAHEAD_DAYS))
    sessions = group_sessions(fetch(start, today - timedelta(days=1)), closes)
    prior = [d for d in sorted(sessions) if d < today]
    hist = [sessions[d] for d in prior[-params.noise_lookback_days:]]
    daily = [daily_from_session(sessions[d]) for d in prior[-(params.atr_length + 1):]]
    if len(hist) < params.noise_lookback_days or len(daily) < params.atr_length + 1:
        raise ValueError(f"not enough history before {today}: {len(hist)} sessions")
    return History(sessions=hist, daily=daily, trading_days=sorted(closes), close_today=closes.get(today))


def run_session(broker, fetch, calendar, live_bars, config_loader, log: EventLog, store: StateStore,
                clock, sleep, today: date, params: StrategyParams = PARAMS) -> int:
    cal = calendar(today, today + timedelta(days=EXPIRY_LOOKAHEAD_DAYS))
    if today not in cal:
        print(f"{today}: market closed today, nothing to do", flush=True)
        return 0
    if cal[today] < SESSION_CLOSE:
        print(f"{today}: half day (closes {cal[today]:%H:%M}), skipping per Q10", flush=True)
        log.log("day_skipped", reason=f"half day, closes {cal[today]:%H:%M}")
        return 0
    h = load_history(fetch, calendar, today, params)
    trader = Trader(broker=broker, day=today, trading_days=h.trading_days, history=h.sessions,
                    daily=h.daily, log=log, store=store, config_loader=config_loader,
                    params=params, sleep=sleep)
    trader.start()
    print(f"{today}: running (paper). ATR {trader.atr:.2f}. Events -> {log.path}", flush=True)
    run_day(trader, lambda now: todays_session_bars(live_bars(now), now), clock, sleep, log)
    print(f"{today}: done", flush=True)
    return 0
