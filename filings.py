"""
Two kinds of NSE filings that show big investors at work, kept day by day:

  5% stake filings (SEBI takeover rules, Reg 29): an investor crossing 5% of a company, or a 5%+ holder (promoters
  included) changing by 2% or more, filed within 2 working days. Who, bought or sold, how many shares, the % held
  after, how (open market, preferential...).
      stakes/YYYY-MM.json   {application no.: [filed, symbol, company, who, promoter, type, mode, shares bought,
                                               shares sold, % bought, % sold, % after, traded on, regulation, file]}
  Analyst / institutional investor meetings (listing rules, Reg 30): the company's schedule of meetings, filed
  before them. The funds are named only in the attached letter: read from its text where the text has them (a
  table in an image can't be read), best effort.
      meets/YYYY-MM.json    {letter URL: [filed, symbol, company, NSE's line, meeting day or "", [names]]}

Saved on the auto-trader-data branch by the Pre open workflow every trading morning (`python filings.py data`),
from NSE's public filings pages. Not a direction call: who is buying, selling or meeting, not where the price goes.
"""

from __future__ import annotations

import io
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

STAKES, MEETS = "stakes", "meets"
STAKE_MARKS = f"{STAKES}/marks.json"  # {symbol: {trade day: [[who, promoter 0/1, change %, % after, type, how, filed]]}}
FIRST = {STAKES: date(2025, 12, 1), MEETS: date(2026, 11, 18)}  # how far back the first run goes
REFETCH_DAYS = 3  # the days before the last saved one fetched again (late filings)
MAX_LETTERS = 200  # meeting letters read in one run, at most
API = "https://www.nseindia.com/api/"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36", "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
MEET_CATEGORY = "Analysts/Institutional Investor Meet/Con. Call Updates"
NOT_A_MEETING = ("transcript", "recording", "audio", "video", "presentation", "outcome")  # same category, after the fact


def _get(url: str, params: dict | None = None, timeout: int = 90) -> requests.Response:
    for attempt in range(3):
        try:
            reply = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            reply.raise_for_status()
            return reply
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(5)
    raise AssertionError


def months(start: date, end: date) -> list[tuple[date, date]]:
    """[start, end] cut at month ends."""
    out, d = [], start
    while d <= end:
        last = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        out.append((d, min(last, end)))
        d = last + timedelta(days=1)
    return out


def _num(v) -> float:
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return 0.0


