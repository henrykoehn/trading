from datetime import date, time

import pytest

from qqqbot.bars import Bar, DailyBar
from qqqbot.data import daily_from_session, group_sessions, load_bars_csv, save_bars_csv
from tests.factories import et, make_day

D1, D2 = date(2026, 11, 23), date(2026, 11, 24)


def test_group_sessions_splits_by_date_and_sorts():
    a = make_day(D2, [1, 2])
    b = make_day(D1, [3, 4])
    s = group_sessions(a[::-1] + b)
    assert list(s) == [D1, D2]
    assert [x.close for x in s[D2]] == [1, 2]


def test_group_sessions_drops_extended_hours():
    pre = Bar(start=et(D1, 9, 29), open=1, high=1, low=1, close=1, volume=1)
    post = Bar(start=et(D1, 16, 0), open=1, high=1, low=1, close=1, volume=1)
    last = Bar(start=et(D1, 15, 59), open=1, high=1, low=1, close=1, volume=1)
    s = group_sessions([pre, post, last] + make_day(D1, [5]))
    assert [b.start.time() for b in s[D1]] == [time(9, 30), time(15, 59)]


def test_group_sessions_cuts_after_hours_on_half_days():
    # Regression: Alpaca returns after-hours bars 13:00-16:00 on half days.
    bars = make_day(D1, [100.0] * 390)
    s = group_sessions(bars, closes={D1: time(13, 0)})
    assert s[D1][-1].end.time() == time(13, 0)
    assert len(s[D1]) == 210


def test_group_sessions_drops_dates_not_in_calendar():
    bars = make_day(D1, [1.0, 2.0]) + make_day(D2, [3.0])
    s = group_sessions(bars, closes={D2: time(16, 0)})
    assert list(s) == [D2]


def test_daily_from_session():
    bars = make_day(D1, [101, 99, 100.5], day_open=100)
    assert daily_from_session(bars) == DailyBar(day=D1, open=100, high=101, low=99, close=100.5)


def test_daily_from_empty_session_raises():
    with pytest.raises(ValueError):
        daily_from_session([])


def test_bars_csv_round_trip(tmp_path):
    bars = make_day(D1, [100.25, 100.5], day_open=100.0, volume=1234)
    path = tmp_path / "sub" / "bars.csv"
    save_bars_csv(bars, path)
    assert load_bars_csv(path) == bars
