import csv
from datetime import datetime

import pytest

from qqqbot.data import ET
from qqqbot.eventlog import EVENT_FIELDS, EventLog

T0 = datetime(2026, 11, 25, 14, 20, tzinfo=ET)


def test_writes_header_once_and_appends(tmp_path):
    path = tmp_path / "logs" / "events.csv"
    log = EventLog(path, clock=lambda: T0)
    log.log("signal", side="call", qqq_price=600.5)
    EventLog(path, clock=lambda: T0).log("buy_submitted", contract="QQQX", qty=1, limit_price=1.23, order_id="o1")
    rows = list(csv.DictReader(path.open()))
    assert [r["event"] for r in rows] == ["signal", "buy_submitted"]
    assert list(rows[0]) == EVENT_FIELDS
    assert rows[0]["timestamp"] == T0.isoformat()
    assert rows[0]["qqq_price"] == "600.5" and rows[0]["contract"] == ""
    assert rows[1]["order_id"] == "o1"


def test_rejects_unknown_fields(tmp_path):
    with pytest.raises(ValueError, match="bogus"):
        EventLog(tmp_path / "e.csv").log("signal", bogus=1)


def test_default_clock_is_eastern(tmp_path):
    path = tmp_path / "e.csv"
    EventLog(path).log("signal")
    ts = datetime.fromisoformat(next(csv.DictReader(path.open()))["timestamp"])
    assert ts.utcoffset() is not None
