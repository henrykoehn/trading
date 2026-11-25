"""Price backtest trades with real historical option prices.

Assumptions (see docs/DEFAULTS.md): strike nearest the signal price ($1
strikes), expiry = nearest of the next 1-3 trading days that has data (Q6),
prices are TRADE prices from minute bars (Alpaca history has no bid/ask), so
"limit at mid" is approximated by the traded price plus `slippage` per side.
"""

import csv
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, time
from pathlib import Path

from qqqbot.backtest import Trade
from qqqbot.bars import Bar
from qqqbot.signals import Side

MAX_STALE_MIN = 5
SHARES_PER_CONTRACT = 100

OptionBars = Callable[[str, date], list[Bar]]

OPTION_CSV_FIELDS = [
    "day", "side", "contract", "expiry", "strike", "opt_entry", "opt_exit",
    "qqq_move", "exit_reason", "contracts", "pnl",
]


@dataclass(frozen=True)
class OptionTrade:
    day: date
    side: Side
    contract: str
    expiry: date
    strike: float
    opt_entry: float
    opt_exit: float
    qqq_move: float
    exit_reason: str
    contracts: int
    pnl: float  # dollars, after slippage, all contracts


# ---------- contract selection ----------

def occ_symbol(root: str, expiry: date, side: Side, strike: float) -> str:
    cp = "C" if side is Side.CALL else "P"
    return f"{root}{expiry:%y%m%d}{cp}{round(strike * 1000):08d}"


def pick_strike(price: float, increment: float = 1.0) -> float:
    """Nearest strike; exact halves round up."""
    return math.floor(price / increment + 0.5) * increment


def expiry_candidates(
    day: date, trading_days: Sequence[date], min_days: int = 1, max_days: int = 3
) -> list[date]:
    later = sorted(d for d in trading_days if d > day)
    return later[min_days - 1: max_days]


# ---------- prices ----------

def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def entry_option_price(bars: Sequence[Bar], at: time) -> float | None:
    """Open of the minute starting at `at`, else the latest close <= 5 min old."""
    for b in bars:
        if b.start.time() == at:
            return b.open
    return _recent_close(bars, at)


def exit_option_price(bars: Sequence[Bar], at: time) -> float | None:
    """Close of the bar ending at `at`, else the latest close <= 5 min old."""
    return _recent_close(bars, at)


def _recent_close(bars: Sequence[Bar], at: time) -> float | None:
    done = [b for b in bars if b.end.time() <= at]
    if not done:
        return None
    last = max(done, key=lambda b: b.start)
    if _minutes(at) - _minutes(last.end.time()) > MAX_STALE_MIN:
        return None
    return last.close


# ---------- trades ----------

def price_trades(
    trades: Sequence[Trade],
    trading_days: Sequence[date],
    fetch: OptionBars,
    contracts: int = 1,
    slippage: float = 0.01,
    root: str = "QQQ",
) -> tuple[list[OptionTrade], list[tuple[Trade, str]]]:
    priced: list[OptionTrade] = []
    skipped: list[tuple[Trade, str]] = []
    for t in trades:
        strike = pick_strike(t.signal_close)
        reason = "no_option_data"
        for expiry in expiry_candidates(t.day, trading_days):
            symbol = occ_symbol(root, expiry, t.side, strike)
            bars = fetch(symbol, t.day)
            if not bars:
                continue
            entry = entry_option_price(bars, t.entry_time)
            exit_ = exit_option_price(bars, t.exit_time)
            if entry is None or exit_ is None:
                reason = "no_price"
                continue
            pnl = (exit_ - entry - 2 * slippage) * SHARES_PER_CONTRACT * contracts
            priced.append(OptionTrade(
                day=t.day, side=t.side, contract=symbol, expiry=expiry, strike=strike,
                opt_entry=entry, opt_exit=exit_, qqq_move=t.move,
                exit_reason=t.exit_reason, contracts=contracts, pnl=pnl,
            ))
            break
        else:
            skipped.append((t, reason))
    return priced, skipped


def summarize_options(trades: Sequence[OptionTrade], qqq_trades: int) -> dict:
    n = len(trades)
    pnls = [t.pnl for t in trades]
    total = sum(pnls)
    peak = cum = max_dd = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return {
        "qqq_trades": qqq_trades,
        "option_trades": n,
        "option_win_rate": (sum(p > 0 for p in pnls) / n) if n else 0.0,
        "option_total_pnl": total,
        "option_avg_pnl": total / n if n else 0.0,
        "option_best": max(pnls, default=0.0),
        "option_worst": min(pnls, default=0.0),
        "option_max_drawdown": max_dd,
        "option_avg_premium": (
            sum(t.opt_entry for t in trades) / n * SHARES_PER_CONTRACT if n else 0.0
        ),
    }


def write_option_trades_csv(trades: Sequence[OptionTrade], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(OPTION_CSV_FIELDS)
        for t in trades:
            w.writerow([
                t.day.isoformat(), t.side.value, t.contract, t.expiry.isoformat(), t.strike,
                round(t.opt_entry, 4), round(t.opt_exit, 4), round(t.qqq_move, 4),
                t.exit_reason, t.contracts, round(t.pnl, 2),
            ])
