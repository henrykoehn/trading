"""Copycat phase C3: live paper rebalancing, state, event log, Alpaca stock adapter."""

import csv
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest

from qqqbot.copycat.broker import Account, AlpacaStockBroker, AssetInfo, Holding, StockOrder
from qqqbot.copycat.config import CopycatConfig
from qqqbot.copycat.holdings import Filing, Snapshot
from qqqbot.copycat.live import (
    COPYCAT_FIELDS,
    CopycatState,
    CopycatStateStore,
    run_check,
    run_copycat_day,
)
from qqqbot.data import ET
from qqqbot.eventlog import EventLog

TODAY = date(2026, 11, 30)
Q2 = Snapshot(Filing("q2", filed=date(2026, 8, 14), period=date(2026, 6, 30)), {"AAA": 0.6, "BBB": 0.4})
Q3 = Snapshot(Filing("q3", filed=date(2026, 11, 14), period=date(2026, 9, 30)), {"BBB": 0.5, "CCC": 0.5})
CFG = CopycatConfig(invest_fraction=1.0, min_trade=1.0)


class FakeStockBroker:
    def __init__(self, cash=10_000.0, prices=None, held=None, fills=True, options=False,
                 not_fractionable=(), not_tradable=(), fail_submit=(), is_open=True, trading=True):
        self.cash = cash
        self.prices = prices or {"AAA": 10.0, "BBB": 20.0, "CCC": 50.0}
        self.held = dict(held or {})
        self.fills, self.options = fills, options
        self.not_fractionable, self.not_tradable = set(not_fractionable), set(not_tradable)
        self.fail_submit = set(fail_submit)
        self.is_open, self.trading = is_open, trading
        self.orders: dict[str, StockOrder] = {}
        self.calls: list[tuple] = []

    # account
    def account(self):
        return Account(equity=self.cash + sum(q * self.prices[s] for s, q in self.held.items()), cash=self.cash)

    def positions(self):
        out = [Holding(s, q, q * self.prices[s], "us_equity") for s, q in sorted(self.held.items())]
        if self.options:
            out.append(Holding("QQQ261130C00500000", 1, 120.0, "us_option"))
        return out

    def asset(self, symbol):
        return AssetInfo(tradable=symbol not in self.not_tradable, fractionable=symbol not in self.not_fractionable)

    def latest_price(self, symbol):
        return self.prices[symbol]

    def market_open(self):
        return self.is_open

    def trading_days(self, start, end):
        return [start] if self.trading else []

    # orders
    def _fill(self, kind, symbol, qty):
        if symbol in self.fail_submit:
            raise RuntimeError("insufficient buying power")
        oid = f"o{len(self.orders) + 1}"
        self.calls.append((kind, symbol, round(qty, 6)))
        px = self.prices[symbol]
        if self.fills:
            self.held[symbol] = self.held.get(symbol, 0.0) + qty
            if abs(self.held[symbol]) < 1e-9:
                del self.held[symbol]
            self.cash -= qty * px
            self.orders[oid] = StockOrder(oid, "filled", abs(qty), px)
        else:
            self.orders[oid] = StockOrder(oid, "new", 0.0, None)
        return oid

    def buy_notional(self, symbol, notional):
        return self._fill("buy_notional", symbol, notional / self.prices[symbol])

    def sell_notional(self, symbol, notional):
        return self._fill("sell_notional", symbol, -notional / self.prices[symbol])

    def buy_qty(self, symbol, qty):
        return self._fill("buy_qty", symbol, qty)

    def sell_qty(self, symbol, qty):
        return self._fill("sell_qty", symbol, -qty)

    def close_position(self, symbol):
        return self._fill("close", symbol, -self.held[symbol])

    def order(self, oid):
        return self.orders[oid]

    def cancel(self, oid):
        self.calls.append(("cancel", oid))
        self.orders[oid] = StockOrder(oid, "canceled", 0.0, None)


@pytest.fixture
def env(tmp_path):
    log = EventLog(tmp_path / "events.csv", clock=lambda: datetime(2026, 11, 30, 10, 0, tzinfo=ET),
                   fields=COPYCAT_FIELDS)
    return SimpleNamespace(log=log, store=CopycatStateStore(tmp_path / "state.json"), path=tmp_path)


def rows(env):
    p = env.path / "events.csv"
    return list(csv.DictReader(p.open())) if p.exists() else []


def events(env):
    return [r["event"] for r in rows(env)]


def check(env, broker, snap=Q2, cfg=CFG, **kw):
    return run_check(TODAY, broker, lambda day: snap, cfg, env.store, env.log, sleep=lambda s: None, **kw)


# ------------------------------------------------------------------ the daily check

