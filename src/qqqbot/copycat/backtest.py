"""Replay 13F snapshots over daily closing prices.

Each filing is acted on at the close of the first trading day after it was
filed (no look-ahead), with the same rebalance planner the live bot uses.
Frictionless: no commissions or slippage; fractional shares.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from qqqbot.copycat.holdings import Snapshot
from qqqbot.copycat.rebalance import plan_rebalance

Closes = dict[str, dict[date, float]]


@dataclass(frozen=True)
class Rebalance:
    day: date
    accession: str
    coverage: float        # share of the 13F weight that had a price that day
    missing: list[str]     # tickers with no price that day (skipped)
    orders: int


@dataclass(frozen=True)
class CopycatResult:
    curve: list[tuple[date, float]]
    rebalances: list[Rebalance]
    final_holdings: dict[str, float]   # shares
    final_cash: float


def run_copycat_backtest(snapshots: Sequence[Snapshot], closes: Closes, days: Sequence[date],
                         start_cash: float, invest_fraction: float = 0.98,
                         min_trade: float = 10.0) -> CopycatResult:
    snaps = sorted(snapshots, key=lambda s: (s.filing.filed, s.filing.accession))
    shares: dict[str, float] = {}
    last: dict[str, float] = {}
    cash = float(start_cash)
    applied: str | None = None
    curve: list[tuple[date, float]] = []
    rebalances: list[Rebalance] = []

    for day in days:
        for sym, series in closes.items():
            if day in series:
                last[sym] = series[day]
        public = [s for s in snaps if s.filing.filed < day]
        active = public[-1] if public else None
        if active is not None and active.filing.accession != applied:
            cash, n = _rebalance(active, day, closes, shares, last, cash, invest_fraction, min_trade)
            priced = {s for s in active.weights if day in closes.get(s, {})}
            total = sum(active.weights.values())
            rebalances.append(Rebalance(
                day, active.filing.accession,
                coverage=sum(active.weights[s] for s in priced) / total,
                missing=sorted(set(active.weights) - priced), orders=n))
            applied = active.filing.accession
        curve.append((day, cash + sum(q * last[s] for s, q in shares.items())))

    return CopycatResult(curve, rebalances, dict(shares), cash)


def _rebalance(snap: Snapshot, day: date, closes: Closes, shares: dict[str, float],
               last: dict[str, float], cash: float, invest_fraction: float,
               min_trade: float) -> tuple[float, int]:
    weights = {s: w for s, w in snap.weights.items() if day in closes.get(s, {})}
    if not weights:
        return cash, 0
    values = {s: q * last[s] for s, q in shares.items()}
    equity = cash + sum(values.values())
    orders = plan_rebalance(weights, values, equity, cash, invest_fraction, min_trade)
    for o in orders:
        px = last[o.symbol]
        if o.side == "sell":
            q = shares[o.symbol] if o.close else min(shares[o.symbol], o.notional / px)
            shares[o.symbol] -= q
            cash += q * px
            if o.close or shares[o.symbol] <= 1e-12:
                del shares[o.symbol]
        else:
            shares[o.symbol] = shares.get(o.symbol, 0.0) + o.notional / px
            cash -= o.notional
    return cash, len(orders)


def summarize_curve(curve: Sequence[tuple[date, float]]) -> dict:
    """Total return, CAGR and max drawdown (as positive fractions)."""
    if len(curve) < 2:
        raise ValueError("need at least two points")
    (start, v0), (end, v1) = curve[0], curve[-1]
    peak, max_dd = v0, 0.0
    for _, v in curve:
        peak = max(peak, v)
        max_dd = max(max_dd, (peak - v) / peak)
    days = (end - start).days
    return {
        "start": start, "end": end, "start_value": v0, "end_value": v1,
        "total_return": v1 / v0 - 1,
        "cagr": (v1 / v0) ** (365.25 / days) - 1 if days > 0 else 0.0,
        "max_drawdown": max_dd,
    }
