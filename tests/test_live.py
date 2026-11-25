import csv
from datetime import date, datetime, time, timedelta

import pytest

from qqqbot.config import BotConfig
from qqqbot.data import ET, daily_from_session
from qqqbot.eventlog import EventLog
from qqqbot.live import Trader, load_history, run_day, run_session
from qqqbot.state import BotState, Position, StateStore
from tests.factories import days, history_day, make_day, trade_day
from tests.fakes import SimBroker

# 20 quiet history days -> ATR 0.1, sigma 0.000625, yesterday close 99.95.
HIST_DATES = days(20)
TODAY = days(21)[-1]
HISTORY = [history_day(d) for d in HIST_DATES]
DAILY = [daily_from_session(s) for s in HISTORY[-6:]]
TRADING_DAYS = HIST_DATES + [TODAY] + [TODAY + timedelta(days=i) for i in (1, 2, 3)]


def nosleep(_):
    pass


@pytest.fixture
def env(tmp_path):
    return dict(log=EventLog(tmp_path / "events.csv"), store=StateStore(tmp_path / "state.json"))


def make_trader(env, broker, kill=False, contracts=1):
    t = Trader(
        broker=broker, day=TODAY, trading_days=TRADING_DAYS, history=HISTORY, daily=DAILY,
        log=env["log"], store=env["store"],
        config_loader=lambda: BotConfig(contracts=contracts, kill_switch=kill), sleep=nosleep,
    )
    t.start()
    return t


def feed(trader, bars, start=time(9, 31), end=time(16, 0)):
    m = datetime.combine(TODAY, start)
    while m.time() <= end:
        trader.on_minute(m.time(), [b for b in bars if b.end.time() <= m.time()])
        m += timedelta(minutes=1)


def events(env):
    if not env["log"].path.exists():
        return []
    return [r for r in csv.DictReader(env["log"].path.open())]


def names(env):
    return [r["event"] for r in events(env)]


# ---------- normal day ----------

def test_full_day_enters_at_1000_and_exits_at_1545(env):
    b = SimBroker(qqq=101.0)
    t = make_trader(env, b, contracts=2)
    feed(t, trade_day(TODAY, 101.0, [101.0]))
    ev = names(env)
    assert ev.index("signal") < ev.index("position_opened") < ev.index("position_closed")
    opened = next(r for r in events(env) if r["event"] == "position_opened")
    assert opened["qty"] == "2" and opened["qqq_price"] == "101.0"
    closed = next(r for r in events(env) if r["event"] == "position_closed")
    assert closed["reason"] == "time"
    assert [c[0] for c in b.calls] == ["buy", "sell"]
    assert b.calls[0][1].startswith("QQQ") and "C00101000" in b.calls[0][1]
    s = env["store"].load(TODAY)
    assert s.traded_today and s.position is None


def test_no_trading_before_1000(env):
    b = SimBroker()
    t = make_trader(env, b)
    feed(t, trade_day(TODAY, 101.0, [101.0]), end=time(9, 59))
    assert b.calls == []


def test_levels_logged_once_after_opening_range(env):
    t = make_trader(env, SimBroker())
    feed(t, trade_day(TODAY, 100.0, [100.0]), end=time(10, 30))
    assert names(env).count("levels_ready") == 1


def test_trailing_exit_and_only_one_trade_per_day(env):
    b = SimBroker(qqq=101.0)
    t = make_trader(env, b)
    # 10:01 close 102 (best 1.0 >= 4*0.1), 10:02 close 101.5 (gave back half)
    feed(t, trade_day(TODAY, 101.0, [101.0, 102.0, 101.5]))
    closed = [r for r in events(env) if r["event"] == "position_closed"]
    assert len(closed) == 1 and closed[0]["reason"] == "trailing"
    assert sum(c[0] == "buy" for c in b.calls) == 1  # 10:10+ signals ignored


def test_best_move_is_persisted(env):
    t = make_trader(env, SimBroker(qqq=101.0))
    feed(t, trade_day(TODAY, 101.0, [101.0, 101.3]), end=time(10, 2))
    assert env["store"].load(TODAY).position.best_move == pytest.approx(0.3)


def test_put_entry(env):
    b = SimBroker(qqq=99.0)
    t = make_trader(env, b)
    feed(t, trade_day(TODAY, 99.0, [99.0]), end=time(10, 0))
    assert "P00099000" in b.calls[0][1]


# ---------- entry not filled / kill switch ----------

