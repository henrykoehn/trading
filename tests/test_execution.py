import csv
from datetime import date

import pytest

from qqqbot.broker import OrderState, Quote
from qqqbot.eventlog import EventLog
from qqqbot.execution import Fill, choose_contract, enter_position, exit_position, mid_price
from qqqbot.signals import Side


class FakeBroker:
    """Fills a BUY limit if limit >= buy_fill_at, a SELL limit if limit <= sell_fill_at.

    Market sells fill at the bid unless market_fills is False. `partial`
    makes the first matching order fill only that many contracts.
    """

    def __init__(self, bid=1.20, ask=1.30, buy_fill_at=None, sell_fill_at=None,
                 market_fills=True, partial=None, contracts=None):
        self.q = Quote(bid=bid, ask=ask)
        self.buy_fill_at, self.sell_fill_at = buy_fill_at, sell_fill_at
        self.market_fills, self.partial = market_fills, partial
        self.contracts = contracts or {}
        self.orders: dict[str, dict] = {}
        self.calls: list[tuple] = []

    # --- Broker interface ---
    def list_contracts(self, expiry, side, lo, hi):
        self.calls.append(("list", expiry, side, lo, hi))
        return [c for c in self.contracts.get((expiry, side), []) if lo <= c[1] <= hi]

    def quote(self, symbol):
        return self.q

    def _new(self, kind, qty, limit, fills):
        oid = f"o{len(self.orders) + 1}"
        filled = 0
        if fills:
            filled = qty if self.partial is None else min(self.partial, qty)
            self.partial = None
        price = limit if limit is not None else self.q.bid
        self.orders[oid] = dict(kind=kind, qty=qty, limit=limit, filled=filled, price=price, canceled=False)
        self.calls.append((kind, qty, limit))
        return oid

    def buy_limit(self, symbol, qty, limit):
        return self._new("buy", qty, limit, self.buy_fill_at is not None and limit >= self.buy_fill_at)

    def sell_limit(self, symbol, qty, limit):
        return self._new("sell", qty, limit, self.sell_fill_at is not None and limit <= self.sell_fill_at)

    def sell_market(self, symbol, qty):
        return self._new("market", qty, None, self.market_fills)

    def order(self, oid):
        o = self.orders[oid]
        if o["filled"] == o["qty"]:
            status = "filled"
        elif o["canceled"]:
            status = "canceled"
        else:
            status = "partially_filled" if o["filled"] else "new"
        return OrderState(id=oid, status=status, filled_qty=o["filled"],
                          filled_avg_price=o["price"] if o["filled"] else None)

    def cancel(self, oid):
        self.orders[oid]["canceled"] = True
        self.calls.append(("cancel", oid))


@pytest.fixture
def log(tmp_path):
    return EventLog(tmp_path / "events.csv")


def events(log):
    return [r["event"] for r in csv.DictReader(log.path.open())]


def nosleep(_):
    pass


# ---------- mid price ----------

def test_mid_price_rounds_to_cent():
    assert mid_price(Quote(bid=1.20, ask=1.31)) == 1.26  # 1.255 rounds half up


@pytest.mark.parametrize("bid, ask", [(0, 1.0), (1.0, 0), (1.3, 1.2)])
def test_mid_price_rejects_bad_quotes(bid, ask):
    with pytest.raises(ValueError):
        mid_price(Quote(bid=bid, ask=ask))


# ---------- contract choice ----------

DAYS = [date(2026, 11, 25), date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1)]


def test_choose_contract_nearest_strike_nearest_expiry():
    b = FakeBroker(contracts={
        (date(2026, 11, 27), Side.CALL): [("C599", 599.0), ("C600", 600.0), ("C601", 601.0)],
    })
    assert choose_contract(b, Side.CALL, 600.4, date(2026, 11, 25), DAYS) == "C600"


def test_choose_contract_falls_back_to_later_expiry():
    b = FakeBroker(contracts={(date(2026, 11, 30), Side.PUT): [("P600", 600.0)]})
    assert choose_contract(b, Side.PUT, 600.2, date(2026, 11, 25), DAYS) == "P600"
    assert [c[1] for c in b.calls] == [date(2026, 11, 27), date(2026, 11, 30)]


def test_choose_contract_none_available():
    assert choose_contract(FakeBroker(), Side.CALL, 600.0, date(2026, 11, 25), DAYS) is None


