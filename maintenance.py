"""
Maintenance: the things the user has to do by hand to keep the app running, with reminders.

  * Telegram, from the morning Pre open run (.github/workflows/pre_open.yml): each task due within its LEAD days, every
    trading morning until it's due (so a weekend never swallows the only reminder).
  * The Today page: a 🛠️ Maintenance box, orange when a task is due within its lead days.

Add a task to TASKS: monthly ones by day of the month, yearly ones by month-day, one-off ones by date.

    python maintenance.py          # sends the Telegram reminder for what's due (needs TELEGRAM_* in the environment)
"""

from __future__ import annotations

import calendar
import sys
from datetime import date

# name, when ("monthly:<day>", "yearly:MM-DD" or "date:YYYY-MM-DD"), lead days, what to do
TASKS = [
    ("Renew the Dhan Data API subscription", "monthly:21", 3,
     "Renew the DhanHQ Data API plan on Dhan (web.dhan.co → DhanHQ APIs). Without it the option chain, the "
     "auto trader's option prices, the pre-open and the sellers' list stop working."),
    ("Renew the Streamlit app", "yearly:11-30", 14,
     "The user set it for the end of November (check the exact date on share.streamlit.io → your app → Settings, "
     "and tell Claude if it's another day). Renew it there, so reportmessengerclaude.streamlit.app stays up."),
    ("Renew the cron-job.org token of the Pre open job", "date:2027-11-30", 14,
     "GitHub → Settings → Developer settings → Fine-grained tokens: regenerate it (Actions: read and write on "
     "Report_Messenger_Claude), then on cron-job.org open the Pre open job → Advanced → Authorization: "
     "'Bearer <new token>' → Save → Test run (expect 204)."),
    ("Renew the cron-job.org token of the Auto trader and Watchdog jobs", "date:2027-12-22", 14,
     "GitHub → Settings → Developer settings → Fine-grained tokens: regenerate it (Actions: read and write on "
     "Report_Messenger_Claude), then on cron-job.org put 'Bearer <new token>' in the Authorization header of both "
     "the Auto trader and the Watchdog job → Save → Test run each (expect 204)."),
    ("Update the GitHub API version in the cron-job.org jobs", "date:2028-03-10", 30,
     "GitHub retires API version 2022-11-28 on 10 Mar 2028: set X-GitHub-Api-Version to the current version "
     "(docs.github.com → REST API → API versions) in all three cron-job.org jobs, then Test run each."),
]


def next_due(when: str, today: date) -> date | None:
    """The next due date on or after today (None for a one-off date already past)."""
    kind, _, value = when.partition(":")
    if kind == "date":
        d = date.fromisoformat(value)
        return d if d >= today else None
    if kind == "yearly":
        month, day = map(int, value.split("-"))
        for year in (today.year, today.year + 1):
            due = date(year, month, min(day, calendar.monthrange(year, month)[1]))
            if due >= today:
                return due
        return None
    day = int(value)
    year, month = today.year, today.month
    for _ in range(2):
        due = date(year, month, min(day, calendar.monthrange(year, month)[1]))
        if due >= today:
            return due
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def upcoming(today: date | None = None) -> list[dict]:
    """Every task with its next due date and days left, soonest first; "soon" when within its lead days."""
    today = today or date.today()
    rows = []
    for name, when, lead, how in TASKS:
        due = next_due(when, today)
        if due:
            left = (due - today).days
            rows.append({"task": name, "due": due, "days": left, "soon": left <= lead, "how": how})
    return sorted(rows, key=lambda r: r["due"])


def when_text(days: int) -> str:
    return "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"


def remind(today: date | None = None) -> int:
    """Telegram the tasks due soon; how many."""
    soon = [r for r in upcoming(today) if r["soon"]]
    if soon:
        import telegram_alerts as tg
        from html import escape

        tg.send_lines("🛠️ <b>App maintenance due</b>",
                      [f"• <b>{escape(r['task'])}</b> · {when_text(r['days'])} ({r['due']:%a %d %b})\n  {escape(r['how'])}"
                       for r in soon])
    return len(soon)


def show(today: date | None = None) -> None:
    """The Today page's box (Streamlit)."""
    import streamlit as st

    rows = upcoming(today)
    soon = [r for r in rows if r["soon"]]
    with st.expander(f"🛠️ Maintenance{f' · 🟠 {len(soon)} due soon' if soon else ''}", expanded=bool(soon)):
        for r in rows:
            mark = "🟠" if r["soon"] else "⚪"
            st.markdown(f"{mark} **{r['task']}** · {when_text(r['days'])} ({r['due']:%a %d %b %Y})  \n{r['how']}")
        st.caption("Reminders also come on Telegram from the morning run, from a few days before each one. "
                   "Tell Claude to add a task to maintenance.py.")


if __name__ == "__main__":
    import dhan_data

    from datetime import datetime

    n = remind(datetime.now(dhan_data.IST).date())
    print(f"{n} maintenance task(s) due soon")
    sys.exit(0)
