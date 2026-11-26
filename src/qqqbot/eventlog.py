"""Append-only CSV log of every signal, order, fill and cancel (spec §5)."""

import csv
from collections.abc import Callable
from datetime import datetime
from enum import Enum
from pathlib import Path

from qqqbot.data import ET

EVENT_FIELDS = [
    "timestamp", "event", "side", "contract", "qty", "qqq_price",
    "option_price", "limit_price", "order_id", "reason",
]
_OPTIONAL = set(EVENT_FIELDS[2:])


class EventLog:
    def __init__(self, path: Path | str, clock: Callable[[], datetime] | None = None,
                 fields: list[str] = EVENT_FIELDS):
        self.path = Path(path)
        self.clock = clock or (lambda: datetime.now(ET))
        self.fields = list(fields)
        self._optional = set(self.fields[2:])

    def log(self, event: str, **fields) -> None:
        unknown = sorted(set(fields) - self._optional)
        if unknown:
            raise ValueError(f"unknown event fields: {unknown}")
        row = {"timestamp": self.clock().isoformat(), "event": event}
        for k, v in fields.items():
            row[k] = "" if v is None else (v.value if isinstance(v, Enum) else v)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists() or self.path.stat().st_size == 0
        with self.path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=self.fields)
            if new:
                w.writeheader()
            w.writerow(row)
