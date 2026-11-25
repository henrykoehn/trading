import csv
from datetime import date, time

from qqqbot.cli import main
from tests.factories import days, history_day, make_day, trade_day


def fake_fetch(start: date, end: date):
    hist = [b for d in days(20) for b in history_day(d)]
    return hist + trade_day(days(21)[-1], 101.0, [101.0])


def test_backtest_command_prints_summary_and_writes_csv(tmp_path, capsys):
    out = tmp_path / "trades.csv"
    code = main(
        ["backtest", "--start", "2026-01-01", "--end", "2026-02-01", "--out", str(out)],
        fetch=fake_fetch,
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "trades" in printed and "win_rate" in printed
    rows = list(csv.DictReader(out.open()))
    assert len(rows) == 1 and rows[0]["side"] == "call"


def test_backtest_uses_calendar_to_skip_half_days(tmp_path, capsys):
    # Regression: after-hours bars made half days look like full sessions.
    today = days(21)[-1]
    cal = {d: time(16, 0) for d in days(20)} | {today: time(13, 0)}
    out = tmp_path / "trades.csv"
    code = main(
        ["backtest", "--start", "2026-01-01", "--end", "2026-02-01", "--out", str(out)],
        fetch=fake_fetch,
        calendar=lambda s, e: cal,
    )
    assert code == 0
    assert "short_session" in capsys.readouterr().out
    assert list(csv.DictReader(out.open())) == []


def test_backtest_with_options_prices_trades(tmp_path, capsys):
    today = days(21)[-1]
    cal = {d: time(16, 0) for d in days(30)}
    opt_bars = make_day(today, [2.0] * 400, day_open=2.0)
    seen = []

    def option_bars(symbol, day):
        seen.append(symbol)
        return opt_bars

    out = tmp_path / "trades.csv"
    opt_out = tmp_path / "opt.csv"
    code = main(
        ["backtest", "--start", "2026-01-01", "--end", "2026-02-01", "--out", str(out),
         "--options", "--options-out", str(opt_out), "--contracts", "3"],
        fetch=fake_fetch, calendar=lambda s, e: cal, option_bars=option_bars,
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "option_total_pnl" in printed
    rows = list(csv.DictReader(opt_out.open()))
    assert len(rows) == 1 and rows[0]["contracts"] == "3"
    assert seen[0].startswith("QQQ") and "C00101000" in seen[0]  # strike from 101.0


def test_backtest_rejects_end_before_start(capsys):
    code = main(["backtest", "--start", "2026-02-01", "--end", "2026-01-01"], fetch=fake_fetch)
    assert code == 2
