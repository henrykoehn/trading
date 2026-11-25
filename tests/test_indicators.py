from datetime import date, time

import pytest

from qqqbot.bars import Bar, DailyBar
from qqqbot.indicators import (
    atr,
    noise_band,
    noise_sigma,
    opening_range,
    true_range,
    vwap_series,
)
from tests.factories import et, make_day

D = date(2026, 11, 24)


# ---------- Bar ----------

def test_bar_end_is_one_minute_after_start():
    b = Bar(start=et(D, 9, 30), open=1, high=1, low=1, close=1, volume=1)
    assert b.end == et(D, 9, 31)


# ---------- Opening range (09:30-09:45) ----------

def test_opening_range_uses_only_first_15_minutes():
    # 15 bars inside the window, then a huge spike at 09:45 that must be ignored.
    closes = [100 + i * 0.1 for i in range(15)] + [200.0]
    bars = make_day(D, closes, day_open=100.0)
    hi, lo = opening_range(bars)
    assert hi == pytest.approx(101.4)
    assert lo == pytest.approx(100.0)


def test_opening_range_uses_bar_highs_and_lows_not_closes():
    bars = [
        Bar(start=et(D, 9, 30), open=100, high=105, low=95, close=100, volume=1),
        Bar(start=et(D, 9, 31), open=100, high=101, low=99, close=100, volume=1),
    ]
    assert opening_range(bars) == (105, 95)


def test_opening_range_ignores_premarket_bars():
    pre = Bar(start=et(D, 9, 29), open=50, high=500, low=5, close=50, volume=1)
    bars = [pre] + make_day(D, [100, 101], day_open=100)
    assert opening_range(bars) == (101, 100)


def test_opening_range_raises_without_bars_in_window():
    bars = make_day(D, [100, 101], start=time(10, 0))
    with pytest.raises(ValueError):
        opening_range(bars)


# ---------- ATR (5-day, daily bars, simple average) ----------

def test_true_range_takes_largest_of_three_ranges():
    assert true_range(high=10, low=8, prev_close=9) == 2  # high-low
    assert true_range(high=10, low=8, prev_close=13) == 5  # gap down
    assert true_range(high=10, low=8, prev_close=4) == 6  # gap up


def _daily(n: int, rng: float) -> list[DailyBar]:
    return [
        DailyBar(day=date(2026, 11, 1 + i), open=100, high=100 + rng, low=100, close=100)
        for i in range(n)
    ]


def test_atr_is_mean_true_range_of_last_n_days():
    days = _daily(6, 2.0)
    # Make the oldest day wildly different; it must only serve as prev_close.
    days[0] = DailyBar(day=days[0].day, open=100, high=150, low=50, close=100)
    assert atr(days, length=5) == pytest.approx(2.0)


def test_atr_uses_only_most_recent_days():
    days = _daily(10, 1.0) + _daily(5, 3.0)
    assert atr(days, length=5) == pytest.approx(3.0)


def test_atr_requires_length_plus_one_days():
    with pytest.raises(ValueError):
        atr(_daily(5, 1.0), length=5)


# ---------- VWAP (anchored at 09:30) ----------

def test_vwap_is_cumulative_volume_weighted_typical_price():
    bars = [
        Bar(start=et(D, 9, 30), open=10, high=12, low=9, close=12, volume=100),  # tp=11
        Bar(start=et(D, 9, 31), open=12, high=14, low=11, close=11, volume=300),  # tp=12
    ]
    v = vwap_series(bars)
    assert v[0] == pytest.approx(11.0)
    assert v[1] == pytest.approx((11 * 100 + 12 * 300) / 400)


def test_vwap_with_zero_volume_falls_back_to_typical_price():
    bars = [Bar(start=et(D, 9, 30), open=10, high=12, low=9, close=12, volume=0)]
    assert vwap_series(bars) == [pytest.approx(11.0)]


def test_vwap_empty():
    assert vwap_series([]) == []


# ---------- Noise band ----------

def test_noise_sigma_averages_abs_move_per_minute_times_multiplier():
    # Day 1 rises 1% by the first close, day 2 falls 3% -> abs avg 2%.
    d1 = make_day(date(2026, 11, 20), [101.0, 100.0], day_open=100.0)
    d2 = make_day(date(2026, 11, 21), [97.0, 100.0], day_open=100.0)
    sigma = noise_sigma([d1, d2], multiplier=1.25)
    # Keyed by bar END time: bar starting 09:30 closes at 09:31.
    assert sigma[time(9, 31)] == pytest.approx(1.25 * 0.02)
    assert sigma[time(9, 32)] == pytest.approx(0.0)


def test_noise_sigma_measures_from_each_days_own_open():
    d1 = make_day(date(2026, 11, 20), [202.0], day_open=200.0)  # +1%
    d2 = make_day(date(2026, 11, 21), [49.5], day_open=50.0)  # -1%
    assert noise_sigma([d1, d2], multiplier=1.0)[time(9, 31)] == pytest.approx(0.01)


def test_noise_sigma_averages_only_days_that_have_the_minute():
    d1 = make_day(date(2026, 11, 20), [101.0, 102.0], day_open=100.0)
    d2 = make_day(date(2026, 11, 21), [103.0], day_open=100.0)  # missing 09:32
    sigma = noise_sigma([d1, d2], multiplier=1.0)
    assert sigma[time(9, 31)] == pytest.approx(0.02)
    assert sigma[time(9, 32)] == pytest.approx(0.02)


def test_noise_sigma_requires_history():
    with pytest.raises(ValueError):
        noise_sigma([], multiplier=1.25)
    with pytest.raises(ValueError):
        noise_sigma([[]], multiplier=1.25)


def test_noise_band_uses_wider_of_open_and_prior_close():
    upper, lower = noise_band(sigma_t=0.01, today_open=100.0, yesterday_close=102.0)
    assert upper == pytest.approx(102.0 * 1.01)
    assert lower == pytest.approx(100.0 * 0.99)

    upper, lower = noise_band(sigma_t=0.01, today_open=105.0, yesterday_close=102.0)
    assert upper == pytest.approx(105.0 * 1.01)
    assert lower == pytest.approx(102.0 * 0.99)
