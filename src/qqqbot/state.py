"""Crash-safe bot state (logs/state.json) so restarts can recover (Q10)."""

import json
import os
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path


@dataclass
class Position:
    symbol: str
    side: str  # "call" | "put"
    qty: int
    entry_price: float  # QQQ price at fill (Q5)
    best_move: float  # best QQQ move since entry, $/share
    opt_entry: float | None
    opened: date


@dataclass
class BotState:
    day: date
    traded_today: bool = False
    position: Position | None = None


class StateStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def load(self, today: date) -> BotState:
        """Fresh state if no file. On a new day the trade flag resets but any
        open position is kept, so it still gets closed."""
        if not self.path.exists():
            return BotState(day=today)
        try:
            raw = json.loads(self.path.read_text())
        except json.JSONDecodeError as e:
            raise ValueError(f"corrupt state file {self.path}: {e}") from e
        pos = raw.get("position")
        position = None
        if pos:
            position = Position(**{**pos, "opened": date.fromisoformat(pos["opened"])})
        if date.fromisoformat(raw["day"]) != today:
            return BotState(day=today, position=position)
        return BotState(day=today, traded_today=bool(raw.get("traded_today")), position=position)

    def save(self, state: BotState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(state)
        data["day"] = state.day.isoformat()
        if state.position:
            data["position"]["opened"] = state.position.opened.isoformat()
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.path)  # atomic: a crash never leaves half a file