def test_unfilled_entry_does_not_use_up_the_day(env):
    b = SimBroker(fills=False)
    t = make_trader(env, b)
    feed(t, trade_day(TODAY, 101.0, [101.0]), end=time(10, 10))
    assert sum(c[0] == "buy" for c in b.calls) == 6  # 3 attempts at 10:00 and again at 10:10
    assert env["store"].load(TODAY).traded_today is False


def test_kill_switch_logs_signal_but_never_orders(env):
    b = SimBroker()
    t = make_trader(env, b, kill=True)
    feed(t, trade_day(TODAY, 101.0, [101.0]), end=time(10, 0))
    assert b.calls == []
    assert names(env)[-2:] == ["signal", "entry_skipped"]


def test_no_contract_found(env):
    b = SimBroker()
    b.list_contracts = lambda *a: []
    t = make_trader(env, b)
    feed(t, trade_day(TODAY, 101.0, [101.0]), end=time(10, 0))
    assert names(env)[-1] == "no_contract"


# ---------- data problems ----------

def test_day_without_0930_bar_is_skipped(env):
    b = SimBroker()
    t = make_trader(env, b)
    feed(t, trade_day(TODAY, 101.0, [101.0])[1:], end=time(11, 0))
    assert b.calls == []
    assert names(env).count("day_skipped") == 1


def test_time_exit_even_if_bars_stop_arriving(env):
    b = SimBroker(qqq=101.0)
    t = make_trader(env, b)
    bars = trade_day(TODAY, 101.0, [101.0])[:330]  # data ends 15:00
    feed(t, bars, end=time(15, 45))
    closed = [r for r in events(env) if r["event"] == "position_closed"]
    assert closed and closed[0]["reason"] == "time"


def test_incomplete_exit_keeps_remaining_qty_and_retries(env):
    b = SimBroker(qqq=101.0)
    t = make_trader(env, b, contracts=2)
    bars = trade_day(TODAY, 101.0, [101.0])
    feed(t, bars, end=time(15, 44))
    b.fills = False
    feed(t, bars, start=time(15, 45), end=time(15, 45))
    assert env["store"].load(TODAY).position.qty == 2
    assert "exit_incomplete" in names(env)
    b.fills = True
    feed(t, bars, start=time(15, 46), end=time(15, 46))
    assert env["store"].load(TODAY).position is None


# ---------- restart recovery (Q10) ----------

def test_restart_mid_trade_recovers_and_exits(env):
    b = SimBroker(qqq=101.0)
    bars = trade_day(TODAY, 101.0, [101.0])
    feed(make_trader(env, b), bars, end=time(10, 30))
    t2 = make_trader(env, b)  # simulated restart, same state file and broker
    assert "position_recovered" in names(env)
    feed(t2, bars, start=time(10, 31))
    assert [c[0] for c in b.calls] == ["buy", "sell"]
    assert env["store"].load(TODAY).position is None


def test_restart_clears_position_broker_no_longer_has(env):
    env["store"].save(BotState(day=TODAY, traded_today=True, position=Position(
        symbol="QQQX", side="call", qty=1, entry_price=101.0, best_move=0.0, opt_entry=1.25, opened=TODAY)))
    make_trader(env, SimBroker())
    assert names(env) == ["position_missing"]
    assert env["store"].load(TODAY).position is None


def test_restart_adjusts_qty_to_broker(env):
    b = SimBroker()
    b.positions["QQQX"] = 1
    env["store"].save(BotState(day=TODAY, traded_today=True, position=Position(
        symbol="QQQX", side="call", qty=3, entry_price=101.0, best_move=0.0, opt_entry=1.25, opened=TODAY)))
    make_trader(env, b)
    assert env["store"].load(TODAY).position.qty == 1


def test_leftover_position_from_previous_day_is_sold_first_minute(env):
    b = SimBroker()
    b.positions["QQQOLD"] = 1
    env["store"].save(BotState(day=TODAY - timedelta(days=1), traded_today=True, position=Position(
        symbol="QQQOLD", side="put", qty=1, entry_price=100.0, best_move=0.0, opt_entry=1.0,
        opened=TODAY - timedelta(days=1))))
    t = make_trader(env, b)
    feed(t, trade_day(TODAY, 100.0, [100.0]), start=time(9, 31), end=time(9, 31))
    closed = [r for r in events(env) if r["event"] == "position_closed"]
    assert closed[0]["reason"] == "stale_position"


# ---------- run_day loop ----------

class FakeClock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += timedelta(seconds=s)