def _filed(text: str) -> str:
    """NSE's "17-Dec-2026 18:56" (or with seconds) as "2026-12-17 18:56"."""
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M"):
        try:
            return datetime.strptime(text.strip(), fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
    return ""


# --- Reading names and dates out of a meeting letter ---------------------------------------------------------------

MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
         r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b")  # a whole month word, so Marshall isn't March
NAME_WORDS = re.compile(r"\b(capital|fund|funds|asset|assets|investments?|partners|advisors?|advisory|securities|"
                        r"management|insurance|mutual|amc|llp|ventures|holdings|research|equit(?:y|ies)|wealth|pms|"
                        r"family office|bank|broking|financial|global|associates|alpha|value|growth|limited|ltd|pte|"
                        r"inc|llc|plc|sa|ag|gmbh|lp)\b", re.I)
SKIP = re.compile(r"(\bbse\b|\bnse\b|isin|stock code|representatives|sr\.? ?no|series equity|exchange|phiroze|dalal|"
                  r"bandra|plaza|regulation|sebi|listing|secretary|compliance|registered|e-?mail|website|cin\b|scrip|"
                  r"symbol|dear|sir|madam|subject|sub:|pursuant|kindly|request|thank|yours|faithfully|on behalf|"
                  r"towers|floor|road|tel|phone|fax|www\.|the company|our company|this is|please|note|changes|exigenc|"
                  r"schedule|intimation|disclosure|information)", re.I)
DATE_TEXT = re.compile(r"(\d{1,2}(st|nd|rd|th)?[\s\-./]+" + MONTH + r"[\s\-.,/]+\d{2,4}|" + MONTH +
                       r"\s+\d{1,2}(st|nd|rd|th)?,?\s+\d{4}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|"
                       r"\d{1,2}[:.]\d{2}\s*(a\.?m\.?|p\.?m\.?|hrs)?|(mon|tues|wednes|thurs|fri|satur|sun)day)", re.I)
NOISE = re.compile(r"\b(virtual|physical|one[- ]on[- ]one|one[- ]to[- ]one|1x1|1:1|group|meeting|meet|call|"
                   r"conference|video|in[- ]person|onsite|tele|zoom|teams|mumbai|delhi|bengaluru|bangalore|singapore|"
                   r"london|hong kong|new york|ist|am|pm|to|and|online|offline|investors?|analysts?|institutional|"
                   + MONTH + r")\b", re.I)
GENERIC = {"capital", "fund", "funds", "asset", "assets", "investment", "investments", "partners", "advisors",
           "advisor", "advisory", "securities", "management", "insurance", "mutual", "amc", "llp", "ventures",
           "holdings", "research", "equity", "equities", "wealth", "pms", "family", "office", "bank", "markets",
           "global", "associates", "limited", "ltd", "pte", "inc", "llc", "plc", "sa", "ag", "gmbh", "lp", "private",
           "pvt", "company", "co", "india", "the", "of", "and", "on", "at", "by", "for", "with", "series", "domestic",
           "foreign", "various", "other", "others", "broking", "financial"}


NOT_A_NAME = re.compile(r"(officer|director|chairman|\bceo\b|\bcfo\b|head of|name of|date|type of|venue|nature of|"
                        r"interaction|including|we wish|wish to|following|below|mentioned|entities|particulars|"
                        r"\bmode\b|location|broking house|organi[sz]ed by|hosted by|sr\.|s\. ?no|participants?|"
                        r"time|place|details|thereunder|amendments|as under|management team)", re.I)


def good_name(name: str) -> bool:
    """Not a table heading, a job title or a piece of a sentence: a name, short enough to be one."""
    return len(name) <= 70 and len(name.split()) <= 9 and not NOT_A_NAME.search(name)


def letter_names(text: str, company: str) -> list[str]:
    """The investors' names in a meeting letter's text, as well as they can be read (a table in an image can't)."""
    out: list[str] = []
    own = set(re.findall(r"[a-z]+", company.lower())) - {"limited", "ltd", "india", "of", "the", "and"}
    for line in text.splitlines():
        s = line.strip()
        if len(s) < 4 or sum(c.isascii() for c in s) < 0.95 * len(s) or SKIP.search(s) or not NAME_WORDS.search(s):
            continue
        s = DATE_TEXT.sub(" ", s)
        s = re.sub(r"\b((19|20)\d{2}|\d{1,2}(st|nd|rd|th)?)\b", " ", s)
        s = NOISE.sub(" ", s)
        s = re.sub(r"\(\s*\)", "", re.sub(r"[^\w&().,'/ -]", " ", s))
        s = re.sub(r"^(\s*(on|at|by|with|and|\d+[.)]?)\s+)+", "", re.sub(r"\s+", " ", s), flags=re.I)
        s = re.sub(r"(\s+(on|at|by|with|and))+$", "", s.strip(" -,./"), flags=re.I).strip(" -,./")
        words = re.findall(r"[a-z]+", s.lower())
        if len(s) < 4 or not NAME_WORDS.search(s) or not any(len(w) >= 3 and w not in GENERIC for w in words):
            continue
        if own and len(set(words) & own) >= max(1, len(own) // 2):  # the company itself
            continue
        if good_name(s) and s.lower() not in (o.lower() for o in out):
            out.append(s)
    return out[:25]


def letter_dates(text: str) -> list[date]:
    """Every date written in the letter (December 22, 2026 / 22nd December, 2026 / 22.12.2026 / 22-Dec-26...)."""
    out = []
    for m in re.finditer(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-./,]+(" + MONTH + r")[\s\-.,/]+(\d{2,4})|(" + MONTH +
                         r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})|\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b",
                         text, re.I):
        g = m.groups()
        try:
            if g[0]:
                d, mo, y = int(g[0]), datetime.strptime(g[1][:3].title(), "%b").month, int(g[2])
            elif g[3]:
                d, mo, y = int(g[4]), datetime.strptime(g[3][:3].title(), "%b").month, int(g[5])
            else:
                d, mo, y = int(g[6]), int(g[7]), int(g[8])
            out.append(date(y + 2000 if y < 100 else y, mo, d))
        except (ValueError, TypeError):
            continue
    return out


