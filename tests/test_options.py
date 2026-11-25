import csv
from datetime import date, time

import pytest

from qqqbot.backtest import Trade
from qqqbot.options import (
    OPTION_CSV_FIELDS,
    entry_option_price,
    exit_option_price,
    expiry_candidates,
    occ_symbol,
    pick_strike,
    price_trades,
    summarize_options,
    write_option_trades_csv,
)
from qqqbot.signals import Side
from tests.factories import make_day

D = date(2024, 11, 1)  # Friday


# ---------- contract selection ----------

def test_occ_symbol():
    assert occ_symbol("QQQ", date(2024, 11, 4), Side.CALL, 490) == "QQQ241104C00490000"
    assert occ_symbol("QQQ", date(2024, 11, 4), Side.PUT, 490.5) == "QQQ241104P00490500"


@pytest.mark.parametrize("price, strike", [(490.35, 490), (490.5, 491), (490.49, 490), (489.9, 490)])
def test_pick_strike_nearest_dollar(price, strike):
    assert pick_strike(price) == strike


TRADING = [date(2026, 11, d) for d in (20, 23, 24, 25, 27, 30)] + [date(2026, 12, 1)]


def test_expiry_candidates_are_next_1_to_3_trading_days():
    assert expiry_candidates(date(2026, 11, 20), TRADING) == [
        date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25),
    ]


def test_expiry_candidates_skip_holidays():
    # Thanksgiving 2026-11-26 is not a trading day.
    assert expiry_candidates(date(2026, 11, 25), TRADING) == [
        date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1),
    ]


def test_expiry_candidates_never_same_day():
    assert date(2026, 11, 20) not in expiry_candidates(date(2026, 11, 20), TRADING)


# ---------- option prices at entry / exit ----------

# Option bars 10:00..10:09 with closes 1.0, 1.1, ... ; opens = previous close.
OPT = make_day(D, [1.0 + i / 10 for i in range(10)], day_open=0.95, start=time(10, 0))


def test_entry_price_is_open_of_entry_minute():
    assert entry_option_price(OPT, time(10, 3)) == pytest.approx(1.2)


def test_entry_price_falls_back_to_recent_close_when_minute_missing():
    bars = [b for b in OPT if b.start.time() != time(10, 3)]
    assert entry_option_price(bars, time(10, 3)) == pytest.approx(1.2)  # 10:02 close


def test_entry_price_none_when_too_stale():
    assert entry_option_price(OPT[:1], time(10, 9)) is None  # last trade 8 min earlier


def test_exit_price_is_close_of_bar_ending_at_exit_time():
    assert exit_option_price(OPT, time(10, 5)) == pytest.approx(1.4)  # bar 10:04-10:05


def test_exit_price_falls_back_to_earlier_bar():
    bars = [b for b in OPT if b.start.time() != time(10, 4)]
    assert exit_option_price(bars, time(10, 5)) == pytest.approx(1.3)


def test_exit_price_none_without_data():
    assert exit_option_price([], time(10, 5)) is None


# ---------- pricing whole trades ----------

def _trade(side=Side.CALL, signal_close=490.3, move=1.0, day=D):
    return Trade(
        day=day, side=side, signal_time=time(10, 0), signal_close=signal_close,
        entry_time=time(10, 0), entry_price=signal_close, exit_time=time(10, 5),
        exit_price=signal_close + move, exit_reason="time", move=move,
        best_move=max(move, 0), atr=7.0,
    )


DAYS = [date(2024, 11, d) for d in (1, 4, 5, 6)]


def test_price_trades_uses_first_expiry_with_data_and_applies_costs():
    calls = []

    def fetch(symbol, day):
        calls.append(symbol)
        return OPT if symbol == "QQQ241105C00490000" else []  # 11-04 has no data

    priced, skipped = price_trades([_trade()], DAYS, fetch, contracts=2, slippage=0.01)
    assert skipped == []
    t = priced[0]
    assert calls == ["QQQ241104C00490000", "QQQ241105C00490000"]
    assert t.contract == "QQQ241105C00490000"
    assert t.expiry == date(2024, 11, 5)
    assert t.opt_entry == pytest.approx(0.95)  # 10:00 bar open
    assert t.opt_exit == pytest.approx(1.4)
    # (1.40 - 0.95 - 2*0.01) * 100 * 2 contracts
    assert t.pnl == pytest.approx(86.0)


def test_price_trades_put_symbol():
    seen = []
    price_trades([_trade(side=Side.PUT)], DAYS, lambda s, d: seen.append(s) or [], contracts=1)
    assert seen[0] == "QQQ241104P00490000"


def test_price_trades_skips_when_no_option_data():
    priced, skipped = price_trades([_trade()], DAYS, lambda s, d: [], contracts=1)
    assert priced == []
    assert skipped[0][1] == "no_option_data"


# ---------- summary + CSV ----------

def _priced(pnls):
    def fetch(symbol, day):
        return OPT

    trades = [_trade() for _ in pnls]
    priced, _ = price_trades(trades, DAYS, fetch, contracts=1, slippage=0.0)
    from dataclasses import replace
    return [replace(p, pnl=v) for p, v in zip(priced, pnls)]


def test_summarize_options():
    s = summarize_options(_priced([100.0, -50.0, -80.0, 200.0]), qqq_trades=5)
    assert s["qqq_trades"] == 5
    assert s["option_trades"] == 4
    assert s["option_win_rate"] == pytest.approx(0.5)
    assert s["option_total_pnl"] == pytest.approx(170.0)
    assert s["option_avg_pnl"] == pytest.approx(42.5)
    assert s["option_best"] == 200.0 and s["option_worst"] == -80.0
    assert s["option_max_drawdown"] == pytest.approx(130.0)  # 100 -> -30


def test_summarize_options_empty():
    s = summarize_options([], qqq_trades=0)
    assert s["option_trades"] == 0 and s["option_total_pnl"] == 0.0 and s["option_max_drawdown"] == 0.0


def test_write_option_trades_csv(tmp_path):
    path = tmp_path / "o.csv"
    write_option_trades_csv(_priced([86.0]), path)
    rows = list(csv.DictReader(path.open()))
    assert list(rows[0]) == OPTION_CSV_FIELDS
    assert rows[0]["contract"] == "QQQ241104C00490000"
    assert float(rows[0]["pnl"]) == 86.0