class RecordingTrader:
    def __init__(self, fail_at=None):
        self.minutes, self.fail_at = [], fail_at
        self.has_position = False

    def on_minute(self, now, bars):
        self.minutes.append(now)
        if now == self.fail_at:
            raise RuntimeError("boom")


def test_run_day_calls_every_minute_until_close_and_survives_errors(tmp_path):
    clock = FakeClock(datetime.combine(TODAY, time(9, 30, 5), ET))
    log = EventLog(tmp_path / "e.csv")
    tr = RecordingTrader(fail_at=time(11, 0))
    run_day(tr, lambda now: [], clock, clock.sleep, log)
    assert tr.minutes[0] == time(9, 30) and tr.minutes[-1] == time(15, 59)
    assert len(tr.minutes) == 390
    assert [r["event"] for r in csv.DictReader(log.path.open())] == ["error"]


def test_run_day_waits_for_open_when_started_early(tmp_path):
    clock = FakeClock(datetime.combine(TODAY, time(8, 0, 0), ET))
    tr = RecordingTrader()
    run_day(tr, lambda now: [], clock, clock.sleep, EventLog(tmp_path / "e.csv"))
    assert tr.minutes[0] == time(9, 30)


def test_run_day_keeps_trying_to_exit_until_1615(tmp_path):
    clock = FakeClock(datetime.combine(TODAY, time(15, 58, 5), ET))
    tr = RecordingTrader()
    tr.has_position = True
    log = EventLog(tmp_path / "e.csv")
    run_day(tr, lambda now: [], clock, clock.sleep, log)
    assert tr.minutes[-1] == time(16, 14)
    assert [r["event"] for r in csv.DictReader(log.path.open())] == ["position_left_open"]


def test_todays_session_bars_drops_premarket_and_unfinished_bars():
    from qqqbot.bars import Bar
    from qqqbot.live import todays_session_bars
    from tests.factories import et

    pre = Bar(start=et(TODAY, 9, 0), open=1, high=1, low=1, close=1, volume=1)
    day = make_day(TODAY, [100.0, 100.1, 100.2], day_open=100.0)  # 09:30, 09:31, 09:32
    now = datetime.combine(TODAY, time(9, 32, 5), ET)  # 09:32 bar still forming
    assert todays_session_bars([pre] + day, now) == day[:2]


# ---------- safe config reloading ----------

def test_bad_config_edit_keeps_last_good_config_and_logs(tmp_path):
    from qqqbot.config import load_bot_config
    from qqqbot.live import reloading_config

    path = tmp_path / "config.toml"
    path.write_text("contracts = 2\nkill_switch = false\n")
    log = EventLog(tmp_path / "e.csv")
    get = reloading_config(lambda: load_bot_config(path), log)
    assert get().contracts == 2
    path.write_text("contracts = = oops\n")  # user saves a typo mid-trade
    assert get().contracts == 2  # still works
    assert get().contracts == 2
    path.write_text("contracts = 2\nkill_switch = true\n")
    assert get().kill_switch is True
    ev = [r["event"] for r in csv.DictReader(log.path.open())]
    assert ev == ["config_error"]  # logged once per bad stretch, not every minute


def test_opening_range_waits_for_late_bars(env):
    t = make_trader(env, SimBroker())
    bars = trade_day(TODAY, 100.0, [100.0])
    t.on_minute(time(9, 45), bars[:12])  # data lagging: only up to 09:42
    assert "levels_ready" not in names(env)
    t.on_minute(time(9, 46), bars[:16])
    assert names(env).count("levels_ready") == 1


def test_load_history_rejects_short_history():
    with pytest.raises(ValueError, match="not enough history"):
        load_history(lambda s, e: [b for s_ in HISTORY[:5] for b in s_], _calendar(), TODAY)


# ---------- history + whole session ----------

def _fetch(start, end):
    return [b for s in HISTORY for b in s]


def _calendar(closes_today=time(16, 0)):
    cal = {d: time(16, 0) for d in TRADING_DAYS}
    cal[TODAY] = closes_today
    return lambda s, e: cal


def test_load_history():
    h = load_history(_fetch, _calendar(), TODAY)
    assert len(h.sessions) == 20 and len(h.daily) == 6
    assert h.daily[-1].day == HIST_DATES[-1]
    assert TODAY in h.trading_days and h.close_today == time(16, 0)


@pytest.mark.parametrize("cal, expect", [(_calendar(time(13, 0)), "half day"),
                                         (lambda s, e: {}, "closed")])
