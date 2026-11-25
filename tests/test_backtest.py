import csv
from datetime import time

import pytest

from qqqbot.backtest import Trade, run_backtest, simulate_day, summarize, write_trades_csv
from qqqbot.data import daily_from_session, group_sessions
from qqqbot.signals import Side
from tests.factories import days, history_day, make_day, trade_day

# 20 quiet history days -> ATR 0.1, sigma 0.000625, yesterday close 99.95.
HIST_DATES = days(20)
TODAY = days(21)[-1]
HISTORY = [history_day(d) for d in HIST_DATES]
DAILY = [daily_from_session(s) for s in HISTORY]


def sim(today):
    return simulate_day(today, HISTORY, DAILY)


# ---------- single-day simulation ----------

def test_call_entry_fills_at_next_bar_open_and_time_exit():
    t = sim(trade_day(TODAY, signal_close=101.0, after=[101.0]))
    assert t is not None
    assert t.side is Side.CALL
    assert t.signal_time == time(10, 0)
    assert t.signal_close == pytest.approx(101.0)
    assert t.entry_time == time(10, 0)
    assert t.entry_price == pytest.approx(101.0)
    assert t.exit_reason == "time"
    assert t.exit_time == time(15, 45)
    assert t.move == pytest.approx(0.0)
    assert t.atr == pytest.approx(0.1)


def test_put_entry():
    t = sim(trade_day(TODAY, signal_close=99.0, after=[99.0]))
    assert t is not None and t.side is Side.PUT


def test_trailing_exit():
    # entry 101; up to 102 (move 1.0 >= 4*0.1), back to 101.5 (move 0.5 = 50%)
    t = sim(trade_day(TODAY, signal_close=101.0, after=[101.0, 102.0, 101.5]))
    assert t.exit_reason == "trailing"
    assert t.exit_time == time(10, 3)
    assert t.exit_price == pytest.approx(101.5)
    assert t.best_move == pytest.approx(1.0)
    assert t.move == pytest.approx(0.5)


def test_emergency_stop_exit():
    t = sim(trade_day(TODAY, signal_close=101.0, after=[101.0, 99.9]))
    assert t.exit_reason == "emergency_stop"
    assert t.move == pytest.approx(-1.1)


def test_at_most_one_trade_per_day_even_after_early_exit():
    # After the 10:03 trailing exit, price stays at 101.5 which would
    # re-trigger a call at 10:10 if the one-trade limit were not enforced.
    t = sim(trade_day(TODAY, signal_close=101.0, after=[101.0, 102.0, 101.5]))
    assert t.exit_time == time(10, 3)  # single Trade object, not a list


def test_no_trade_on_quiet_day():
    assert sim(trade_day(TODAY, signal_close=100.0, after=[100.0])) is None


def test_no_trade_if_signal_appears_after_1400():
    closes = [100.0] * 300 + [101.0] * 90  # jumps at 14:30
    assert sim(make_day(TODAY, closes, day_open=100.0)) is None


def test_signal_without_next_bar_is_not_filled():
    # Data ends right at the 10:00 signal.
    bars = trade_day(TODAY, signal_close=101.0, after=[])[:30]
    assert sim(bars) is None


def test_open_position_closed_at_end_of_data():
    bars = trade_day(TODAY, signal_close=101.0, after=[101.0])[:100]  # ends 11:10
    t = sim(bars)
    assert t.exit_reason == "end_of_data"
    assert t.exit_time == time(11, 10)


# ---------- multi-day run ----------

def all_sessions(today_bars):
    bars = [b for s in HISTORY for b in s] + today_bars
    return group_sessions(bars)


def test_run_backtest_skips_warmup_and_trades_after():
    res = run_backtest(all_sessions(trade_day(TODAY, 101.0, [101.0])))
    assert len(res.trades) == 1
    assert res.trades[0].day == TODAY
    assert all(res.skipped[d] == "warmup" for d in HIST_DATES)


def test_run_backtest_respects_start_date():
    res = run_backtest(all_sessions(trade_day(TODAY, 101.0, [101.0])), start=TODAY)
    assert HIST_DATES[0] not in res.skipped
    assert len(res.trades) == 1


def test_run_backtest_skips_half_days():
    half = trade_day(TODAY, 101.0, [101.0])[:210]  # 09:30-13:00
    res = run_backtest(all_sessions(half))
    assert res.trades == []
    assert res.skipped[TODAY] == "short_session"


def test_run_backtest_skips_day_missing_open_bar():
    today = trade_day(TODAY, 101.0, [101.0])[1:]
    res = run_backtest(all_sessions(today))
    assert res.skipped[TODAY] == "missing_open"


def test_run_backtest_counts_no_signal_days():
    res = run_backtest(all_sessions(trade_day(TODAY, 100.0, [100.0])))
    assert res.trades == []
    assert res.days_evaluated == 1


# ---------- summary + CSV ----------

def _trade(move, reason="time", side=Side.CALL, best=None):
    return Trade(
        day=TODAY, side=side, signal_time=time(10, 0), signal_close=100.0,
        entry_time=time(10, 0), entry_price=100.0, exit_time=time(15, 45),
        exit_price=100.0 + move, exit_reason=reason, move=move,
        best_move=max(move, 0) if best is None else best, atr=2.0,
    )


def test_summarize():
    s = summarize([_trade(2.0), _trade(-1.0, "emergency_stop", Side.PUT), _trade(1.0, "trailing", best=4.0)], days_evaluated=10)
    assert s["days_evaluated"] == 10
    assert s["trades"] == 3
    assert s["calls"] == 2 and s["puts"] == 1
    assert s["win_rate"] == pytest.approx(2 / 3)
    assert s["total_move"] == pytest.approx(2.0)
    assert s["avg_move"] == pytest.approx(2.0 / 3)
    assert s["exit_reasons"] == {"time": 1, "emergency_stop": 1, "trailing": 1}
    assert s["max_best_move_atr"] == pytest.approx(2.0)


def test_summarize_empty():
    s = summarize([], days_evaluated=5)
    assert s["trades"] == 0 and s["win_rate"] == 0.0 and s["avg_move"] == 0.0


def test_write_trades_csv(tmp_path):
    path = tmp_path / "logs" / "trades.csv"
    write_trades_csv([_trade(2.0)], path)
    rows = list(csv.DictReader(path.open()))
    assert rows[0]["side"] == "call"
    assert rows[0]["entry_time"] == "10:00"
    assert float(rows[0]["move"]) == 2.0
    assert list(rows[0]) == [
        "day", "side", "signal_time", "signal_close", "entry_time", "entry_price",
        "exit_time", "exit_price", "exit_reason", "move", "best_move", "atr",
    ]