# ---------- entry (Q7) ----------

def test_entry_fills_at_mid(log):
    b = FakeBroker(buy_fill_at=1.25)
    fill = enter_position(b, "C600", 2, log, side=Side.CALL, sleep=nosleep)
    assert fill == Fill(qty=2, avg_price=1.25)
    assert b.calls == [("buy", 2, 1.25)]
    assert events(log) == ["buy_submitted", "buy_filled"]


def test_entry_reprices_toward_ask_then_fills(log):
    b = FakeBroker(buy_fill_at=1.30)  # only the ask fills
    fill = enter_position(b, "C600", 1, log, side=Side.CALL, sleep=nosleep)
    assert fill == Fill(qty=1, avg_price=1.30)
    assert [c for c in b.calls if c[0] == "buy"] == [("buy", 1, 1.25), ("buy", 1, 1.28), ("buy", 1, 1.30)]
    assert events(log).count("buy_canceled") == 2


def test_entry_gives_up_after_three_attempts(log):
    b = FakeBroker(buy_fill_at=None)
    assert enter_position(b, "C600", 1, log, side=Side.CALL, sleep=nosleep) is None
    assert sum(c[0] == "buy" for c in b.calls) == 3
    assert sum(c[0] == "cancel" for c in b.calls) == 3
    assert events(log)[-1] == "entry_abandoned"


def test_entry_partial_fill_then_rest(log):
    b = FakeBroker(buy_fill_at=1.25, partial=1)  # first order fills 1 of 3
    fill = enter_position(b, "C600", 3, log, side=Side.CALL, sleep=nosleep)
    assert fill.qty == 3
    assert [c for c in b.calls if c[0] == "buy"] == [("buy", 3, 1.25), ("buy", 2, 1.28)]


def test_entry_waits_and_polls(log):
    slept = []
    b = FakeBroker(buy_fill_at=None)
    enter_position(b, "C600", 1, log, side=Side.CALL, sleep=slept.append, wait_s=60, poll_s=5)
    assert sum(slept) == 3 * 60


# ---------- exit (Q8) ----------

def test_exit_at_mid(log):
    b = FakeBroker(sell_fill_at=1.25)
    assert exit_position(b, "C600", 2, log, side=Side.CALL, reason="time", sleep=nosleep) == Fill(qty=2, avg_price=1.25)
    assert events(log) == ["sell_submitted", "sell_filled"]


def test_exit_crosses_to_bid_then_market(log):
    b = FakeBroker(sell_fill_at=None, market_fills=True)
    fill = exit_position(b, "C600", 1, log, side=Side.CALL, reason="trailing", sleep=nosleep)
    assert fill.qty == 1
    kinds = [c[0] for c in b.calls if c[0] != "cancel"]
    assert kinds == ["sell", "sell", "market"]
    assert [c[2] for c in b.calls if c[0] == "sell"] == [1.25, 1.20]


def test_exit_reports_unfilled(log):
    b = FakeBroker(sell_fill_at=None, market_fills=False)
    fill = exit_position(b, "C600", 1, log, side=Side.CALL, reason="time", sleep=nosleep)
    assert fill.qty == 0
    assert events(log)[-1] == "exit_unfilled"


def test_exit_with_bad_quote_goes_straight_to_market(log):
    b = FakeBroker(bid=0.0, ask=0.05, market_fills=True)  # no bid: mid is meaningless
    fill = exit_position(b, "C600", 1, log, side=Side.CALL, reason="time", sleep=nosleep)
    assert fill.qty == 1
    assert [c[0] for c in b.calls] == ["market"]


def test_entry_with_bad_quote_abandons_without_ordering(log):
    b = FakeBroker(bid=0.0, ask=0.05, buy_fill_at=0.0)
    assert enter_position(b, "C600", 1, log, side=Side.CALL, sleep=nosleep) is None
    assert b.calls == []
    assert events(log) == ["entry_abandoned"]


def test_exit_logs_reason(log):
    exit_position(FakeBroker(sell_fill_at=1.25), "C600", 1, log, side=Side.PUT, reason="emergency_stop", sleep=nosleep)
    rows = list(csv.DictReader(log.path.open()))
    assert rows[0]["reason"].startswith("emergency_stop") and rows[0]["side"] == "put"
