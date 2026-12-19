"""
The Institutional buying tab (Pre open: F&O stocks; Technical Triggers: all): what happened after big investors
acted, as a study, and the one pattern worth watching as a live list.

The study (`python inst_study.py data`, monthly by .github/workflows/inst_study.yml, into study/institutional.json
on the auto-trader-data branch): the last YEARS years of saved bulk / block deals (deals/) and 5% stake filings
(stakes/). Entry: the close of the next trading day after the news was public (a deal: the day after; a filing:
the day after it was filed). Returns over 5 / 10 / 20 trading days minus the equal-weight average of every EQ stock
over the same days (NSE's daily files, close / previous close chained). The files aren't adjusted for splits and
bonuses: NSE's corporate actions list is (cash_vp.actions; left out until 19 Dec 2026, when each split counted as a
fall). On a demerger day only the move from the open counts. Baseline: any stock on any day in the same group.

The live list: large stocks (₹100 crore+ traded a day) institutions net sold in a bulk / block deal in the last
20 trading days, and how each has done since. A study result to watch, not a buy signal.
"""

from __future__ import annotations

import csv
import io
import json
import math
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

FILE = "study/institutional.json"
YEARS = 2  # of entries
H = (5, 10, 20)  # trading days held
GROUPS = {"Large (₹100 cr+ a day)": 10000.0, "Tradeable (₹5 cr+ a day)": 500.0}  # 20-day average turnover, ₹ lakh
GAP = 0.25  # an open this far from the previous close: a demerger
WINDOW = 20  # the live list: deals in the last this many trading days
BHAV = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36"}
CATS = ["Institutions net bought (deal)", "Institutions net sold (deal)", "Anyone named net bought (deal)",
        "5%: non-promoter open-market buy", "5%: non-promoter open-market sale", "5%: new 5% holder",
        "5%: promoter open-market buy"]


# --- The study (the monthly workflow) ------------------------------------------------------------------------------

def _bhav(day: date) -> tuple[str, dict[str, tuple[float, float, float, float]]] | None:
    """(the file's own date, {symbol: (previous close, open, close, turnover ₹ lakh)}) of an EQ / BE day, or None."""
    for attempt in range(3):
        try:
            reply = requests.get(BHAV.format(day), headers=HEADERS, timeout=30)
            break
        except requests.RequestException:
            if attempt == 2:
                return None
            time.sleep(3)
    if reply.status_code != 200:
        return None
    rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(reply.text))]
    if not rows:
        return None
    out = {}
    for r in rows:
        if r.get("SERIES") not in ("EQ", "BE"):
            continue
        try:
            prev, start, close, turn = (float(r[c]) for c in ("PREV_CLOSE", "OPEN_PRICE", "CLOSE_PRICE", "TURNOVER_LACS"))
        except (KeyError, ValueError):
            continue
        if prev > 0 and start > 0 and close > 0:
            out[r["SYMBOL"]] = (prev, start, close, turn)
    return datetime.strptime(rows[0]["DATE1"], "%d-%b-%Y").date().isoformat(), out


def day_return(prev: float, start: float, close: float, factor: float = 1.0) -> float:
    """The day's return; `factor`: what a split or bonus that day multiplied the price by (cash_vp.actions)."""
    prev *= factor
    if abs(start / prev - 1) > GAP:  # a demerger, or a split NSE's list doesn't have
        prev = start
    return max(-0.5, min(0.5, close / prev - 1))