def read_letter(url: str, company: str, filed: date) -> tuple[str, list[str]]:
    """(the meeting day: the first date in the letter from the filing day on, within 60 days, or "", the names)."""
    from pypdf import PdfReader

    try:
        reply = _get(url, timeout=60)
        text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(reply.content)).pages[:6])
    except Exception:  # a letter that can't be read: the meeting is still listed
        return "", []
    days = sorted(d for d in letter_dates(text) if filed <= d <= filed + timedelta(days=60))
    return (days[0].isoformat() if days else ""), letter_names(text, company)


# --- Collecting (the Pre open workflow) ------------------------------------------------------------------------------

def fetch_stakes(start: date, end: date) -> dict[str, list]:
    data = _get(API + "corporate-sast-reg29", {"index": "equities", "from_date": f"{start:%d-%m-%Y}",
                                                "to_date": f"{end:%d-%m-%Y}"}).json().get("data") or []
    out = {}
    for r in data:
        filed = _filed(r.get("timestamp") or "")
        if not filed or not r.get("symbol"):
            continue
        out[str(r.get("application_no") or f"{r['symbol']}-{filed}-{r.get('acquirerName')}")] = [
            filed, r["symbol"], r.get("company") or "", " ".join((r.get("acquirerName") or "").split()),
            (r.get("promoterType") or "").upper() == "Y", r.get("acqSaleType") or "", r.get("acquisitionMode") or "",
            _num(r.get("noOfShareAcq")), _num(r.get("noOfShareSale")), _num(r.get("totAcqShare")),
            _num(r.get("totSaleShare")), _num(r.get("totAftShare")), r.get("acquirerDate") or "",
            r.get("regType") or "", r.get("attachement") or ""]
    return out


def fetch_meets(start: date, end: date, known: set[str], budget: list[int]) -> dict[str, list]:
    data = _get(API + "corporate-announcements", {"index": "equities", "from_date": f"{start:%d-%m-%Y}",
                                                   "to_date": f"{end:%d-%m-%Y}"}, timeout=180).json() or []
    out = {}
    for r in data:
        line, url = r.get("attchmntText") or "", r.get("attchmntFile") or ""
        if r.get("desc") != MEET_CATEGORY or not url or any(w in line.lower() for w in NOT_A_MEETING):
            continue
        filed = _filed(r.get("an_dt") or "")
        if not filed:
            continue
        day, names = "", []
        if url not in known and budget[0] > 0:
            budget[0] -= 1
            day, names = read_letter(url, r.get("sm_name") or "", date.fromisoformat(filed[:10]))
            time.sleep(0.3)
        out[url] = [filed, r.get("symbol") or "", r.get("sm_name") or "", " ".join(line.split()), day, names]
    return out


def traded_day(row: list) -> str:
    """A stake filing's last trade day ("23-NOV-2026 to 25-NOV-2026" -> 2026-11-25), else the day it was filed."""
    for part in reversed(re.split(r"\s+to\s+", row[12] or "")):
        try:
            return datetime.strptime(part.strip().title(), "%d-%b-%Y").date().isoformat()
        except ValueError:
            continue
    return row[0][:10]


