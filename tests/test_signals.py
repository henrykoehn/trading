from datetime import date, time

import pytest

from qqqbot.params import PARAMS
from qqqbot.signals import (
    DayLevels,
    ExitReason,
    PositionState,
    Side,
    check_times,
    entry_signal,
    entry_signal_at,
    evaluate_exit,
    is_check_time,
    position_move,
)
from tests.factories import make_day

D = date(2026, 11, 24)


# ---------- Parameters are the spec's ----------

def test_default_params_match_spec():
    p = PARAMS
    assert (p.or_start, p.or_end) == (time(9, 30), time(9, 45))
    assert p.noise_lookback_days == 20
    assert p.noise_multiplier == 1.25
    assert p.atr_length == 5
    assert (p.entry_start, p.entry_end) == (time(10, 0), time(14, 0))
    assert p.check_interval_min == 10
    assert p.breakout_atr_mult == 0.3
    assert p.max_trades_per_day == 1
    assert p.trail_activation_atr == 4.0
    assert p.trail_giveback == 0.5
    assert p.emergency_stop_atr == 10.0
    assert p.time_exit == time(15, 45)


def test_params_are_immutable():
    with pytest.raises(AttributeError):
        PARAMS.atr_length = 7  # type: ignore[misc]


# ---------- Check schedule (Q2: 10:00..14:00 inclusive) ----------

def test_check_times_are_every_10_minutes_inclusive():
    times = check_times()
    assert len(times) == 25
    assert times[0] == time(10, 0)
    assert times[1] == time(10, 10)
    assert times[-1] == time(14, 0)


@pytest.mark.parametrize(
    "t, expected",
    [
        (time(9, 50), False),
        (time(10, 0), True),
        (time(10, 5), False),
        (time(12, 30), True),
        (time(14, 0), True),
        (time(14, 10), False),
        (time(10, 10, 30), False),
    ],
)
def test_is_check_time(t, expected):
    assert is_check_time(t) is expected


# ---------- Entry rules ----------

BASE = dict(or_high=100.0, or_low=98.0, atr=10.0, upper=101.0, lower=97.0, vwap=99.0)
# Call threshold: 100 + 0.3*10 = 103. Put threshold: 98 - 3 = 95.


def test_call_when_all_three_conditions_true():
    assert entry_signal(close=103.01, **BASE) is Side.CALL


def test_put_when_all_three_conditions_true():
    assert entry_signal(close=94.99, **BASE) is Side.PUT


def test_no_signal_exactly_at_breakout_threshold():
    assert entry_signal(close=103.0, **BASE) is None
    assert entry_signal(close=95.0, **BASE) is None


@pytest.mark.parametrize("override", [{"upper": 104.0}, {"vwap": 104.0}, {"or_high": 101.0}])
def test_no_call_if_any_condition_fails(override):
    assert entry_signal(close=103.5, **{**BASE, **override}) is None


@pytest.mark.parametrize("override", [{"lower": 94.0}, {"vwap": 94.0}, {"or_low": 97.0}])
def test_no_put_if_any_condition_fails(override):
    assert entry_signal(close=94.5, **{**BASE, **override}) is None


def test_no_signal_inside_range():
    assert entry_signal(close=99.5, **BASE) is None


# ---------- Entry at a check time, from the day's bars ----------

def _levels(**kw) -> DayLevels:
    base = dict(
        or_high=100.5,
        or_low=99.5,
        atr=1.0,
        today_open=100.0,
        yesterday_close=100.0,
        sigma={},
    )
    base.update(kw)
    return DayLevels(**base)


def test_entry_signal_at_uses_bar_closing_at_check_time():
    # 09:30..09:59 flat at 100, then the bar 09:59-10:00 closes at 102.
    closes = [100.0] * 29 + [102.0]
    bars = make_day(D, closes, day_open=100.0)
    lv = _levels(sigma={time(10, 0): 0.005})  # upper = 100.5
    assert entry_signal_at(bars, time(10, 0), lv) is Side.CALL


def test_entry_signal_at_ignores_bars_after_check_time():
    closes = [100.0] * 30 + [150.0]  # spike in the 10:00-10:01 bar
    bars = make_day(D, closes, day_open=100.0)
    lv = _levels(sigma={time(10, 0): 0.005})
    assert entry_signal_at(bars, time(10, 0), lv) is None