def study(folder: str) -> dict:
    import bulk_deals as bd
    import cash_vp

    root = Path(folder)
    end = datetime.now(timezone.utc).date()
    cut = (end - timedelta(days=365 * YEARS)).isoformat()
    # prices: from a month before the first entry (for the turnover average) to today
    daily: dict[str, dict[str, tuple[float, float]]] = {}  # {day: {symbol: (return, turnover)}}
    d = date.fromisoformat(cut) - timedelta(days=45)
    new = cash_vp.renamed(d)  # a renamed stock's days under the symbol it has now
    splits = {new.get(s, s): v for s, v in cash_vp.actions(d, end).items()}
    while d <= end:
        if d.weekday() < 5 and (got := _bhav(d)) and got[0] not in daily:  # a holiday serves the day before's
            x = got[0]
            daily[x] = {(n := new.get(s, s)): (day_return(*v[:3], splits.get(n, {}).get(x, 1.0)), v[3])
                        for s, v in got[1].items()}
            time.sleep(0.15)
        d += timedelta(days=1)
    days = sorted(daily)
    idx = {x: i for i, x in enumerate(days)}
    syms = sorted(set().union(*daily.values()))
    logw = {s: [0.0] * (len(days) + 1) for s in syms}
    mkt = [0.0] * (len(days) + 1)
    for i, x in enumerate(days):
        rets = daily[x]
        mkt[i + 1] = mkt[i] + math.log1p(sum(r for r, _ in rets.values()) / len(rets))
        for s in syms:
            logw[s][i + 1] = logw[s][i] + (math.log1p(rets[s][0]) if s in rets else 0.0)

    def avg_turn(s: str, i: int) -> float:
        vals = [daily[days[j]].get(s, (0, 0))[1] for j in range(max(0, i - 20), i)]
        return sum(vals) / len(vals) if vals else 0.0

    def excess(s: str, i: int, h: int) -> float | None:
        a, b = i + 1, i + 1 + h
        if b > len(days) or s not in logw:
            return None
        return (math.expm1(logw[s][b] - logw[s][a]) - math.expm1(mkt[b] - mkt[a])) * 100

    def after(x: str) -> int | None:
        for i, y in enumerate(days):
            if y > x:
                return i
        return None

    events: dict[str, set[tuple[str, int]]] = defaultdict(set)
    for p in sorted((root / "deals").glob("20??-??.json")):
        for x, rows in json.loads(p.read_text(encoding="utf-8")).items():
            if x < cut or (i := after(x)) is None:
                continue
            fund, anyone = defaultdict(float), defaultdict(float)
            for (s, client), n in bd.netted(rows).items():
                if not n["desk"]:
                    s = new.get(s, s)
                    anyone[s] += n["net"]
                    if bd.is_fund(client):
                        fund[s] += n["net"]
            for s, v in fund.items():
                events[CATS[0] if v > 0 else CATS[1]].add((s, i))
            for s, v in anyone.items():
                if v > 0:
                    events[CATS[2]].add((s, i))
    for p in sorted((root / "stakes").glob("20??-??.json")):
        for row in json.loads(p.read_text(encoding="utf-8")).values():
            filed, s, promoter, kind, how, reg = row[0][:10], new.get(row[1], row[1]), row[4], row[5], row[6], row[13]
            if filed < cut or (i := after(filed)) is None:
                continue
            market, buy, sale = "market" in how.lower(), kind == "Acquisition", kind in ("Sale", "Disposal")
            if not promoter and market and buy:
                events[CATS[3]].add((s, i))
            if not promoter and market and sale:
                events[CATS[4]].add((s, i))
            if not promoter and "29(1)" in reg and buy:
                events[CATS[5]].add((s, i))
            if promoter and market and buy:
                events[CATS[6]].add((s, i))

    def cell(vals: list[float]) -> list:
        if not vals:
            return [0, None, None]
        return [len(vals), round(sum(vals) / len(vals), 2), round(sum(v > 0 for v in vals) / len(vals) * 100)]

    first = after(cut) or 0
    out = {"made": end.isoformat(), "from": days[first], "to": days[-1], "groups": {}, "years": {}}
    for group, floor in GROUPS.items():
        table, years = {}, {}
        base = {h: [] for h in H}
        by_year: dict[str, list[float]] = defaultdict(list)
        for i in range(first, len(days), 5):
            for s in daily[days[i]]:
                if avg_turn(s, i) >= floor:
                    for h in H:
                        if (x := excess(s, i, h)) is not None:
                            base[h].append(x)
                            if h == 20:
                                by_year[days[i][:4]].append(x)
        table["Baseline: any stock, any day"] = {str(h): cell(base[h]) for h in H}
        years["Baseline: any stock, any day"] = {y: cell(v)[:2] for y, v in sorted(by_year.items())}
        for cat in CATS:
            vals = {h: [] for h in H}
            by_year = defaultdict(list)
            for s, i in events[cat]:
                if avg_turn(s, i) < floor:
                    continue
                for h in H:
                    if (x := excess(s, i, h)) is not None:
                        vals[h].append(x)
                        if h == 20:
                            by_year[days[i][:4]].append(x)
            table[cat] = {str(h): cell(vals[h]) for h in H}
            years[cat] = {y: cell(v)[:2] for y, v in sorted(by_year.items())}
        out["groups"][group], out["years"][group] = table, years
    path = root / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"study {out['from']} .. {out['to']}: " + ", ".join(f"{c}: {len(events[c])}" for c in CATS))
    return out


