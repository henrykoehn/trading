"""Strategy parameters from the spec. Do not change these values.

Frozen so nothing can modify them at runtime. Interpretation choices for the
spec's open questions are documented in docs/DEFAULTS.md.
"""

from dataclasses import dataclass
from datetime import time


@dataclass(frozen=True)
class StrategyParams:
    or_start: time = time(9, 30)
    or_end: time = time(9, 45)
    noise_lookback_days: int = 20
    noise_multiplier: float = 1.25
    atr_length: int = 5
    entry_start: time = time(10, 0)
    entry_end: time = time(14, 0)  # inclusive (Q2)
    check_interval_min: int = 10
    breakout_atr_mult: float = 0.3
    max_trades_per_day: int = 1
    trail_activation_atr: float = 4.0
    trail_giveback: float = 0.5
    emergency_stop_atr: float = 10.0
    time_exit: time = time(15, 45)


PARAMS = StrategyParams()