def stake_marks_of(saved: dict[str, dict[str, list]]) -> dict[str, dict[str, list]]:
    """The charts' ⬢ marks from every saved stake filing."""
    out: dict[str, dict[str, list]] = {}
    for month in saved.values():
        for row in month.values():
            out.setdefault(row[1], {}).setdefault(traded_day(row), []).append(
                [row[3], int(row[4]), round(row[9] - row[10], 2), row[11], row[5], row[6], row[0][:10]])
    return out


def collect(folder: str, only: tuple[str, ...] = (STAKES, MEETS)) -> None:
    """Fetch the filings not saved yet (and the last REFETCH_DAYS again) into folder/stakes and folder/meets."""
    end = datetime.now(timezone.utc).date() + timedelta(days=1)
    budget = [MAX_LETTERS]
    for kind in only:
        root = Path(folder) / kind
        root.mkdir(parents=True, exist_ok=True)
        saved = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(root.glob("20??-??.json"))}
        last = max((v[0][:10] for m in saved.values() for v in m.values()), default=None)
        start = date.fromisoformat(last) - timedelta(days=REFETCH_DAYS) if last else FIRST[kind]
        for a, b in months(start, end):
            if kind == STAKES:
                got = fetch_stakes(a, b)
            else:
                known = {u for m in saved.values() for u, v in m.items() if v[4] or v[5]}  # letters already read
                got = {}
                for d in (a + timedelta(days=i) for i in range((b - a).days + 1)):  # a day at a time: a big reply
                    old = {u: v for m in saved.values() for u, v in m.items()}
                    for url, row in fetch_meets(d, d, known, budget).items():
                        if url in old and not (row[4] or row[5]):
                            row[4], row[5] = old[url][4], old[url][5]  # read before: keep what was read
                        got[url] = row
                    time.sleep(0.5)
            for key, row in got.items():
                saved.setdefault(row[0][:7], {})[key] = row
            for month in {row[0][:7] for row in got.values()}:
                (root / f"{month}.json").write_text(json.dumps(saved[month], separators=(",", ":")), encoding="utf-8")
            print(f"{kind} {a:%Y-%m}: {len(got)} filings" + (f" ({MAX_LETTERS - budget[0]} letters read so far)"
                                                              if kind == MEETS else ""))
            time.sleep(1)
        if kind == STAKES:
            marks = stake_marks_of(saved)
            (root / "marks.json").write_text(json.dumps(marks, separators=(",", ":")), encoding="utf-8")
            print(f"stake marks: {len(marks)} stocks")


# --- The app -----------------------------------------------------------------------------------------------------

@st.cache_data(ttl=3600, show_spinner=False)
def month_file(kind: str, month: str) -> dict[str, list]:
    """A saved month (YYYY-MM) of `kind`, {} if there is none. Raises if GitHub can't be read (not cached)."""
    import nse_daily

    return nse_daily._hot_read(f"{kind}/{month}.json")[0]


@st.cache_data(ttl=3600, show_spinner=False)
def stake_marks() -> dict[str, dict[str, list]]:
    """{symbol: {trade day: [[who, promoter, change %, % after, type, how, filed], ...]}} for the charts ({} if it
    can't be read)."""
    import nse_daily

    try:
        return nse_daily._hot_read(STAKE_MARKS)[0]
    except (requests.RequestException, ValueError):
        return {}


def rows(kind: str, start: date, end: date, only: set[str] | None) -> list[list]:
    out = []
    for a, _ in months(start, end):
        for key, row in month_file(kind, f"{a:%Y-%m}").items():
            if start.isoformat() <= row[0][:10] <= end.isoformat() and (only is None or row[1] in only):
                out.append([*row, key])
    return out


def _range(key: str, days: int) -> tuple[date, date] | None:
    today = date.today()
    picked = st.date_input("Dates (filed)", (today - timedelta(days=days), today), max_value=today,
                           format="DD/MM/YYYY", key=f"{key}-dates")
    if not isinstance(picked, (tuple, list)) or len(picked) != 2:
        st.caption("Pick the last day of the range too.")
        return None
    return picked[0], picked[1]


def _chart(symbol: str) -> str:
    return f"/chart?stock={quote(symbol, safe='')}&tf=D"


