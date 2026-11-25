"""Broker interface and the Alpaca paper-trading implementation."""

from dataclasses import dataclass
from datetime import date
from typing import Protocol

from alpaca.data.enums import DataFeed, OptionsFeed
from alpaca.data.requests import OptionLatestQuoteRequest, StockLatestTradeRequest
from alpaca.trading.enums import AssetStatus, ContractType, OrderSide, TimeInForce
from alpaca.trading.requests import (
    GetCalendarRequest,
    GetOptionContractsRequest,
    LimitOrderRequest,
    MarketOrderRequest,
)

from qqqbot.signals import Side

TERMINAL_STATUSES = {
    "filled", "canceled", "expired", "rejected", "done_for_day", "replaced", "stopped", "suspended",
}


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float


@dataclass(frozen=True)
class OrderState:
    id: str
    status: str
    filled_qty: int
    filled_avg_price: float | None

    @property
    def done(self) -> bool:
        return self.status in TERMINAL_STATUSES


class Broker(Protocol):
    def list_contracts(self, expiry: date, side: Side, strike_low: float, strike_high: float) -> list[tuple[str, float]]: ...
    def quote(self, symbol: str) -> Quote: ...
    def buy_limit(self, symbol: str, qty: int, limit: float) -> str: ...
    def sell_limit(self, symbol: str, qty: int, limit: float) -> str: ...
    def sell_market(self, symbol: str, qty: int) -> str: ...
    def order(self, order_id: str) -> OrderState: ...
    def cancel(self, order_id: str) -> None: ...
    def stock_price(self, symbol: str) -> float: ...
    def position_qty(self, symbol: str) -> int: ...


def _enum_value(v) -> str:
    return str(getattr(v, "value", v))


class AlpacaBroker:
    """Thin adapter over alpaca-py. Built only with paper=True (see from_settings)."""

    def __init__(self, trading, option_data, stock_data, options_feed: str = "indicative",
                 stock_feed: str = "iex", underlying: str = "QQQ"):
        self.trading = trading
        self.option_data = option_data
        self.stock_data = stock_data
        self.options_feed = options_feed
        self.stock_feed = stock_feed
        self.underlying = underlying

    @classmethod
    def from_settings(cls, settings) -> "AlpacaBroker":  # pragma: no cover - network
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.historical.option import OptionHistoricalDataClient
        from alpaca.trading.client import TradingClient

        if not settings.paper:
            raise RuntimeError("live trading is disabled")
        return cls(
            TradingClient(settings.api_key, settings.secret_key, paper=True),
            OptionHistoricalDataClient(settings.api_key, settings.secret_key),
            StockHistoricalDataClient(settings.api_key, settings.secret_key),
        )

    # ----- market data -----
    def list_contracts(self, expiry, side, strike_low, strike_high):
        req = GetOptionContractsRequest(
            underlying_symbols=[self.underlying],
            expiration_date=expiry,
            type=ContractType.CALL if side is Side.CALL else ContractType.PUT,
            strike_price_gte=str(strike_low),
            strike_price_lte=str(strike_high),
            status=AssetStatus.ACTIVE,
        )
        contracts = self.trading.get_option_contracts(req).option_contracts or []
        return [(c.symbol, float(c.strike_price)) for c in contracts if c.tradable]

    def quote(self, symbol):
        req = OptionLatestQuoteRequest(symbol_or_symbols=symbol, feed=OptionsFeed(self.options_feed))
        q = self.option_data.get_option_latest_quote(req)[symbol]
        return Quote(bid=float(q.bid_price), ask=float(q.ask_price))

    def stock_price(self, symbol: str) -> float:
        req = StockLatestTradeRequest(symbol_or_symbols=symbol, feed=DataFeed(self.stock_feed))
        return float(self.stock_data.get_stock_latest_trade(req)[symbol].price)

    # ----- orders -----
    def _submit(self, req) -> str:
        return str(self.trading.submit_order(req).id)

    def buy_limit(self, symbol, qty, limit):
        return self._submit(LimitOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.BUY,
            time_in_force=TimeInForce.DAY, limit_price=round(limit, 2),
        ))

    def sell_limit(self, symbol, qty, limit):
        return self._submit(LimitOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.SELL,
            time_in_force=TimeInForce.DAY, limit_price=round(limit, 2),
        ))

    def sell_market(self, symbol, qty):
        return self._submit(MarketOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY,
        ))

    def order(self, order_id):
        o = self.trading.get_order_by_id(order_id)
        return OrderState(
            id=str(o.id),
            status=_enum_value(o.status),
            filled_qty=int(float(o.filled_qty or 0)),
            filled_avg_price=float(o.filled_avg_price) if o.filled_avg_price else None,
        )

    def cancel(self, order_id):
        self.trading.cancel_order_by_id(order_id)

    def position_qty(self, symbol: str) -> int:
        """Contracts held in `symbol`; 0 when Alpaca reports no position (404)."""
        try:
            p = self.trading.get_open_position(symbol)
        except Exception as e:
            if getattr(e, "status_code", None) == 404:
                return 0
            raise
        return int(float(p.qty))

    # ----- account / calendar -----
    def account_summary(self) -> dict:
        a = self.trading.get_account()
        return {
            "status": _enum_value(a.status),
            "buying_power": float(a.buying_power),
            "account_number": a.account_number,
        }

    def market_open(self) -> bool:
        return bool(self.trading.get_clock().is_open)

    def trading_days(self, start: date, end: date) -> list[date]:
        return [r.date for r in self.trading.get_calendar(GetCalendarRequest(start=start, end=end))]
