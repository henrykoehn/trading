"""Copycat bot phase C1: 13F history -> target weights -> rebalance orders (offline)."""

from datetime import date
from pathlib import Path

import pytest

from qqqbot.config import ConfigError
from qqqbot.copycat import edgar13f as e13
from qqqbot.copycat.config import CopycatConfig, load_copycat_config
from qqqbot.copycat.holdings import Filing, all_filings, latest_filed_before, load_snapshot
from qqqbot.copycat.rebalance import PlannedOrder, plan_rebalance

FIX = Path(__file__).parent / "fixtures" / "copycat"
BRK = "0001067983"
Q2_2026 = Filing("0001193125-26-352200", filed=date(2026, 8, 14), period=date(2026, 6, 30))
Q1_2026 = Filing("0001193125-26-226661", filed=date(2026, 5, 15), period=date(2026, 3, 31))


def offline():
    return e13.Fetcher(offline=str(FIX))


class PagedFetcher:
    """Submissions whose `recent` list points at an older page, like SEC's for busy filers."""

    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get_json(self, url, sec=True):
        self.urls.append(url)
        return self.pages[url.rsplit("/", 1)[-1]]


def columns(rows):
    keys = ["form", "accessionNumber", "filingDate", "reportDate"]
    return {k: [r[i] for r in rows] for i, k in enumerate(keys)}


# ------------------------------------------------------------------ filing history

def test_all_filings_are_originals_oldest_first():
    fs = all_filings(offline(), BRK)
    assert [f.accession for f in fs][-2:] == [Q1_2026.accession, Q2_2026.accession]
    assert fs[0] == Filing("0000950123-25-002701", filed=date(2025, 2, 14), period=date(2024, 12, 31))
    assert len(fs) == 7  # the 13F-HR/A amendment and Form 4s are left out
    assert fs[-1] == Q2_2026


def test_all_filings_reads_older_pages_and_drops_duplicates():
    recent = columns([("13F-HR", "acc-new", "2026-08-14", "2026-06-30")])
    older = columns([
        ("13F-HR", "acc-new", "2026-08-14", "2026-06-30"),   # overlap with recent
        ("13F-HR", "acc-old", "2014-05-15", "2014-03-31"),
        ("4", "acc-form4", "2014-05-01", "2014-04-30"),
    ])
    f = PagedFetcher({
        f"CIK{BRK}.json": {"filings": {"recent": recent,
                                       "files": [{"name": f"CIK{BRK}-submissions-001.json"}]}},
        f"CIK{BRK}-submissions-001.json": older,
    })
    fs = all_filings(f, BRK)
    assert [x.accession for x in fs] == ["acc-old", "acc-new"]
    assert f.urls[1] == f"https://data.sec.gov/submissions/CIK{BRK}-submissions-001.json"


@pytest.mark.parametrize("day,expected", [
    (date(2026, 8, 14), Q1_2026),      # filed that day: not acted on until the next day
    (date(2026, 8, 15), Q2_2026),
    (date(2030, 1, 1), Q2_2026),
    (date(2025, 2, 14), None),
])
def test_latest_filed_before(day, expected):
    assert latest_filed_before(all_filings(offline(), BRK), day) == expected


# ------------------------------------------------------------------ quarter -> weights

def snapshot(filing, **kw):
    f = offline()
    return load_snapshot(f, BRK, filing, index=e13.ticker_index(f), min_pct=0.5, **kw)


def test_snapshot_weights_follow_the_13f():
    s = snapshot(Q2_2026)
    assert s.filing == Q2_2026
    assert len(s.weights) == 16
    assert sum(s.weights.values()) == pytest.approx(1.0, abs=1e-12)
    assert max(s.weights, key=s.weights.get) == "AAPL"
    assert s.weights["AAPL"] == pytest.approx(0.2244, abs=1e-4)
    assert s.weights["LLYVK"] == pytest.approx(0.0055, abs=1e-4)  # share class from share_classes.json
    assert "ALLY" not in s.weights                                 # under 0.5% of the 13F
    assert any(x["ticker"] == "ALLY" for x in s.skipped)


def test_snapshot_uses_figi_tickers_for_unmatched_cusips():
    without = snapshot(Q1_2026)
    assert "CB" not in without.weights
    assert any(x["ticker"] is None for x in without.skipped)
    with_figi = snapshot(Q1_2026, figi={"H1467J104": "CB"})
    assert with_figi.weights["CB"] > 0.03


# ------------------------------------------------------------------ rebalance planner

def buy(sym, amt):
    return PlannedOrder(sym, "buy", amt)


def sell(sym, amt, close=False):
    return PlannedOrder(sym, "sell", amt, close)


