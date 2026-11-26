"""Stock orders and positions on the Alpaca PAPER account (for the copycat bot)."""

import math
from dataclasses import dataclass

from alpaca.data.enums import DataFeed
from alpaca.data.requests import StockLatestTradeRequest
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import GetCalendarRequest, MarketOrderRequest

from qqqbot.broker import TERMINAL_STATUSES, _enum_value


@dataclass(frozen=True)
class Account:
    equity: float
    cash: float


@dataclass(frozen=True)
class Holding:
    symbol: str
    qty: float
    market_value: float
    asset_class: str  # "us_equity", "us_option", "crypto"


@dataclass(frozen=True)
class AssetInfo:
    tradable: bool
    fractionable: bool


@dataclass(frozen=True)
class StockOrder:
    id: str
    status: str
    filled_qty: float
    filled_avg_price: float | None

    @property
    def done(self) -> bool:
        return self.status in TERMINAL_STATUSES


class AlpacaStockBroker:
    """Thin adapter over alpaca-py. Built only with paper=True (see from_settings)."""

    def __init__(self, trading, stock_data, stock_feed: str = "iex"):
        self.trading = trading
        self.stock_data = stock_data
        self.stock_feed = stock_feed

    @classmethod
    def from_settings(cls, settings) -> "AlpacaStockBroker":  # pragma: no cover - network
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.trading.client import TradingClient

        if not settings.paper:
            raise RuntimeError("live trading is disabled")
        return cls(TradingClient(settings.api_key, settings.secret_key, paper=True),
                   StockHistoricalDataClient(settings.api_key, settings.secret_key))

    # ----- account -----
    def account(self) -> Account:
        a = self.trading.get_account()
        return Account(equity=float(a.equity), cash=float(a.cash))

    def positions(self) -> list[Holding]:
        return [Holding(p.symbol, float(p.qty), float(p.market_value), _enum_value(p.asset_class))
                for p in self.trading.get_all_positions()]

    def asset(self, symbol: str) -> AssetInfo:
        a = self.trading.get_asset(symbol)
        return AssetInfo(tradable=bool(a.tradable), fractionable=bool(a.fractionable))

    def latest_price(self, symbol: str) -> float:
        req = StockLatestTradeRequest(symbol_or_symbols=symbol, feed=DataFeed(self.stock_feed))
        return float(self.stock_data.get_stock_latest_trade(req)[symbol].price)

    def market_open(self) -> bool:
        return bool(self.trading.get_clock().is_open)

    def trading_days(self, start, end):
        return [r.date for r in self.trading.get_calendar(GetCalendarRequest(start=start, end=end))]

    # ----- orders (market, good for the day) -----
    def _submit(self, symbol, side, notional=None, qty=None) -> str:
        req = MarketOrderRequest(symbol=symbol, side=side, time_in_force=TimeInForce.DAY,
                                 notional=notional, qty=qty)
        return str(self.trading.submit_order(req).id)

    def buy_notional(self, symbol: str, notional: float) -> str:
        return self._submit(symbol, OrderSide.BUY, notional=math.floor(notional * 100) / 100)

    def sell_notional(self, symbol: str, notional: float) -> str:
        return self._submit(symbol, OrderSide.SELL, notional=math.floor(notional * 100) / 100)

    def buy_qty(self, symbol: str, qty: float) -> str:
        return self._submit(symbol, OrderSide.BUY, qty=qty)

    def sell_qty(self, symbol: str, qty: float) -> str:
        return self._submit(symbol, OrderSide.SELL, qty=qty)

    def close_position(self, symbol: str) -> str:
        return str(self.trading.close_position(symbol).id)

    def order(self, order_id: str) -> StockOrder:
        o = self.trading.get_order_by_id(order_id)
        return StockOrder(str(o.id), _enum_value(o.status), float(o.filled_qty or 0),
                          float(o.filled_avg_price) if o.filled_avg_price else None)

    def cancel(self, order_id: str) -> None:
        self.trading.cancel_order_by_id(order_id)