def test_entry_signal_at_returns_none_off_schedule():
    bars = make_day(D, [100.0] * 29 + [102.0], day_open=100.0)
    lv = _levels(sigma={time(10, 0): 0.005})
    assert entry_signal_at(bars, time(9, 59), lv) is None


def test_entry_signal_at_returns_none_when_bar_missing():
    # Q10 default: missing data -> skip this check.
    bars = make_day(D, [100.0] * 10, day_open=100.0)
    lv = _levels(sigma={time(10, 0): 0.005})
    assert entry_signal_at(bars, time(10, 0), lv) is None


def test_entry_signal_at_returns_none_when_sigma_missing():
    bars = make_day(D, [100.0] * 29 + [102.0], day_open=100.0)
    assert entry_signal_at(bars, time(10, 0), _levels(sigma={})) is None


# ---------- Exits (judged on QQQ closes) ----------

def test_position_move_sign_by_side():
    assert position_move(Side.CALL, entry_price=100, close=103) == 3
    assert position_move(Side.PUT, entry_price=100, close=103) == -3


def test_best_move_tracks_highest_move():
    s = PositionState(side=Side.CALL, entry_price=100.0)
    s, _ = evaluate_exit(s, close=105.0, now=time(11, 0), atr=10.0)
    s, _ = evaluate_exit(s, close=102.0, now=time(11, 1), atr=10.0)
    assert s.best_move == pytest.approx(5.0)


def test_no_trailing_exit_before_activation():
    s = PositionState(side=Side.CALL, entry_price=100.0, best_move=39.0)  # < 4*ATR
    _, reason = evaluate_exit(s, close=101.0, now=time(11, 0), atr=10.0)
    assert reason is None


def test_trailing_exit_after_giving_back_half():
    s = PositionState(side=Side.CALL, entry_price=100.0, best_move=40.0)
    _, reason = evaluate_exit(s, close=120.0, now=time(11, 0), atr=10.0)  # move 20 = 50%
    assert reason is ExitReason.TRAILING


def test_no_trailing_exit_while_holding_more_than_half():
    s = PositionState(side=Side.CALL, entry_price=100.0, best_move=40.0)
    _, reason = evaluate_exit(s, close=120.01, now=time(11, 0), atr=10.0)
    assert reason is None


def test_trailing_exit_for_puts():
    s = PositionState(side=Side.PUT, entry_price=100.0, best_move=40.0)
    _, reason = evaluate_exit(s, close=80.0, now=time(11, 0), atr=10.0)
    assert reason is ExitReason.TRAILING


def test_emergency_stop():
    s = PositionState(side=Side.CALL, entry_price=100.0)
    _, reason = evaluate_exit(s, close=0.0, now=time(11, 0), atr=10.0)  # move -100
    assert reason is ExitReason.EMERGENCY_STOP


def test_no_emergency_stop_just_above_threshold():
    s = PositionState(side=Side.PUT, entry_price=100.0)
    _, reason = evaluate_exit(s, close=199.99, now=time(11, 0), atr=10.0)
    assert reason is None


def test_time_exit_at_1545_regardless_of_pnl():
    s = PositionState(side=Side.CALL, entry_price=100.0)
    _, reason = evaluate_exit(s, close=100.0, now=time(15, 45), atr=10.0)
    assert reason is ExitReason.TIME
    _, reason = evaluate_exit(s, close=100.0, now=time(15, 44), atr=10.0)
    assert reason is None


def test_time_exit_also_after_1545():
    # If a 15:45 check is missed (e.g. restart), still exit.
    s = PositionState(side=Side.CALL, entry_price=100.0)
    _, reason = evaluate_exit(s, close=100.0, now=time(15, 50), atr=10.0)
    assert reason is ExitReason.TIME


def test_emergency_stop_takes_priority_over_time():
    s = PositionState(side=Side.CALL, entry_price=100.0)
    _, reason = evaluate_exit(s, close=0.0, now=time(15, 45), atr=10.0)
    assert reason is ExitReason.EMERGENCY_STOP


def test_evaluate_exit_rejects_non_positive_atr():
    s = PositionState(side=Side.CALL, entry_price=100.0)
    with pytest.raises(ValueError):
        evaluate_exit(s, close=100.0, now=time(11, 0), atr=0.0)
