from datetime import date, datetime, time, timezone
from types import SimpleNamespace

import pytest

from qqqbot.alpaca_data import (
    cached_fetch,
    fetch_calendar,
    fetch_minute_bars,
    fetch_option_minute_bars,
    to_bars,
)
from qqqbot.config import ConfigError, load_settings
from tests.factories import make_day


def _ab(ts_utc, c=100.0):
    return SimpleNamespace(timestamp=ts_utc, open=c, high=c + 1, low=c - 1, close=c, volume=10.0)


def test_to_bars_converts_utc_to_eastern_winter_and_summer():
    winter = _ab(datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc))  # EST -5
    summer = _ab(datetime(2026, 7, 6, 13, 30, tzinfo=timezone.utc))  # EDT -4
    bars = to_bars([winter, summer])
    assert bars[0].start.time() == time(9, 30)
    assert bars[1].start.time() == time(9, 30)
    assert bars[0].high == 101.0 and bars[0].volume == 10.0


class FakeClient:
    def __init__(self, items):
        self.items = items
        self.requests = []

    def get_stock_bars(self, req):
        self.requests.append(req)
        return SimpleNamespace(data={"QQQ": self.items})


def test_fetch_minute_bars_requests_qqq_minutes_and_converts():
    client = FakeClient([_ab(datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc))])
    bars = fetch_minute_bars(client, "QQQ", date(2026, 1, 5), date(2026, 1, 6), feed="iex")
    assert len(bars) == 1 and bars[0].start.time() == time(9, 30)
    req = client.requests[0]
    assert req.symbol_or_symbols == "QQQ"
    assert str(req.feed.value).lower() == "iex"


def test_fetch_minute_bars_live_does_not_clip_recent_minutes():
    client = FakeClient([])
    today = datetime.now(timezone.utc).date()
    fetch_minute_bars(client, "QQQ", today, today, feed="iex", clip_recent=False)
    fetch_minute_bars(client, "QQQ", today, today, feed="sip")
    live, hist = client.requests
    assert live.end > hist.end  # historical SIP request is clipped 16 minutes


def test_fetch_minute_bars_handles_no_data():
    client = FakeClient([])
    client.get_stock_bars = lambda req: SimpleNamespace(data={})
    assert fetch_minute_bars(client, "QQQ", date(2026, 1, 5), date(2026, 1, 6)) == []


def test_cached_fetch_only_calls_fetch_once(tmp_path):
    calls = []
    bars = make_day(date(2026, 1, 5), [100.0, 101.0], day_open=100.0)

    def fetch():
        calls.append(1)
        return bars

    path = tmp_path / "cache.csv"
    assert cached_fetch(fetch, path) == bars
    assert cached_fetch(fetch, path) == bars
    assert len(calls) == 1


def test_fetch_option_minute_bars_requests_one_day():
    sym = "QQQ241104C00490000"
    seen = []

    class FakeOptions:
        def get_option_bars(self, req):
            seen.append(req)
            # 2024-11-01 is still EDT (UTC-4): 13:30Z == 09:30 ET.
            return SimpleNamespace(data={sym: [_ab(datetime(2024, 11, 1, 13, 30, tzinfo=timezone.utc), 1.3)]})

    bars = fetch_option_minute_bars(FakeOptions(), sym, date(2024, 11, 1))
    assert bars[0].close == 1.3 and bars[0].start.time() == time(9, 30)
    req = seen[0]
    assert req.symbol_or_symbols == sym
    assert req.start.date() == date(2024, 11, 1) and req.end.date() == date(2024, 11, 2)


def test_fetch_option_minute_bars_missing_contract():
    class FakeOptions:
        def get_option_bars(self, req):
            return SimpleNamespace(data={})

    assert fetch_option_minute_bars(FakeOptions(), "QQQ000000C00000000", date(2024, 11, 1)) == []


def test_fetch_calendar_maps_dates_to_close_times():
    rows = [
        SimpleNamespace(date=date(2025, 11, 26), close=datetime(2025, 11, 26, 16, 0)),
        SimpleNamespace(date=date(2025, 11, 28), close=datetime(2025, 11, 28, 13, 0)),
    ]
    seen = []

    class FakeTrading:
        def get_calendar(self, req):
            seen.append(req)
            return rows

    cal = fetch_calendar(FakeTrading(), date(2025, 11, 26), date(2025, 11, 28))
    assert cal == {date(2025, 11, 26): time(16, 0), date(2025, 11, 28): time(13, 0)}
    assert seen[0].start == date(2025, 11, 26) and seen[0].end == date(2025, 11, 28)


# ---------- config ----------

def test_load_settings_from_env_file(tmp_path, monkeypatch):
    for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER"):
        monkeypatch.delenv(k, raising=False)
    f = tmp_path / ".env"
    f.write_text("ALPACA_API_KEY=fake-key\nALPACA_SECRET_KEY=fake-secret\nALPACA_PAPER=true\n")
    s = load_settings(f)
    assert s.api_key == "fake-key" and s.secret_key == "fake-secret" and s.paper is True


def test_settings_repr_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "fake-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "fake-secret")
    s = load_settings(tmp_path / "missing.env")
    assert "fake-secret" not in repr(s) and "fake-key" not in repr(s)


def test_load_settings_missing_keys_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_SECRET_KEY", raising=False)
    with pytest.raises(ConfigError, match="ALPACA_API_KEY"):
        load_settings(tmp_path / "missing.env")


def test_load_settings_refuses_live_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "fake-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "fake-secret")
    monkeypatch.setenv("ALPACA_PAPER", "false")
    with pytest.raises(ConfigError, match="paper"):
        load_settings(tmp_path / "missing.env")
