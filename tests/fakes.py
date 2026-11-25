"""A simple simulated paper broker for live-loop tests."""

from qqqbot.broker import OrderState, Quote
from qqqbot.signals import Side


class SimBroker:
    """Fills every limit/market order instantly when `fills` is True.

    Tracks positions so restart reconciliation can be tested.
    """

    def __init__(self, bid=1.20, ask=1.30, fills=True, qqq=101.0):
        self.q = Quote(bid=bid, ask=ask)
        self.fills = fills
        self.qqq = qqq
        self.positions: dict[str, int] = {}
        self.orders: dict[str, OrderState] = {}
        self.calls: list[tuple] = []

    def list_contracts(self, expiry, side, lo, hi):
        strike = round((lo + hi) / 2)
        cp = "C" if side is Side.CALL else "P"
        return [(f"QQQ{expiry:%y%m%d}{cp}{strike * 1000:08d}", float(strike))]

    def quote(self, symbol):
        return self.q

    def _order(self, kind, symbol, qty, price, sign):
        oid = f"o{len(self.orders) + 1}"
        self.calls.append((kind, symbol, qty, price))
        if self.fills:
            self.positions[symbol] = self.positions.get(symbol, 0) + sign * qty
            st = OrderState(id=oid, status="filled", filled_qty=qty, filled_avg_price=price)
        else:
            st = OrderState(id=oid, status="new", filled_qty=0, filled_avg_price=None)
        self.orders[oid] = st
        return oid

    def buy_limit(self, symbol, qty, limit):
        return self._order("buy", symbol, qty, limit, +1)

    def sell_limit(self, symbol, qty, limit):
        return self._order("sell", symbol, qty, limit, -1)

    def sell_market(self, symbol, qty):
        return self._order("market", symbol, qty, self.q.bid, -1)

    def order(self, oid):
        return self.orders[oid]

    def cancel(self, oid):
        st = self.orders[oid]
        if st.status != "filled":
            self.orders[oid] = OrderState(id=oid, status="canceled", filled_qty=st.filled_qty,
                                          filled_avg_price=st.filled_avg_price)
        self.calls.append(("cancel", oid))

    def stock_price(self, symbol):
        return self.qqq

    def position_qty(self, symbol):
        return self.positions.get(symbol, 0)