def show_stakes(only: set[str] | None = None, key: str = "stakes", what: str = "") -> None:
    """The 5% stake filings tab: a date range, filters, and one row per filing, newest first."""
    left, mid, right = st.columns([2, 1.5, 1.5], vertical_alignment="bottom")
    with left:
        picked = _range(key, 14)
    if not picked:
        return
    no_promoters = mid.toggle("Leave out promoters", True, key=f"{key}-promoters",
                              help="Promoters' own buying and selling (they file too once they hold 5%+)")
    market = mid.toggle("Open market only", key=f"{key}-market",
                        help="Bought or sold on the exchange; not preferential allotments, ESOPs, gifts, transfers "
                             "within the promoter group or pledges")
    stock = right.text_input("Stock", key=f"{key}-stock", placeholder="All stocks (or type a symbol)").upper().strip()
    try:
        found = rows(STAKES, *picked, only)
    except (requests.RequestException, ValueError):
        st.warning("The saved filings couldn't be read from GitHub; try again in a minute.")
        return
    frame = pd.DataFrame(found, columns=["Filed", "Stock", "Company", "Who", "Promoter", "Type", "How", "bq", "sq",
                                         "bp", "sp", "Holds after %", "Traded on", "Reg", "Filing", "key"])
    if no_promoters:
        frame = frame[~frame["Promoter"]]
    if market:
        frame = frame[frame["How"].str.contains("market", case=False)]
    if stock:
        frame = frame[frame["Stock"].str.contains(stock, regex=False)]
    if frame.empty:
        st.info(f"No {what}5% stake filings for that choice. They are saved every trading morning at about 9:10, "
                "up to the evening before.")
        return
    frame = frame.assign(**{"Shares": frame["bq"] - frame["sq"], "Change %": (frame["bp"] - frame["sp"]).round(2),
                            "Action": frame["Type"].map({"Acquisition": "🟢 Bought", "Sale": "🔴 Sold",
                                                          "Both": "⚪ Both"}).fillna("⚪ " + frame["Type"]),
                            "Promoter": frame["Promoter"].map({True: "👤", False: ""}),
                            "New 5%": frame["Reg"].str.contains(r"29\(1\)").map({True: "🆕", False: ""})})
    frame = frame.sort_values("Filed", ascending=False)
    st.markdown(f"**{len(frame)} {what}filings**, {frame['Stock'].nunique()} stocks · "
                f"{(frame['Action'] == '🟢 Bought').sum()} bought · {(frame['Action'] == '🔴 Sold').sum()} sold")
    shown = frame.assign(Filed=pd.to_datetime(frame["Filed"]).dt.strftime("%a %d %b %H:%M"),
                         Stock=frame["Stock"].map(_chart))[
        ["Filed", "Stock", "Who", "Promoter", "New 5%", "Action", "Shares", "Change %", "Holds after %", "How",
         "Traded on", "Filing"]]
    st.dataframe(shown, hide_index=True, width="stretch", height=min(35 * (len(shown) + 1) + 3, 600),
                 column_config={
                     "Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)",
                                                          help="Opens this app's daily chart of the stock"),
                     "Promoter": st.column_config.TextColumn("Promoter", width="small", help="👤: a promoter"),
                     "New 5%": st.column_config.TextColumn(
                         "New 5%", width="small", help="🆕: crossed 5% of the company (Reg 29(1)); the others are 5%+ "
                                                       "holders changing by 2% or more (Reg 29(2))"),
                     "Shares": st.column_config.NumberColumn("Shares", format="localized", help="Bought minus sold"),
                     "Change %": st.column_config.NumberColumn("Change %", format="%.2f",
                                                              help="Of the company: bought minus sold"),
                     "Holds after %": st.column_config.NumberColumn("Holds after %", format="%.2f"),
                     "How": st.column_config.TextColumn("How", help="Open market, preferential allotment, ESOP, "
                                                                     "inter-se transfer, ..."),
                     "Traded on": st.column_config.TextColumn("Traded on", help="The days of the trades (the filing "
                                                                                  "comes up to 2 working days later)"),
                     "Filing": st.column_config.LinkColumn("Filing", display_text="📄", width="small",
                                                           help="The filing on NSE (a zip)"),
                 })
    st.caption("SEBI's takeover rules: anyone crossing 5% of a company, or a 5%+ holder changing by 2% or more, files "
               "within 2 working days. Promoters file too. Who is buying or selling, not where the price goes.")


