"""AlpacaBroker translated to/from alpaca-py objects, using fake clients."""

from datetime import date
from types import SimpleNamespace

import pytest
from alpaca.trading.enums import OrderSide, OrderStatus, TimeInForce

from qqqbot.broker import AlpacaBroker, OrderState, Quote
from qqqbot.signals import Side


class FakeTrading:
    def __init__(self):
        self.submitted, self.canceled, self.contract_reqs = [], [], []
        self.order_obj = SimpleNamespace(
            id="o1", status=OrderStatus.PARTIALLY_FILLED, filled_qty="1", filled_avg_price="1.25"
        )

    def get_option_contracts(self, req):
        self.contract_reqs.append(req)
        return SimpleNamespace(option_contracts=[
            SimpleNamespace(symbol="QQQ261127C00600000", strike_price=600.0, tradable=True),
            SimpleNamespace(symbol="QQQ261127C00601000", strike_price=601.0, tradable=False),
        ])

    def submit_order(self, req):
        self.submitted.append(req)
        return SimpleNamespace(id="o1")

    def get_order_by_id(self, oid):
        return self.order_obj

    def cancel_order_by_id(self, oid):
        self.canceled.append(oid)

    def get_account(self):
        return SimpleNamespace(status="ACTIVE", buying_power="100000", account_number="PA123")

    def get_clock(self):
        return SimpleNamespace(is_open=True)

    def get_calendar(self, req):
        return [SimpleNamespace(date=date(2026, 11, 27))]


class FakeOptionData:
    def get_option_latest_quote(self, req):
        self.req = req
        return {req.symbol_or_symbols: SimpleNamespace(bid_price=1.2, ask_price=1.3)}


class FakeStockData:
    def get_stock_latest_trade(self, req):
        return {"QQQ": SimpleNamespace(price=600.42)}


@pytest.fixture
def parts():
    return FakeTrading(), FakeOptionData(), FakeStockData()


@pytest.fixture
def broker(parts):
    return AlpacaBroker(*parts)


def test_list_contracts_filters_untradable_and_builds_request(broker, parts):
    out = broker.list_contracts(date(2026, 11, 27), Side.CALL, 598, 602)
    assert out == [("QQQ261127C00600000", 600.0)]
    req = parts[0].contract_reqs[0]
    assert req.underlying_symbols == ["QQQ"]
    assert req.expiration_date == date(2026, 11, 27)
    assert str(req.type.value) == "call"
    assert float(req.strike_price_gte) == 598 and float(req.strike_price_lte) == 602


def test_quote(broker, parts):
    assert broker.quote("QQQX") == Quote(bid=1.2, ask=1.3)
    assert str(parts[1].req.feed.value) == "indicative"


def test_buy_limit_request(broker, parts):
    assert broker.buy_limit("QQQX", 2, 1.234) == "o1"
    req = parts[0].submitted[0]
    assert req.symbol == "QQQX" and req.qty == 2
    assert req.side == OrderSide.BUY and req.time_in_force == TimeInForce.DAY
    assert req.limit_price == 1.23


def test_sell_limit_and_market(broker, parts):
    broker.sell_limit("QQQX", 1, 1.2)
    broker.sell_market("QQQX", 1)
    lim, mkt = parts[0].submitted
    assert lim.side == OrderSide.SELL and lim.limit_price == 1.2
    assert mkt.side == OrderSide.SELL and getattr(mkt, "limit_price", None) is None


def test_order_state_conversion(broker):
    assert broker.order("o1") == OrderState(id="o1", status="partially_filled", filled_qty=1, filled_avg_price=1.25)


def test_order_state_without_fill(broker, parts):
    parts[0].order_obj = SimpleNamespace(id="o1", status=OrderStatus.NEW, filled_qty="0", filled_avg_price=None)
    st = broker.order("o1")
    assert st.filled_qty == 0 and st.filled_avg_price is None and not st.done


def test_cancel(broker, parts):
    broker.cancel("o1")
    assert parts[0].canceled == ["o1"]


def test_stock_price_account_clock_calendar(broker):
    assert broker.stock_price("QQQ") == 600.42
    acct = broker.account_summary()
    assert acct["status"] == "ACTIVE" and acct["buying_power"] == 100000.0
    assert broker.market_open() is True
    assert broker.trading_days(date(2026, 11, 26), date(2026, 11, 30)) == [date(2026, 11, 27)]


def test_position_qty(broker, parts):
    parts[0].get_open_position = lambda sym: SimpleNamespace(symbol=sym, qty="3")
    assert broker.position_qty("QQQX") == 3


def test_position_qty_zero_when_no_position(broker, parts):
    class NotFound(Exception):
        status_code = 404

    def raise_404(sym):
        raise NotFound()

    parts[0].get_open_position = raise_404
    assert broker.position_qty("QQQX") == 0


def test_position_qty_other_errors_propagate(broker, parts):
    def boom(sym):
        raise RuntimeError("network")

    parts[0].get_open_position = boom
    with pytest.raises(RuntimeError):
        broker.position_qty("QQQX")


@pytest.mark.parametrize("status, done", [("filled", True), ("canceled", True), ("rejected", True),
                                          ("expired", True), ("new", False), ("partially_filled", False)])
def test_order_state_done(status, done):
    assert OrderState(id="x", status=status, filled_qty=0, filled_avg_price=None).done is done
