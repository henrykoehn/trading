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


class CheckBroker:
    """Minimal broker for paper-check."""

    def __init__(self, is_open=True):
        self.is_open = is_open
        self.calls = []

    def account_summary(self):
        return {"status": "ACTIVE", "buying_power": 100000.0, "account_number": "PA123"}

    def market_open(self):
        return self.is_open

    def stock_price(self, symbol):
        return 600.4

    def trading_days(self, start, end):
        return [date(2026, 11, 25), date(2026, 11, 27), date(2026, 11, 30)]

    def list_contracts(self, expiry, side, lo, hi):
        return [("QQQ261127C00600000", 600.0)] if expiry == date(2026, 11, 27) else []

    def quote(self, symbol):
        from qqqbot.broker import Quote
        return Quote(bid=1.20, ask=1.30)

    def buy_limit(self, symbol, qty, limit):
        self.calls.append(("buy", symbol, qty, limit))
        return "o1"

    def cancel(self, oid):
        self.calls.append(("cancel", oid))

    def order(self, oid):
        from qqqbot.broker import OrderState
        return OrderState(id=oid, status="canceled", filled_qty=0, filled_avg_price=None)


def _cfg(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(f'contracts = 1\nlog_dir = "{tmp_path / "logs"}"\n')
    return p


def test_paper_check_read_only(tmp_path, capsys):
    b = CheckBroker()
    code = main(["paper-check", "--config", str(_cfg(tmp_path))], broker=b, today=date(2026, 11, 25))
    assert code == 0
    out = capsys.readouterr().out
    assert "ACTIVE" in out and "QQQ261127C00600000" in out and "1.25" in out
    assert b.calls == []  # no orders without --test-order


def test_paper_check_test_order_places_and_cancels_penny_bid(tmp_path, capsys):
    b = CheckBroker()
    code = main(["paper-check", "--config", str(_cfg(tmp_path)), "--test-order"],
                broker=b, today=date(2026, 11, 25), sleep=lambda s: None)
    assert code == 0
    assert b.calls == [("buy", "QQQ261127C00600000", 1, 0.01), ("cancel", "o1")]
    rows = list(csv.DictReader((tmp_path / "logs" / "events.csv").open()))
    assert [r["event"] for r in rows] == ["test_order_submitted", "test_order_canceled"]


def test_paper_check_skips_test_order_when_market_closed(tmp_path, capsys):
    b = CheckBroker(is_open=False)
    main(["paper-check", "--config", str(_cfg(tmp_path)), "--test-order"], broker=b, today=date(2026, 11, 25))
    assert b.calls == []
    assert "closed" in capsys.readouterr().out


def test_backtest_rejects_end_before_start(capsys):
    code = main(["backtest", "--start", "2026-02-01", "--end", "2026-01-01"], fetch=fake_fetch)
    assert code == 2