def test_run_session_skips_half_days_and_holidays(tmp_path, capsys, cal, expect):
    code = run_session(
        broker=SimBroker(), fetch=_fetch, calendar=cal, live_bars=lambda now: [],
        config_loader=lambda: BotConfig(contracts=1), log=EventLog(tmp_path / "e.csv"),
        store=StateStore(tmp_path / "s.json"), clock=lambda: datetime.combine(TODAY, time(9, 0), ET),
        sleep=nosleep, today=TODAY,
    )
    assert code == 0 and expect in capsys.readouterr().out


def test_run_session_end_to_end(tmp_path):
    bars = trade_day(TODAY, 101.0, [101.0])
    clock = FakeClock(datetime.combine(TODAY, time(9, 25), ET))
    b = SimBroker(qqq=101.0)
    log = EventLog(tmp_path / "e.csv", clock=clock)
    code = run_session(
        broker=b, fetch=_fetch, calendar=_calendar(),
        live_bars=lambda now: [x for x in bars if x.end <= now],
        config_loader=lambda: BotConfig(contracts=1), log=log,
        store=StateStore(tmp_path / "s.json"), clock=clock, sleep=clock.sleep, today=TODAY,
    )
    assert code == 0
    rows = list(csv.DictReader(log.path.open()))
    ev = [r["event"] for r in rows]
    assert "position_opened" in ev and "position_closed" in ev and "error" not in ev
    opened = next(r for r in rows if r["event"] == "position_opened")
    assert datetime.fromisoformat(opened["timestamp"]).time() >= time(10, 0)


# ---------- daemon (runs every day inside the container) ----------

from datetime import timezone  # noqa: E402

from qqqbot.live import daemon_loop  # noqa: E402


class RealisticClock:
    """Advances in real elapsed time (UTC), so DST changes behave like reality."""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, s):
        assert s >= 0
        self.now = (self.now.astimezone(timezone.utc) + timedelta(seconds=s)).astimezone(ET)


def _runner(clock, runs, fail_first=0, day_end=time(16, 5)):
    state = {"fails": fail_first}

    def run_one(day):
        runs.append((day, clock().time()))
        if state["fails"]:
            state["fails"] -= 1
            raise RuntimeError("history download failed")
        clock.now = datetime.combine(day, day_end, ET)  # the session takes the day
        return 0

    return run_one


def test_daemon_runs_today_then_each_next_morning(tmp_path):
    clock = RealisticClock(datetime(2026, 11, 30, 8, 0, tzinfo=ET))
    runs = []
    daemon_loop(_runner(clock, runs), clock, clock.sleep, EventLog(tmp_path / "e.csv"), max_runs=3)
    assert [d for d, _ in runs] == [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)]
    assert runs[1][1] == time(9, 0) and runs[2][1] == time(9, 0)


def test_daemon_wakes_at_0900_local_across_dst_change(tmp_path):
    # Clocks spring forward overnight 2026-03-07 -> 03-08 (EST -> EDT).
    clock = RealisticClock(datetime(2026, 3, 6, 9, 0, tzinfo=ET))
    runs = []
    daemon_loop(_runner(clock, runs), clock, clock.sleep, EventLog(tmp_path / "e.csv"), max_runs=4)
    assert [d for d, _ in runs][-2:] == [date(2026, 3, 8), date(2026, 3, 9)]
    assert all(t == time(9, 0) for _, t in runs[1:])


def test_daemon_retries_same_day_after_error(tmp_path):
    clock = RealisticClock(datetime(2026, 11, 30, 9, 0, tzinfo=ET))
    runs = []
    log = EventLog(tmp_path / "e.csv")
    daemon_loop(_runner(clock, runs, fail_first=2), clock, clock.sleep, log, max_runs=3, retry_s=300)
    assert [d for d, _ in runs] == [date(2026, 11, 30)] * 3
    assert [t for _, t in runs] == [time(9, 0), time(9, 5), time(9, 10)]
    assert [r["event"] for r in csv.DictReader(log.path.open())] == ["daemon_error", "daemon_error"]


def test_daemon_gives_up_on_a_day_after_1615(tmp_path):
    clock = RealisticClock(datetime(2026, 11, 30, 16, 20, tzinfo=ET))
    runs = []
    daemon_loop(_runner(clock, runs, fail_first=1), clock, clock.sleep, EventLog(tmp_path / "e.csv"), max_runs=2)
    assert runs[1] == (date(2026, 12, 1), time(9, 0))
