"""Turn target weights and current holdings into dollar-amount orders."""

import math
from dataclasses import dataclass

MIN_NOTIONAL = 1.0  # Alpaca's smallest dollar-amount order


@dataclass(frozen=True)
class PlannedOrder:
    symbol: str
    side: str            # "buy" or "sell"
    notional: float      # dollars
    close: bool = False  # sell the whole position (the stock left the 13F)


def _cents(x: float) -> float:
    return math.floor(x * 100 + 1e-6) / 100


def plan_rebalance(weights: dict[str, float], holdings: dict[str, float], equity: float, cash: float,
                   invest_fraction: float = 0.98, min_trade: float = 10.0) -> list[PlannedOrder]:
    """Orders that move `holdings` (symbol -> market value) to `weights`.

    Targets are `weights` x equity x invest_fraction. Sells come first (they
    raise the cash); stocks no longer in `weights` are closed in full;
    differences under `min_trade` dollars are left alone; buys are scaled down
    if they would need more than the cash available after the sells."""
    if equity <= 0:
        raise ValueError(f"equity must be positive, got {equity}")
    if not 0 < invest_fraction <= 1:
        raise ValueError(f"invest_fraction must be in (0, 1], got {invest_fraction}")
    if not weights or any(w < 0 for w in weights.values()) or sum(weights.values()) <= 0:
        raise ValueError(f"weights must be non-negative and not all zero, got {weights}")
    total = sum(weights.values())
    capital = equity * invest_fraction

    sells: list[PlannedOrder] = []
    buys: list[tuple[str, float]] = []
    for sym in sorted(set(holdings) | set(weights)):
        held = holdings.get(sym, 0.0)
        if sym not in weights:
            if held > 0:
                sells.append(PlannedOrder(sym, "sell", _cents(held), close=True))
            continue
        delta = capital * weights[sym] / total - held
        if delta <= -min_trade:
            sells.append(PlannedOrder(sym, "sell", _cents(-delta)))
        elif delta >= min_trade:
            buys.append((sym, delta))

    available = max(0.0, cash + sum(s.notional for s in sells))
    wanted = sum(d for _, d in buys)
    scale = min(1.0, available / wanted) if wanted else 1.0
    planned = [PlannedOrder(sym, "buy", _cents(d * scale)) for sym, d in buys]
    return sells + [o for o in planned if o.notional >= MIN_NOTIONAL]
