import csv
from datetime import date

from qqqbot.cli import main
from tests.factories import history_day, trade_day, days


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


def test_backtest_rejects_end_before_start(capsys):
    code = main(["backtest", "--start", "2026-02-01", "--end", "2026-01-01"], fetch=fake_fetch)
    assert code == 2