def show_meets(only: set[str] | None = None, key: str = "meets", what: str = "") -> None:
    """The analyst / institutional investor meetings tab: the most-met stocks, then every scheduled meeting."""
    left, right = st.columns([2, 3], vertical_alignment="bottom")
    with left:
        picked = _range(key, 7)
    if not picked:
        return
    stock = right.text_input("Stock", key=f"{key}-stock", placeholder="All stocks (or type a symbol)").upper().strip()
    try:
        found = rows(MEETS, *picked, only)
    except (requests.RequestException, ValueError):
        st.warning("The saved filings couldn't be read from GitHub; try again in a minute.")
        return
    frame = pd.DataFrame(found, columns=["Filed", "Stock", "Company", "NSE", "Meeting on", "names", "Letter"])
    frame["names"] = frame["names"].map(lambda n: [x for x in n if good_name(x)])
    if stock:
        frame = frame[frame["Stock"].str.contains(stock, regex=False)]
    if frame.empty:
        st.info(f"No {what}meeting schedules for that choice. They are saved every trading morning at about 9:10, "
                "up to the evening before.")
        return
    frame = frame.sort_values("Filed", ascending=False)
    counts = frame.groupby("Stock").agg(Schedules=("Filed", "size"),
                                        Names=("names", lambda n: sum(len(x) for x in n))).sort_values(
        ["Schedules", "Names"], ascending=False)
    st.markdown(f"**{len(frame)} {what}meeting schedules**, {len(counts)} stocks. Most met:")
    top = counts.head(10).reset_index()
    st.dataframe(top.assign(Stock=top["Stock"].map(_chart)), hide_index=True, width="stretch",
                 column_config={"Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)"),
                                "Schedules": st.column_config.NumberColumn("Schedules", help="Letters filed"),
                                "Names": st.column_config.NumberColumn("Names read", help="Investors named in them "
                                                                                           "(where readable)")})
    shown = pd.DataFrame({
        "Filed": pd.to_datetime(frame["Filed"]).dt.strftime("%a %d %b %H:%M"),
        "Stock": frame["Stock"].map(_chart),
        "Meeting on": frame["Meeting on"].map(lambda d: f"{date.fromisoformat(d):%a %d %b}" if d else ""),
        "With": frame["names"].map(lambda n: ", ".join(n) if n else "names not readable: see the letter"),
        "Letter": frame["Letter"],
    })
    st.dataframe(shown, hide_index=True, width="stretch", height=min(35 * (len(shown) + 1) + 3, 600),
                 column_config={
                     "Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)",
                                                          help="Opens this app's daily chart of the stock"),
                     "Meeting on": st.column_config.TextColumn("Meeting on", help="The first date in the letter from "
                                                                                    "the filing day on (best effort)"),
                     "With": st.column_config.TextColumn("With", width="large",
                                                         help="The investors named in the letter, read from its text: "
                                                              "best effort (a list in an image can't be read)"),
                     "Letter": st.column_config.LinkColumn("Letter", display_text="📄", width="small",
                                                           help="The company's letter (PDF)"),
                 })
    st.caption("Companies must file their meetings with analysts and institutional investors before they happen "
               "(SEBI listing rules). Many meetings with funds can mean institutional interest; a meeting is not a "
               "purchase.")


if __name__ == "__main__":
    collect(sys.argv[1] if len(sys.argv) > 1 else "data",
            tuple(sys.argv[2].split(",")) if len(sys.argv) > 2 else (STAKES, MEETS))
