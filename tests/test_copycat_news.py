"""Copycat phase C4: daily news digest and the bankruptcy/delisting buy filter."""

import csv
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from qqqbot.copycat import trader_news as tn
from qqqbot.copycat.live import COPYCAT_FIELDS
from qqqbot.copycat.news import NEWS_FIELDS, blocked_by_filings, news_digest
from qqqbot.eventlog import EventLog

FIX = Path(__file__).parent / "fixtures" / "news"
NOW = datetime(2026, 10, 14, tzinfo=timezone.utc)
UA = "Test Person test@example.org"


def fetcher(path=FIX, ua=UA):
    return tn.Fetcher(sec_ua=ua, offline=str(path))


@pytest.fixture
def out(tmp_path):
    log = EventLog(tmp_path / "events.csv", clock=lambda: NOW, fields=COPYCAT_FIELDS)
    return tmp_path, log


def read(path):
    return list(csv.DictReader(path.open())) if path.exists() else []


# ------------------------------------------------------------------ digest

def test_digest_writes_new_items_once(out):
    tmp, log = out
    new = news_digest(fetcher(), ["AAPL", "KO"], tmp / "news.json", tmp / "news.csv", log, NOW, hours=24 * 120)
    rows = read(tmp / "news.csv")
    assert len(rows) == len(new) > 0
    assert list(rows[0]) == NEWS_FIELDS
    assert {r["ticker"] for r in rows} == {"AAPL", "KO"}
    assert {r["kind"] for r in rows} == {"headline", "filing"}
    again = news_digest(fetcher(), ["AAPL", "KO"], tmp / "news.json", tmp / "news.csv", log, NOW, hours=24 * 120)
    assert again == [] and len(read(tmp / "news.csv")) == len(rows)


def test_serious_filings_are_flagged_in_the_event_log(out):
    tmp, log = out
    news_digest(fetcher(), ["AAPL", "KO"], tmp / "news.json", tmp / "news.csv", log, NOW, hours=24 * 120)
    alerts = [r for r in read(tmp / "events.csv") if r["event"] == "news_alert"]
    assert alerts and {r["symbol"] for r in alerts} <= {"AAPL", "KO"}
    assert any("earnings results" in r["reason"] for r in alerts)


def test_without_sec_contact_only_headlines(out):
    tmp, log = out
    news_digest(fetcher(ua=None), ["AAPL"], tmp / "news.json", tmp / "news.csv", log, NOW, hours=24 * 120)
    assert {r["kind"] for r in read(tmp / "news.csv")} == {"headline"}


def test_feed_errors_are_logged_not_raised(out):
    tmp, log = out
    news_digest(fetcher(), ["ZZZZ"], tmp / "news.json", tmp / "news.csv", log, NOW, hours=24 * 120)
    assert "news_error" in [r["event"] for r in read(tmp / "events.csv")]


def test_nothing_to_watch(out):
    tmp, log = out
    assert news_digest(fetcher(), [], tmp / "news.json", tmp / "news.csv", log, NOW) == []


# ------------------------------------------------------------------ buy filter

def feeds_with(tmp_path, item):
    d = tmp_path / "feeds"
    shutil.copytree(FIX, d)
    ko = d / "sec-8-K-0000021344.xml"
    ko.write_text(ko.read_text().replace("items 2.02 and 9.01", f"items {item} and 9.01"))
    return d


@pytest.mark.parametrize("item,word", [("1.03", "bankruptcy"), ("3.01", "delisting")])
def test_recent_bankruptcy_or_delisting_blocks_buys(tmp_path, item, word):
    got = blocked_by_filings(fetcher(feeds_with(tmp_path, item)), ["AAPL", "KO"],
                             datetime(2026, 8, 10, tzinfo=timezone.utc))
    assert list(got) == ["KO"]
    assert word in got["KO"] and "2026-07-28" in got["KO"]


def test_old_filings_do_not_block(tmp_path):
    got = blocked_by_filings(fetcher(feeds_with(tmp_path, "1.03")), ["KO"],
                             datetime(2026, 9, 30, tzinfo=timezone.utc))
    assert got == {}


def test_earnings_8k_does_not_block():
    assert blocked_by_filings(fetcher(), ["AAPL", "KO"], datetime(2026, 8, 10, tzinfo=timezone.utc)) == {}


def test_unreachable_feed_fails_open_and_reports(tmp_path):
    errors = []
    assert blocked_by_filings(fetcher(), ["ZZZZ"], NOW, errors=errors) == {}
    assert errors and "ZZZZ" in errors[0]


def test_stale_cik_cache_is_refreshed_for_a_new_ticker(out):
    tmp, log = out
    (tmp / "news.json").write_text('{"ciks": {"AAPL": "0000320193"}}')
    news_digest(fetcher(), ["KO"], tmp / "news.json", tmp / "news.csv", log, NOW, hours=24 * 120)
    assert "filing" in {r["kind"] for r in read(tmp / "news.csv")}
    assert "news_error" not in [r["event"] for r in read(tmp / "events.csv")]


def test_ticker_list_unreachable_fails_open(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    errors = []
    assert blocked_by_filings(fetcher(empty), ["KO"], NOW, errors=errors) == {}
    assert "ticker list" in errors[0]


def test_missing_8k_feed_fails_open(tmp_path):
    d = tmp_path / "feeds"
    shutil.copytree(FIX, d)
    (d / "sec-8-K-0000021344.xml").unlink()
    errors = []
    assert blocked_by_filings(fetcher(d), ["KO"], NOW, errors=errors) == {}
    assert errors[0].startswith("SEC 8-K for KO")
