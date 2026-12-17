"""
🔥 delivery pop-ups: the latest trading day's 🔥 stocks (nse_daily.hot_days) and the latest week's Weekly 🔥 stocks
(nse_daily.hot_weeks), as small pop-ups in the bottom right corner of the OPTIONS and CASH pages (OPTIONS: the
F&O stocks only; CASH: the tradeable ones, at least nse_daily.MIN_TURNOVER_CR traded that day and MIN_PRICE).
Each one once a visit; a new day or week (NSE's file of the evening) pops up again. 🔥 is a day of unusually high
delivery, not a direction.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import streamlit as st

import nse_daily

SECTIONS = ("OPTIONS", "CASH")
NAMES = 8          # stocks named in a pop-up, the biggest jump over their average first
FRESH_DAYS = 5     # a 🔥 day older than this (calendar days) isn't news any more
# Streamlit shows its pop-ups (st.toast) top right; these move every pop-up of the app to the bottom right.
CSS = """
<style>
[data-testid="stToastContainer"] { top: auto !important; bottom: 1rem !important; right: 1rem !important; }
</style>
"""


def _names(rows: list[tuple[str, float, float]]) -> str:
    rows = sorted(rows, key=lambda r: r[1] / r[2] if r[2] else 0, reverse=True)
    text = "  \n".join(f"**{s}** {p:.0f}% (avg {a:.0f}%)" for s, p, a in rows[:NAMES])
    return text + (f"  \n+{len(rows) - NAMES} more" if len(rows) > NAMES else "")


def _latest(saved: dict[str, dict[str, list]]) -> str | None:
    days = {d for days in saved.values() for d in days}
    return max(days) if days else None


def _tradeable(day: str) -> set[str] | None:
    """The stocks with at least MIN_TURNOVER_CR traded on `day` (or the last trading day before) and a price of
    MIN_PRICE+; None if NSE can't be read (then every stock is named)."""
    for k in range(6):
        d = date.fromisoformat(day) - timedelta(days=k)
        full = nse_daily.bhav_full(d) if d.weekday() < 5 else None
        if full:
            return {s for s, v in full.items()
                    if v[2] >= nse_daily.MIN_TURNOVER_CR * 100 and v[1] >= nse_daily.MIN_PRICE}
    return None


def show(section: str) -> None:
    """The 🔥 pop-ups of the latest day and week, on an OPTIONS or CASH page, once a visit each."""
    if section not in SECTIONS:
        return
    st.html(CSS)
    try:
        hot, weeks = nse_daily.hot_days(), nse_daily.hot_weeks()
    except Exception:  # the pop-ups are extra: the page goes on without them
        return
    fno = None
    if section == "OPTIONS":
        import observation

        fno = observation.fno()
    today = datetime.now(nse_daily.IST).date()
    what = "F&O stocks" if fno else "tradeable stocks"
    day = _latest(hot)
    liquid = None
    if not fno and day:
        try:
            liquid = _tradeable(day)
        except Exception:
            liquid = None
    keep = (lambda s: s in fno) if fno else (lambda s: s in liquid) if liquid else (lambda s: True)
    if day and (today - date.fromisoformat(day)).days <= FRESH_DAYS:
        rows = [(s, v[day][0], v[day][1]) for s, v in hot.items() if day in v and keep(s)]
        seen = f"fire-toast-day-{section}-{day}"
        if rows and not st.session_state.get(seen):
            st.session_state[seen] = True
            st.toast(f"**Delivery 🔥 {date.fromisoformat(day):%a %d %b}: {len(rows)} {what}**  \n{_names(rows)}",
                     icon="🔥", duration="infinite")
    monday = _latest(weeks)
    if monday and (today - date.fromisoformat(monday)).days <= FRESH_DAYS + 7:
        rows = [(s, v[monday][0], v[monday][1]) for s, v in weeks.items() if monday in v and keep(s)]
        as_of = max(v[monday][2] for s, v in weeks.items() if monday in v)
        seen = f"fire-toast-week-{section}-{monday}-{as_of}"
        if rows and not st.session_state.get(seen):
            st.session_state[seen] = True
            st.toast(f"**Weekly delivery 🔥, week of {date.fromisoformat(monday):%d %b}** (to "
                     f"{date.fromisoformat(as_of):%a %d %b}): {len(rows)} {what}  \n{_names(rows)}",
                     icon="🔥", duration="infinite")