# --- The app -----------------------------------------------------------------------------------------------------

@st.cache_data(ttl=6 * 3600, show_spinner=False)
def results() -> dict:
    """The saved study ({} if there is none). Raises if GitHub can't be read (not cached)."""
    import nse_daily

    return nse_daily._hot_read(FILE)[0]


def recent_days(count: int) -> list[tuple[str, dict]]:
    """The last `count` trading days with NSE's daily file: [(ISO day, bhav_full rows)], oldest first."""
    import nse_daily

    out, d = [], date.today()
    while len(out) < count and d > date.today() - timedelta(days=count * 2 + 20):
        if d.weekday() < 5 and (rows := nse_daily.bhav_full(d)):
            out.append((d.isoformat(), rows))
        d -= timedelta(days=1)
    return out[::-1]


@st.cache_data(ttl=3600, show_spinner=False)
def recent_splits() -> dict[str, dict[str, float]]:
    """{symbol: {ex-date: factor}} of the latest splits and bonuses (cash_vp.py's nightly file)."""
    import futures_simulator as fs

    reply = fs.data_file("cash-vp/levels.json")
    reply.raise_for_status()
    return reply.json().get("splits", {})


def selling_list(only: set[str] | None) -> pd.DataFrame:
    """Large stocks institutions net sold in a deal in the last WINDOW trading days, and how each has done since the
    next day's close, against the average stock."""
    import bulk_deals as bd

    days = recent_days(WINDOW + 21)
    if len(days) < WINDOW + 2:
        return pd.DataFrame()
    names = [d for d, _ in days]
    closes = [{s: v[1] for s, v in rows.items()} for _, rows in days]
    for s, found in recent_splits().items():  # the closes before a split or bonus in today's terms
        for ex, factor in found.items():
            for day, c in zip(names, closes):
                if day < ex <= names[-1] and s in c:
                    c[s] *= factor
    turns = [{s: v[2] for s, v in rows.items()} for _, rows in days]
    window = names[-WINDOW:]
    deals: dict[str, list] = {}
    for month in sorted({d[:7] for d in window}):
        deals.update({d: rows for d, rows in bd.month_file(month).items() if d in window})
    now = closes[-1]
    out = []
    for day, rows in sorted(deals.items()):
        i = names.index(day)
        if i + 1 >= len(names):  # the next day hasn't closed yet
            continue
        sold: dict[str, list] = defaultdict(list)
        for (s, client), n in bd.netted(rows).items():
            if not n["desk"] and bd.is_fund(client):
                sold[s].append((client, n["net"]))
        for s, who in sold.items():
            net = sum(v for _, v in who)
            if net >= 0 or (only is not None and s not in only):
                continue
            usual = [turns[j].get(s, 0.0) for j in range(max(0, i - 20), i)]
            if not usual or sum(usual) / len(usual) < GROUPS["Large (₹100 cr+ a day)"]:
                continue
            entry = closes[i + 1].get(s)
            if not entry or s not in now:
                continue
            moves = [now[x] / closes[i + 1][x] - 1 for x in now if closes[i + 1].get(x)]
            market = sum(moves) / len(moves) * 100 if moves else 0.0
            since = (now[s] / entry - 1) * 100
            out.append({"Sold on": day, "Stock": s,
                        "Institutions": "; ".join(f"{c.title()} {'sold' if v < 0 else 'bought'} ₹{abs(v):,.0f} cr"
                                                  for c, v in sorted(who, key=lambda w: w[1])),
                        "Net sold ₹ cr": round(-net, 1), "Entry (next close)": round(entry, 2),
                        "Now": round(now[s], 2), "Days": len(names) - 2 - i, "Since entry %": round(since, 2),
                        "Market %": round(market, 2), "vs market %": round(since - market, 2)})
    frame = pd.DataFrame(out)
    return frame.sort_values("Sold on", ascending=False).reset_index(drop=True) if not frame.empty else frame


