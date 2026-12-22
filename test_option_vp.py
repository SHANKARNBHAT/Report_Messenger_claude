"""
Checks of option_vp.py on small made-up data, with the answers worked out by hand.

Run: python test_option_vp.py
"""

from datetime import date, datetime

import numpy as np
import plotly.graph_objects as go

import dhan_data as dd
import option_vp as ovp


def bar(day, high, low, volume):
    start = datetime(day.year, day.month, day.day, 9, 15, tzinfo=dd.IST)
    return int(start.timestamp()), low, high, low, high, volume


def test_spans():
    s = ovp.spans(date(2026, 12, 22))  # a Tuesday
    assert s["This week"] == (date(2026, 12, 21), date(2026, 12, 22))
    assert s["Last week"] == (date(2026, 12, 14), date(2026, 12, 20))
    assert s["This month"] == (date(2026, 12, 1), date(2026, 12, 22))
    assert s["Last month"] == (date(2026, 11, 1), date(2026, 11, 30))
    assert ovp.spans(date(2027, 1, 1))["Last month"] == (date(2026, 12, 1), date(2026, 12, 31))


def test_history_reaches_last_months_first_day():
    for month in range(1, 13):
        for day in (28, 30, 31):
            try:
                today = date(2027, month, day)
            except ValueError:
                continue
            assert (today - ovp.spans(today)["Last month"][0]).days <= ovp.DAYS


def test_levels_by_hand():
    # 100-150, so 50 rows of 1: 10 a row everywhere, and 1000 more in the row 120-121.
    p = ovp.one_profile([bar(date(2026, 12, 21), 150, 100, 500), bar(date(2026, 12, 21), 121, 120, 1000)])
    assert len(p["bins"]) == 50 and np.isclose(p["bins"].sum(), 1500)
    assert p["POC"] == 120.5
    # 70% = 1050: the POC's 1010, then one row above and one below (a tie): 1030, again: 1050.
    assert (p["VAH"], p["VAL"]) == (123, 118)


def test_each_period_has_its_own_bars():
    bars = [bar(date(2026, 11, 20), 900, 800, 50), bar(date(2026, 12, 3), 700, 600, 50),
            bar(date(2026, 12, 16), 500, 400, 50), bar(date(2026, 12, 21), 300, 200, 50)]
    found = ovp.profiles(bars, ovp.PERIODS, date(2026, 12, 22))
    span = {k: (round(p["edges"][0]), round(p["edges"][-1])) for k, p in found.items()}
    assert span == {"This week": (200, 300), "Last week": (400, 500), "This month": (200, 700), "Last month": (800, 900)}


def test_no_volume_and_one_price():
    assert ovp.one_profile([]) is None
    assert ovp.one_profile([bar(date(2026, 12, 21), 5, 4, 0)]) is None
    p = ovp.one_profile([bar(date(2026, 12, 21), 5, 5, 10)])
    assert p["VAL"] <= 5 <= p["VAH"]


def test_targets_above_the_price_vah_first():
    found = {"This week": {"VAH": 620, "High": 700}, "This month": {"VAH": 580, "High": 700}, "Last month": {"VAH": 900, "High": 1100}}
    assert list(ovp.targets(found, 600).items()) == [("W VAH", 620), ("LM VAH", 900), ("M High", 700), ("LM High", 1100)]
    assert ovp.targets(found, 1100) == {} and ovp.targets({}, 5) == {}


def test_far_levels_are_not_drawn():
    found = ovp.profiles([bar(date(2026, 12, 3), 2000, 1900, 50), bar(date(2026, 12, 21), 300, 200, 50)],
                         ["This week", "Last month", "This month"], date(2026, 12, 22))
    figure = go.Figure()
    ovp.draw(figure, {"This month": found["This month"]} | {"This week": found["This week"]}, 210, 290)
    assert figure.layout.shapes and all(198 <= s.y0 <= 302 for s in figure.layout.shapes)
    assert all(198 <= y <= 302 for t in figure.data for y in t.y)


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print("ok", name)