def test_first_run_buys_the_targets_and_remembers_the_filing(env):
    b = FakeStockBroker()
    assert check(env, b) == "rebalanced"
    assert b.calls == [("buy_notional", "AAA", 600.0), ("buy_notional", "BBB", 200.0)]
    assert b.held == {"AAA": pytest.approx(600), "BBB": pytest.approx(200)}
    assert env.store.load().applied == "q2"
    assert events(env) == ["new_filing", "order_filled", "order_filled", "rebalance_done"]
    assert rows(env)[0]["accession"] == "q2"


def test_same_filing_again_does_nothing(env):
    b = FakeStockBroker()
    check(env, b)
    b.calls.clear()
    assert check(env, b) == "up_to_date"
    assert b.calls == []


def test_new_filing_sells_first_then_buys_with_the_real_cash(env):
    b = FakeStockBroker(cash=0.0, held={"AAA": 600.0, "BBB": 200.0})   # $6000 + $4000
    assert check(env, b, snap=Q3) == "rebalanced"
    assert [c[0] for c in b.calls] == ["close", "buy_notional", "buy_notional"]
    assert b.calls[0] == ("close", "AAA", -600.0)
    assert b.held["CCC"] * 50 == pytest.approx(5000, abs=0.05)
    assert b.held["BBB"] * 20 == pytest.approx(5000, abs=0.05)
    assert b.cash >= -0.01                                                   # never borrows


def test_refuses_an_account_that_holds_options(env):
    b = FakeStockBroker(options=True)
    assert check(env, b) == "wrong_account"
    assert b.calls == [] and events(env) == ["wrong_account"]


def test_kill_switch_places_nothing_and_retries_later(env):
    b = FakeStockBroker()
    assert check(env, b, cfg=CopycatConfig(kill_switch=True)) == "kill_switch"
    assert b.calls == [] and env.store.load().applied is None
    assert events(env) == ["new_filing", "rebalance_skipped"]


def test_whole_shares_for_stocks_that_cannot_be_bought_in_fractions(env):
    b = FakeStockBroker(not_fractionable={"BBB"}, prices={"AAA": 10.0, "BBB": 30.0})
    check(env, b)
    assert ("buy_qty", "BBB", 133) in b.calls                               # $4000 / $30 = 133.3


def test_untradable_stock_is_dropped_and_its_weight_shared(env):
    b = FakeStockBroker(not_tradable={"BBB"})
    check(env, b)
    assert b.calls == [("buy_notional", "AAA", 1000.0)]
    assert "not_tradable" in events(env)


def test_unfilled_order_is_canceled_and_retried_next_day(env):
    b = FakeStockBroker(fills=False)
    assert check(env, b, fill_timeout=4) == "incomplete"
    assert ("cancel", "o1") in b.calls
    assert env.store.load().applied is None
    assert events(env)[-1] == "rebalance_incomplete"
    b.fills = True
    b.calls.clear()
    assert check(env, b) == "rebalanced"


def test_order_error_is_logged_and_the_rest_continue(env):
    b = FakeStockBroker(fail_submit={"AAA"})
    assert check(env, b) == "incomplete"
    assert ("buy_notional", "BBB", 200.0) in b.calls
    assert "order_error" in events(env)


def test_blocked_stocks_are_not_bought_and_held_ones_left_alone(env):
    b = FakeStockBroker(cash=8000.0, held={"BBB": 100.0})                  # BBB worth $2000
    check(env, b, snap=Q3, blocked=lambda syms: {"BBB": "8-K 1.03 bankruptcy on 2026-11-20"})
    assert all(c[1] != "BBB" for c in b.calls)
    assert b.held["BBB"] == 100.0
    assert b.calls == [("buy_notional", "CCC", 160.0)]                     # $8000 / $50
    assert "buy_blocked" in events(env)


def test_no_filing_yet(env):
    b = FakeStockBroker()
    assert run_check(TODAY, b, lambda day: None, CFG, env.store, env.log, sleep=lambda s: None) == "no_filing"
    assert b.calls == []


# ------------------------------------------------------------------ the trading day around the check

class Clock:
    def __init__(self, t):
        self.now = datetime.combine(TODAY, t, ET)

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now = self.now + timedelta(seconds=seconds)


def day(env, broker, clock):
    seen = []
    run_copycat_day(TODAY, broker, lambda: seen.append(clock()) or "rebalanced", clock, clock.sleep, env.log)
    return seen


def test_waits_until_ten_then_checks(env):
    assert day(env, FakeStockBroker(), Clock(time(9, 0))) == [datetime.combine(TODAY, time(10, 0), ET)]


def test_skips_days_the_market_is_closed(env):
    assert day(env, FakeStockBroker(trading=False), Clock(time(9, 0))) == []
    assert day(env, FakeStockBroker(is_open=False), Clock(time(11, 0))) == []


def test_too_late_in_the_day(env):
    assert day(env, FakeStockBroker(), Clock(time(15, 45))) == []


# ------------------------------------------------------------------ state and log

def test_state_round_trip(tmp_path):
    s = CopycatStateStore(tmp_path / "state.json")
    assert s.load() == CopycatState()
    s.save(CopycatState(applied="q2", applied_on=TODAY))
    assert s.load() == CopycatState(applied="q2", applied_on=TODAY)