def show(only: set[str] | None = None, key: str = "inst", what: str = "") -> None:
    st.markdown(f"#### 🔁 Large {what}stocks institutions sold in the last {WINDOW} trading days")
    try:
        with st.spinner("Reading NSE's daily files..."):
            live = selling_list(only)
    except Exception:  # NSE or GitHub can't be read: the study still shows
        live = None
    if live is None:
        st.warning("The deals or NSE's daily files couldn't be read just now; try again in a minute.")
    elif live.empty:
        st.info(f"No large {what}stock had institutions net selling in a bulk / block deal in the last {WINDOW} "
                "trading days.")
    else:
        beat = (live["vs market %"] > 0).sum()
        st.caption(f"{len(live)} stocks · {beat} beating the average stock since the next day's close · average "
                   f"{live['vs market %'].mean():+.2f} points")
        st.dataframe(live.assign(Stock=live["Stock"].map(lambda s: f"/chart?stock={quote(s, safe='')}&tf=D"),
                                 **{"Sold on": pd.to_datetime(live["Sold on"]).dt.strftime("%a %d %b")}),
                     hide_index=True, width="stretch", height=min(35 * (len(live) + 1) + 3, 420),
                     column_config={
                         "Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)",
                                                              help="Opens this app's daily chart (● deal marks)"),
                         "Institutions": st.column_config.TextColumn(
                             "Institutions", width="large", help="Each institution's net that day, sellers first; the "
                                                                 "stock is listed when they sold more than they bought"),
                         "Days": st.column_config.NumberColumn("Days", help="Trading days since the entry"),
                         "Since entry %": st.column_config.NumberColumn(format="%+.2f"),
                         "Market %": st.column_config.NumberColumn(format="%+.2f", help="The average stock, same days"),
                         "vs market %": st.column_config.NumberColumn(format="%+.2f"),
                     })
    st.caption("Why this list: in the study below, large stocks beat the average stock over the 20 days after "
               "institutions net sold them in a bulk / block deal, in both years (likely the block-sale discount "
               "recovering). A study result to watch, not a buy signal; entry is the close of the day after the deal.")

    st.markdown("#### 📊 The study: what happened after big investors acted")
    try:
        saved = results()
    except (requests.RequestException, ValueError):
        st.warning("The saved study couldn't be read from GitHub; try again in a minute.")
        return
    if not saved:
        st.info("The study hasn't been saved yet: it runs on the 3rd of every month.")
        return
    group = st.segmented_control("Stocks", list(saved["groups"]), default=list(saved["groups"])[0],
                                 key=f"{key}-group") or list(saved["groups"])[0]
    rows = []
    for name, cells in saved["groups"][group].items():
        row = {"What happened": name, "Cases": cells["20"][0]}
        for h in H:
            row[f"{h} days %"] = cells[str(h)][1]
        row["Beat the market (20 days)"] = cells["20"][2]
        rows.append(row)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={**{f"{h} days %": st.column_config.NumberColumn(
                     format="%+.2f", help=f"Average return over {h} trading days minus the average stock's")
                     for h in H},
                     "Beat the market (20 days)": st.column_config.NumberColumn(format="%d%%"),
                     "Cases": st.column_config.NumberColumn(help="With 20 days after them")})
    years = saved["years"][group]
    base = years.get("Baseline: any stock, any day", {})
    all_years = sorted(y for y in {y for v in years.values() for y in v} if (base.get(y) or [0])[0] >= 1000)  # whole years
    with st.expander("By year (20 days): does it hold every year?"):
        table = pd.DataFrame([{"What happened": name, **{f"{y} %": (v.get(y) or [0, None])[1] if (v.get(y) or [0])[0] >= 10 else None
                                       for y in all_years},
                                    **{f"{y} cases": v.get(y, [0, None])[0] for y in all_years}}
                                   for name, v in years.items()])
        for y in all_years:
            table[f"{y} %"] = pd.to_numeric(table[f"{y} %"])
        st.dataframe(table, hide_index=True, width="stretch",
                     column_config={f"{y} %": st.column_config.NumberColumn(format="%+.2f") for y in all_years})
    st.caption(f"Entries {datetime.fromisoformat(saved['from']):%d %b %Y} to {datetime.fromisoformat(saved['to']):%d %b %Y} "
               f"(worked out {datetime.fromisoformat(saved['made']):%d %b %Y}, again on the 3rd of every month). "
               "Entry: the close of the next trading day after the news was public. Returns minus the equal-weight "
               "average of all NSE stocks over the same days; compare each row with the baseline. Groups by the stock's "
               "average turnover over the 20 days before. Past results, not a forecast.")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    study(sys.argv[1] if len(sys.argv) > 1 else "data")
