import json
from datetime import date

import pytest

from qqqbot.state import BotState, Position, StateStore

D1, D2 = date(2026, 11, 24), date(2026, 11, 25)
POS = Position(symbol="QQQX", side="call", qty=2, entry_price=600.5, best_move=1.25,
               opt_entry=7.03, opened=D1)


def test_missing_file_gives_fresh_state(tmp_path):
    s = StateStore(tmp_path / "state.json").load(D1)
    assert s == BotState(day=D1)


def test_round_trip_same_day(tmp_path):
    store = StateStore(tmp_path / "sub" / "state.json")
    store.save(BotState(day=D1, traded_today=True, position=POS))
    assert store.load(D1) == BotState(day=D1, traded_today=True, position=POS)


def test_new_day_resets_trade_flag_but_keeps_position(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(BotState(day=D1, traded_today=True, position=POS))
    s = store.load(D2)
    assert s.day == D2 and s.traded_today is False and s.position == POS


def test_save_is_atomic_json(tmp_path):
    path = tmp_path / "state.json"
    StateStore(path).save(BotState(day=D1, position=POS))
    data = json.loads(path.read_text())
    assert data["position"]["opened"] == "2026-11-24"
    assert not list(tmp_path.glob("*.tmp"))


def test_corrupt_file_raises(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json")
    with pytest.raises(ValueError, match="state"):
        StateStore(path).load(D1)