def test_corrupt_state_is_an_error(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{nope")
    with pytest.raises(ValueError, match="corrupt"):
        CopycatStateStore(p).load()


def test_event_log_with_custom_fields(tmp_path):
    log = EventLog(tmp_path / "e.csv", fields=["timestamp", "event", "symbol"])
    log.log("x", symbol="AAA")
    with pytest.raises(ValueError):
        log.log("y", contract="nope")
    assert (tmp_path / "e.csv").read_text().splitlines()[0] == "timestamp,event,symbol"


# ------------------------------------------------------------------ Alpaca stock adapter

class FakeTrading:
    def __init__(self):
        self.submitted, self.closed, self.canceled = [], [], []

    def get_account(self):
        return SimpleNamespace(equity="10500.5", cash="250.25", status="ACTIVE")

    def get_all_positions(self):
        return [SimpleNamespace(symbol="AAPL", qty="3.5", market_value="700.0", asset_class="us_equity"),
                SimpleNamespace(symbol="QQQ261130C00500000", qty="1", market_value="120", asset_class="us_option")]

    def get_asset(self, symbol):
        return SimpleNamespace(tradable=True, fractionable=symbol != "BRK.A")

    def submit_order(self, req):
        self.submitted.append(req)
        return SimpleNamespace(id="abc")

    def close_position(self, symbol):
        self.closed.append(symbol)
        return SimpleNamespace(id="cls")

    def get_order_by_id(self, oid):
        return SimpleNamespace(id=oid, status="filled", filled_qty="1.25", filled_avg_price="200.5")

    def cancel_order_by_id(self, oid):
        self.canceled.append(oid)

    def get_clock(self):
        return SimpleNamespace(is_open=True)

    def get_calendar(self, req):
        return [SimpleNamespace(date=TODAY)]


class FakeData:
    def get_stock_latest_trade(self, req):
        return {req.symbol_or_symbols: SimpleNamespace(price=123.45)}


def test_adapter_account_positions_and_assets():
    b = AlpacaStockBroker(FakeTrading(), FakeData())
    assert b.account() == Account(equity=10500.5, cash=250.25)
    assert b.positions() == [Holding("AAPL", 3.5, 700.0, "us_equity"),
                             Holding("QQQ261130C00500000", 1.0, 120.0, "us_option")]
    assert b.asset("BRK.A") == AssetInfo(tradable=True, fractionable=False)
    assert b.latest_price("AAPL") == 123.45
    assert b.market_open() is True and b.trading_days(TODAY, TODAY) == [TODAY]


def test_adapter_orders():
    t = FakeTrading()
    b = AlpacaStockBroker(t, FakeData())
    assert b.buy_notional("AAPL", 600.129) == "abc"
    b.sell_notional("AAPL", 50)
    b.buy_qty("BRK.A", 2)
    b.sell_qty("BRK.A", 1)
    buy, sell, bq, sq = t.submitted
    assert (buy.symbol, float(buy.notional), str(buy.side.value), str(buy.time_in_force.value)) == ("AAPL", 600.12, "buy", "day")
    assert (sell.symbol, float(sell.notional), str(sell.side.value)) == ("AAPL", 50.0, "sell")
    assert (bq.symbol, float(bq.qty), str(bq.side.value)) == ("BRK.A", 2.0, "buy")
    assert (sq.symbol, float(sq.qty), str(sq.side.value)) == ("BRK.A", 1.0, "sell")
    assert b.close_position("AAPL") == "cls" and t.closed == ["AAPL"]
    assert b.order("x") == StockOrder("x", "filled", 1.25, 200.5)
    b.cancel("x")
    assert t.canceled == ["x"]


def test_stock_order_done():
    assert StockOrder("a", "filled", 1, 2).done and not StockOrder("a", "new", 0, None).done


def test_ticker_alpaca_does_not_know_counts_as_not_tradable(env):
    b = FakeStockBroker()
    real = b.asset
    b.asset = lambda s: (_ for _ in ()).throw(RuntimeError("asset not found")) if s == "BBB" else real(s)
    check(env, b)
    assert b.calls == [("buy_notional", "AAA", 1000.0)]
    assert [r["reason"] for r in rows(env) if r["event"] == "not_tradable"] == ["RuntimeError: asset not found"]


def test_nothing_left_to_buy(env):
    b = FakeStockBroker(not_tradable={"AAA", "BBB"})
    assert check(env, b) == "incomplete"
    assert b.calls == [] and events(env)[-1] == "rebalance_skipped"


def test_less_than_one_whole_share_is_skipped_not_failed(env):
    b = FakeStockBroker(cash=100.0, not_fractionable={"BBB"}, prices={"AAA": 10.0, "BBB": 500.0})
    assert check(env, b) == "rebalanced"                                     # $40 of a $500 share
    assert "order_skipped" in events(env)
