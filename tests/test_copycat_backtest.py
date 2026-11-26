"""Copycat phase C2: replay 13F snapshots over daily prices; SEC caching; ticker lookup."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from qqqbot.copycat import edgar13f as e13
from qqqbot.copycat.backtest import run_copycat_backtest, summarize_curve
from qqqbot.copycat.holdings import Filing, Snapshot, load_snapshot
from qqqbot.copycat.sources import CachingFetcher, cached_figi

FIX = Path(__file__).parent / "fixtures" / "copycat"
D = [date(2025, 1, 6) + timedelta(days=i) for i in range(6)]  # six "trading days"


def snap(acc, filed, weights):
    return Snapshot(Filing(acc, filed=filed, period=filed), weights)


def closes(**series):
    return {sym: dict(zip(D, prices)) for sym, prices in series.items()}


# ------------------------------------------------------------------ replay engine

def test_cash_until_the_first_filing_is_public():
    res = run_copycat_backtest([snap("q1", D[3], {"A": 1.0})], closes(A=[10] * 6), D, 1000, invest_fraction=1.0)
    assert [v for _, v in res.curve[:4]] == [1000] * 4      # filed on D[3]: not used until D[4]
    assert res.rebalances[0].day == D[4]


def test_holdings_track_prices_after_rebalancing_at_the_close():
    res = run_copycat_backtest([snap("q1", D[0], {"A": 0.5, "B": 0.5})],
                               closes(A=[10, 10, 20, 20, 20, 20], B=[5, 5, 5, 5, 10, 10]),
                               D, 1000, invest_fraction=1.0)
    values = [round(v, 2) for _, v in res.curve]
    # bought on D[1] at the close: 50 A, 100 B
    assert values == [1000, 1000, 1500, 1500, 2000, 2000]
    assert res.rebalances[0].coverage == pytest.approx(1.0)


def test_new_filing_sells_dropped_stock_and_buys_new_one():
    res = run_copycat_backtest([snap("q1", D[0], {"A": 1.0}), snap("q2", D[2], {"B": 1.0})],
                               closes(A=[10, 10, 10, 20, 20, 20], B=[5] * 6), D, 1000, invest_fraction=1.0)
    assert [r.accession for r in res.rebalances] == ["q1", "q2"]
    # A bought D[1] at 10 (100 sh), sold D[3] at 20 -> 2000 into B at 5 (400 sh)
    assert res.curve[-1][1] == pytest.approx(2000)
    assert res.final_holdings == {"B": pytest.approx(400)}


def test_stock_without_a_price_is_skipped_and_coverage_reported():
    px = closes(A=[10] * 6)
    res = run_copycat_backtest([snap("q1", D[0], {"A": 0.75, "GONE": 0.25})], px, D, 1000, invest_fraction=1.0)
    r = res.rebalances[0]
    assert r.coverage == pytest.approx(0.75)
    assert r.missing == ["GONE"]
    assert res.final_holdings == {"A": pytest.approx(100)}   # all money into what can be bought


def test_held_stock_that_stops_trading_keeps_its_last_price_and_is_sold_later():
    px = closes(A=[10, 10, 12, 12, 12, 12], B=[5] * 6)
    for d in D[3:]:
        del px["A"][d]                                     # delisted after D[2]
    res = run_copycat_backtest([snap("q1", D[0], {"A": 1.0}), snap("q2", D[3], {"B": 1.0})],
                               px, D, 1000, invest_fraction=1.0)
    assert res.curve[3][1] == pytest.approx(1200)
    assert res.final_holdings == {"B": pytest.approx(240)}   # sold at last price 12


def test_cash_buffer_is_kept():
    res = run_copycat_backtest([snap("q1", D[0], {"A": 1.0})], closes(A=[10] * 6), D, 1000, invest_fraction=0.9)
    assert res.final_holdings == {"A": pytest.approx(90)}
    assert res.final_cash == pytest.approx(100)


def test_summarize_curve():
    curve = [(date(2024, 1, 1), 100.0), (date(2024, 6, 1), 120.0), (date(2024, 9, 1), 90.0),
             (date(2025, 1, 1), 130.0)]
    s = summarize_curve(curve)
    assert s["total_return"] == pytest.approx(0.30)
    assert s["max_drawdown"] == pytest.approx(0.25)
    assert s["cagr"] == pytest.approx(1.30 ** (365.25 / 366) - 1)
    assert s["start"] == date(2024, 1, 1) and s["end"] == date(2025, 1, 1)


def test_summarize_needs_two_points():
    with pytest.raises(ValueError):
        summarize_curve([(date(2024, 1, 1), 100.0)])


# ------------------------------------------------------------------ ticker lookup for unmatched CUSIPs

def test_snapshot_asks_the_resolver_only_for_unmatched_stocks():
    f = e13.Fetcher(offline=str(FIX))
    asked = []

    def resolver(cusips):
        asked.append(sorted(cusips))
        return {"H1467J104": "CB"}

    s = load_snapshot(f, "1067983", Filing("0001193125-26-226661", date(2026, 5, 15), date(2026, 3, 31)),
                      index=e13.ticker_index(f), min_pct=0.5, resolver=resolver)
    assert asked == [["H1467J104"]]
    assert s.weights["CB"] > 0.03


def test_cached_figi_saves_answers_and_reuses_them(tmp_path):
    path = tmp_path / "figi.json"
    resolve = cached_figi(e13.Fetcher(offline=str(FIX)), path)
    assert resolve(["650111107", "47233W109"]) == {"650111107": "NYT", "47233W109": "JEF"}
    assert json.loads(path.read_text()) == {"650111107": "NYT", "47233W109": "JEF"}

    class NoNetwork:
        offline = None

        def post_json(self, *a, **k):
            raise AssertionError("should come from the cache")

    assert cached_figi(NoNetwork(), path)(["47233W109"]) == {"47233W109": "JEF"}


def test_cached_figi_remembers_misses(tmp_path):
    path = tmp_path / "figi.json"
    calls = []

    class Figi:
        offline = None

        def post_json(self, url, jobs, headers=None):
            calls.append(len(jobs))
            return [{"warning": "No identifier found."} for _ in jobs]

    resolve = cached_figi(Figi(), path)
    assert resolve(["000000000"]) == {}
    assert resolve(["000000000"]) == {}
    assert calls == [1]


# ------------------------------------------------------------------ SEC download cache

class CountingFetcher(CachingFetcher):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.opened = []

    def _open(self, req, url):
        self.opened.append(url)
        return b'{"n": %d}' % len(self.opened)


def test_archive_files_are_downloaded_once(tmp_path):
    f = CountingFetcher(ua="Test Person test@example.org", cache_dir=tmp_path, pause=0)
    url = "https://www.sec.gov/Archives/edgar/data/1067983/000119312526352200/index.json"
    assert f.get_json(url) == {"n": 1}
    assert f.get_json(url) == {"n": 1}
    assert CountingFetcher(ua="x y@z.org", cache_dir=tmp_path, pause=0).get_json(url) == {"n": 1}


def test_filing_lists_are_always_fresh(tmp_path):
    f = CountingFetcher(ua="Test Person test@example.org", cache_dir=tmp_path, pause=0)
    url = "https://data.sec.gov/submissions/CIK0001067983.json"
    assert f.get_json(url) == {"n": 1}
    assert f.get_json(url) == {"n": 2}


def test_cache_still_requires_a_user_agent(tmp_path):
    with pytest.raises(e13.EdgarError, match="User-Agent"):
        CachingFetcher(ua=None, cache_dir=tmp_path).get("https://www.sec.gov/Archives/x/y/z.xml")


# ------------------------------------------------------------------ Alpaca daily closes, SEC contact

from datetime import datetime, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from qqqbot.alpaca_data import fetch_daily_closes  # noqa: E402
from qqqbot.config import ConfigError  # noqa: E402
from qqqbot.copycat.config import load_sec_user_agent  # noqa: E402


def _day_bar(y, m, d, close):  # Alpaca stamps daily bars at midnight New York time
    return SimpleNamespace(timestamp=datetime(y, m, d, 5, 0, tzinfo=timezone.utc), close=close)


class DailyClient:
    def __init__(self, data, bad=()):
        self.data, self.bad, self.requests = data, set(bad), []

    def get_stock_bars(self, req):
        syms = list(req.symbol_or_symbols)
        self.requests.append(syms)
        if self.bad & set(syms):
            raise ValueError("invalid symbol")
        return SimpleNamespace(data={s: self.data[s] for s in syms if s in self.data})


def test_fetch_daily_closes_in_chunks_with_adjusted_prices():
    client = DailyClient({"A": [_day_bar(2025, 1, 6, 10.0), _day_bar(2025, 1, 7, 11.0)],
                          "B": [_day_bar(2025, 1, 6, 5.0)]})
    got = fetch_daily_closes(client, ["A", "B", "C"], date(2025, 1, 6), date(2025, 1, 7), chunk=2)
    assert got == {"A": {date(2025, 1, 6): 10.0, date(2025, 1, 7): 11.0}, "B": {date(2025, 1, 6): 5.0}}
    assert client.requests == [["A", "B"], ["C"]]


def test_fetch_daily_closes_skips_symbols_alpaca_rejects():
    client = DailyClient({"A": [_day_bar(2025, 1, 6, 10.0)]}, bad={"BAD"})
    got = fetch_daily_closes(client, ["A", "BAD"], date(2025, 1, 6), date(2025, 1, 6))
    assert got == {"A": {date(2025, 1, 6): 10.0}}
    assert client.requests == [["A", "BAD"], ["A"], ["BAD"]]


def test_daily_request_uses_split_and_dividend_adjusted_sip_bars():
    seen = []

    class C:
        def get_stock_bars(self, req):
            seen.append(req)
            return SimpleNamespace(data={})

    fetch_daily_closes(C(), ["A"], date(2025, 1, 6), date(2025, 1, 7))
    req = seen[0]
    assert str(req.adjustment.value) == "all" and str(req.feed.value) == "sip"
    assert str(req.timeframe) in ("1Day", "1D")


def test_sec_user_agent_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    env = tmp_path / ".env"
    env.write_text('SEC_USER_AGENT="Pat Example pat@example.org"\n')
    assert load_sec_user_agent(env) == "Pat Example pat@example.org"
    monkeypatch.setenv("SEC_USER_AGENT", "Env Wins env@example.org")
    assert load_sec_user_agent(env) == "Env Wins env@example.org"


@pytest.mark.parametrize("line", ["", 'SEC_USER_AGENT="no email here"\n', 'SEC_USER_AGENT="Me you@example.com"\n'])
def test_sec_user_agent_missing_or_placeholder(tmp_path, monkeypatch, line):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    env = tmp_path / ".env"
    env.write_text(line)
    with pytest.raises(ConfigError, match="SEC_USER_AGENT"):
        load_sec_user_agent(env)