def test_fresh_account_buys_targets_keeping_a_cash_buffer():
    orders = plan_rebalance({"B": 0.4, "A": 0.6}, {}, equity=10_000, cash=10_000, invest_fraction=0.98)
    assert orders == [buy("A", 5880.00), buy("B", 3920.00)]


def test_sells_come_first_and_dropped_symbols_close_fully():
    orders = plan_rebalance({"A": 0.5, "B": 0.5}, {"A": 3000, "C": 500},
                            equity=10_000, cash=6500, invest_fraction=1.0)
    assert orders == [sell("C", 500, close=True), buy("A", 2000), buy("B", 5000)]


def test_overweight_is_trimmed():
    orders = plan_rebalance({"A": 0.5, "B": 0.5}, {"A": 8000, "B": 1000},
                            equity=10_000, cash=1000, invest_fraction=1.0)
    assert orders == [sell("A", 3000), buy("B", 4000)]


def test_small_differences_are_left_alone():
    orders = plan_rebalance({"A": 0.5, "B": 0.5}, {"A": 4995, "B": 5000},
                            equity=10_000, cash=5, invest_fraction=1.0, min_trade=10)
    assert orders == []


def test_buys_are_scaled_to_the_cash_available():
    assert plan_rebalance({"A": 1.0}, {}, equity=10_000, cash=4000, invest_fraction=1.0) == [buy("A", 4000)]


def test_buys_under_one_dollar_after_scaling_are_dropped():
    orders = plan_rebalance({"A": 0.999, "B": 0.001}, {}, equity=20_000, cash=500, invest_fraction=1.0)
    assert orders == [buy("A", 499.50)]


def test_amounts_round_down_to_cents():
    orders = plan_rebalance({"A": 1, "B": 1, "C": 1}, {}, equity=100, cash=100, invest_fraction=1.0, min_trade=1)
    assert orders == [buy("A", 33.33), buy("B", 33.33), buy("C", 33.33)]


def test_weights_are_normalised():
    a = plan_rebalance({"A": 2, "B": 2}, {}, equity=1000, cash=1000, invest_fraction=1.0)
    assert a == [buy("A", 500), buy("B", 500)]


@pytest.mark.parametrize("kw", [
    {"equity": 0}, {"invest_fraction": 0}, {"invest_fraction": 1.01},
    {"weights": {}}, {"weights": {"A": -0.1, "B": 1.1}},
])
def test_rejects_bad_inputs(kw):
    args = {"weights": {"A": 1.0}, "holdings": {}, "equity": 1000, "cash": 1000, "invest_fraction": 0.98}
    args.update(kw)
    with pytest.raises(ValueError):
        plan_rebalance(**args)


# ------------------------------------------------------------------ copycat.toml

def write(tmp_path, text):
    p = tmp_path / "copycat.toml"
    p.write_text(text)
    return p


def test_config_defaults(tmp_path):
    assert load_copycat_config(write(tmp_path, "")) == CopycatConfig()
    assert CopycatConfig() == CopycatConfig(cik=BRK, invest_fraction=0.98, min_pct=0.5, min_trade=10.0,
                                            kill_switch=False, log_dir=Path("logs"))


def test_config_values(tmp_path):
    cfg = load_copycat_config(write(tmp_path, 'cik = "1336528"\ninvest_fraction = 0.5\nmin_pct = 0\n'
                                              'min_trade = 25\nkill_switch = true\nlog_dir = "cc"\n'))
    assert cfg == CopycatConfig(cik="0001336528", invest_fraction=0.5, min_pct=0.0, min_trade=25.0,
                                kill_switch=True, log_dir=Path("cc"))


def test_repo_copycat_config_is_valid():
    assert load_copycat_config(Path(__file__).parent.parent / "copycat.toml").cik == BRK


@pytest.mark.parametrize("text,match", [
    ("invest_fraction = 0\n", "invest_fraction"),
    ("invest_fraction = 1.5\n", "invest_fraction"),
    ('invest_fraction = "0.5"\n', "invest_fraction"),
    ("min_pct = -1\n", "min_pct"),
    ("min_pct = 100\n", "min_pct"),
    ("min_trade = 0.5\n", "min_trade"),
    ('cik = "berkshire"\n', "cik"),
    ("kill_switch = 1\n", "kill_switch"),
    ("budgte = 5\n", "unknown"),
    ("invest_fraction = \n", "invalid TOML"),
])
def test_config_rejects_bad_values(tmp_path, text, match):
    with pytest.raises(ConfigError, match=match):
        load_copycat_config(write(tmp_path, text))


def test_config_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_copycat_config(tmp_path / "nope.toml")
