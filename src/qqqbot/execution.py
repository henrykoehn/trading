"""Choosing a contract and working entry/exit orders (open questions Q6-Q8).

Entry (Q7): limit at mid, wait; reprice halfway to the ask, wait; at the ask,
wait; then cancel. Unfilled entries return None and must NOT count as the
day's trade. Exit (Q8): limit at mid, wait; limit at the bid, wait; market.
"""

import time as _time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from qqqbot.broker import Broker, OrderState, Quote
from qqqbot.eventlog import EventLog
from qqqbot.options import expiry_candidates, pick_strike
from qqqbot.signals import Side

ENTRY_ATTEMPTS = 3


@dataclass(frozen=True)
class Fill:
    qty: int
    avg_price: float | None


def _cent(x: float) -> float:
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def mid_price(q: Quote) -> float:
    if q.bid <= 0 or q.ask <= 0 or q.ask < q.bid:
        raise ValueError(f"unusable quote: bid={q.bid} ask={q.ask}")
    return _cent((q.bid + q.ask) / 2)


def choose_contract(
    broker: Broker, side: Side, price: float, day: date, trading_days: Sequence[date], width: float = 2.0
) -> str | None:
    """Strike nearest `price` on the nearest 1-3 trading-day expiry that lists one."""
    strike = pick_strike(price)
    for expiry in expiry_candidates(day, trading_days):
        contracts = broker.list_contracts(expiry, side, strike - width, strike + width)
        if contracts:
            return min(contracts, key=lambda c: (abs(c[1] - price), c[1]))[0]
    return None


def _await(broker: Broker, oid: str, wait_s: float, poll_s: float, sleep) -> OrderState:
    waited = 0.0
    while True:
        st = broker.order(oid)
        if st.done or waited >= wait_s:
            return st
        sleep(poll_s)
        waited += poll_s


def _settle(broker: Broker, oid: str, st: OrderState) -> OrderState:
    """Cancel an unfinished order and return its final state (fills may land during cancel)."""
    if st.status == "filled":
        return st
    broker.cancel(oid)
    return broker.order(oid)


def enter_position(
    broker: Broker, symbol: str, qty: int, log: EventLog, side: Side,
    sleep: Callable[[float], None] = _time.sleep, wait_s: float = 60, poll_s: float = 5,
) -> Fill | None:
    filled, cost = 0, 0.0
    why = "no fill after reprices"
    for attempt in range(ENTRY_ATTEMPTS):
        q = broker.quote(symbol)
        try:
            mid = mid_price(q)
        except ValueError as e:
            why = str(e)
            break
        limit = [mid, _cent(mid + (q.ask - mid) / 2), _cent(q.ask)][attempt]
        remaining = qty - filled
        oid = broker.buy_limit(symbol, remaining, limit)
        log.log("buy_submitted", side=side, contract=symbol, qty=remaining, limit_price=limit,
                order_id=oid, reason=f"attempt {attempt + 1}/{ENTRY_ATTEMPTS}")
        st = _await(broker, oid, wait_s, poll_s, sleep)
        if st.status != "filled":
            st = _settle(broker, oid, st)
            log.log("buy_canceled", side=side, contract=symbol, qty=remaining - st.filled_qty,
                    limit_price=limit, order_id=oid)
        if st.filled_qty:
            filled += st.filled_qty
            cost += st.filled_qty * (st.filled_avg_price or limit)
            log.log("buy_filled", side=side, contract=symbol, qty=st.filled_qty,
                    option_price=st.filled_avg_price, order_id=oid)
        if filled >= qty:
            break
    if not filled:
        log.log("entry_abandoned", side=side, contract=symbol, qty=qty, reason=why)
        return None
    return Fill(qty=filled, avg_price=round(cost / filled, 4))


def exit_position(
    broker: Broker, symbol: str, qty: int, log: EventLog, side: Side, reason: str,
    sleep: Callable[[float], None] = _time.sleep, wait_s: float = 30, poll_s: float = 5,
    market_wait_s: float = 60,
) -> Fill:
    sold, proceeds = 0, 0.0
    q = broker.quote(symbol)
    try:
        steps = [("mid", mid_price(q)), ("bid", _cent(q.bid)), ("market", None)]
    except ValueError:
        steps = [("market", None)]  # no usable quote: don't risk a silly limit
    for n, (kind, limit) in enumerate(steps, 1):
        remaining = qty - sold
        if limit is None:
            oid = broker.sell_market(symbol, remaining)
        else:
            oid = broker.sell_limit(symbol, remaining, limit)
        log.log("sell_submitted", side=side, contract=symbol, qty=remaining, limit_price=limit,
                order_id=oid, reason=f"{reason} ({kind}, step {n}/{len(steps)})")
        st = _await(broker, oid, market_wait_s if limit is None else wait_s, poll_s, sleep)
        if st.status != "filled":
            st = _settle(broker, oid, st)
            log.log("sell_canceled", side=side, contract=symbol, qty=remaining - st.filled_qty,
                    limit_price=limit, order_id=oid)
        if st.filled_qty:
            sold += st.filled_qty
            proceeds += st.filled_qty * (st.filled_avg_price or limit or 0.0)
            log.log("sell_filled", side=side, contract=symbol, qty=st.filled_qty,
                    option_price=st.filled_avg_price, order_id=oid, reason=reason)
        if sold >= qty:
            break
    if sold < qty:
        log.log("exit_unfilled", side=side, contract=symbol, qty=qty - sold, reason=reason)
    return Fill(qty=sold, avg_price=round(proceeds / sold, 4) if sold else None)
