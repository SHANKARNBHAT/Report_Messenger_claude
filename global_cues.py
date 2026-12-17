"""
Global cues for the Pre open page: the overnight and live moves of the markets that most move Indian stocks
(Yahoo's public chart data, no login), a plain-language read of them, and the latest relevant market headlines
(public RSS feeds: ET Markets, Livemint, CNBC, BBC).

GIFT Nifty: NSE IX's public market watch (the NIFTY near-month future traded at GIFT City, almost round the
clock), the best read of how NIFTY may open; the US index futures and Asia (open from 5:30 AM IST) back it up.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
import streamlit as st

IST = ZoneInfo("Asia/Kolkata")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
HEADERS = {"User-Agent": "Mozilla/5.0"}

# group -> [(Yahoo symbol, name, how a rise reads for Indian stocks: +1 good, -1 bad)]
MARKETS = {
    "🇺🇸 US (last close)": [("^GSPC", "S&P 500", 1), ("^IXIC", "Nasdaq", 1), ("^DJI", "Dow", 1)],
    "🇺🇸 US futures (live)": [("ES=F", "S&P fut", 1), ("NQ=F", "Nasdaq fut", 1)],
    "🌏 Asia": [("^N225", "Nikkei", 1), ("^HSI", "Hang Seng", 1), ("^KS11", "Kospi", 1),
               ("000001.SS", "Shanghai", 1)],
    "🇪🇺 Europe (last close)": [("^STOXX50E", "Euro Stoxx 50", 1), ("^FTSE", "FTSE 100", 1)],
    "🛢️ Oil, gold, dollar": [("BZ=F", "Brent crude", -1), ("GC=F", "Gold", 0), ("DX-Y.NYB", "Dollar index", -1),
                            ("^TNX", "US 10Y yield", -1), ("INR=X", "USD / INR", -1)],
    "😨 Fear": [("^VIX", "US VIX", -1), ("^INDIAVIX", "India VIX", -1)],
}
# Moves that count (in %) before a cue is called up or down; smaller is "flat".
FLAT = {"^TNX": 1.0, "INR=X": 0.15, "DX-Y.NYB": 0.25, "^VIX": 5.0, "^INDIAVIX": 5.0}
FLAT_DEFAULT = 0.4

FEEDS = {
    "ET Markets": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Livemint": "https://www.livemint.com/rss/markets",
    "CNBC": "https://www.cnbc.com/id/100727362/device/rss/rss.html",
    "BBC": "https://feeds.bbci.co.uk/news/business/rss.xml",
}
# Headlines kept: those about what moves Indian markets.
RELEVANT = re.compile(
    r"\b(fed|fomc|powell|warsh|rate (cut|hike)s?|interest rate|inflation|cpi|jobs|payroll|yield|treasur|bond|"
    r"dollar|rupee|crude|oil|opec|brent|gold|china'?s? (economy|stocks|shares|markets|stimulus|credit|growth|exports|data)|tariff|trade war|sanction|war|ukraine|russia|israel|iran|"
    r"wall street|s&p|nasdaq|dow|nikkei|hang seng|asian (markets|shares|stocks)|global (markets|stocks)|"
    r"sensex|nifty|gift nifty|dalal|fii|fpi|foreign (investors|inflows|outflows)|rbi|recession|nvidia|ai stocks|"
    r"selloff|sell-off|rally|crash)\b", re.I)


@st.cache_data(ttl=60, show_spinner=False)
def gift() -> dict | None:
    """GIFT Nifty now (gift_nifty.live) with NIFTY's last close ("nifty", "nifty_day"); None if NSE IX can't be
    read."""
    import gift_nifty

    g = gift_nifty.live()
    if not g or not g["price"]:
        return None
    g["nifty"], g["nifty_day"] = gift_nifty.nifty_close()
    return g


@st.cache_data(ttl=3600, show_spinner=False)
def gift_saved(name: str) -> dict:
    """A gift/ file of the data branch (gift_nifty.DAILY / AT9), {} if missing."""
    import futures_simulator as fs

    try:
        reply = fs.data_file(name)
        got = reply.json() if reply.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        return {}
    try:  # {ISO day: ...} only (not an error reply)
        return {d: v for d, v in got.items() if date.fromisoformat(d) and isinstance(v, (dict, list))}
    except (AttributeError, TypeError, ValueError):
        return {}


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def gift_daily(today: str) -> list[tuple]:
    """GIFT Nifty's daily candles (start epoch, open, high, low, close, volume), oldest first: the saved ones
    plus any day since that NSE IX's bhavcopy has and the 9:01 run hasn't saved yet."""
    import gift_nifty

    days = gift_nifty.add_days(dict(gift_saved(gift_nifty.DAILY)), date.fromisoformat(today), back=10)
    return [(int(datetime.combine(date.fromisoformat(d), datetime.min.time(), IST).replace(hour=9).timestamp()),
             *b[:5]) for d, b in sorted(days.items())]


def quote_of(symbol: str) -> dict | None:
    """{"price", "prev" (the close before the last daily bar), "pct", "at"} or None."""
    try:
        reply = requests.get(YAHOO.format(quote(symbol, safe="")), params={"interval": "1d", "range": "5d"},
                             headers=HEADERS, timeout=15)
        result = reply.json()["chart"]["result"][0]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return None
    closes = [c for c in result["indicators"]["quote"][0].get("close") or [] if c is not None]
    price = result["meta"].get("regularMarketPrice")
    if len(closes) < 2 or not price:
        return None
    prev = closes[-2]
    return {"price": price, "prev": prev, "pct": 100 * (price / prev - 1),
            "at": datetime.fromtimestamp(result["meta"].get("regularMarketTime", 0), IST)}


@st.cache_data(ttl=5 * 60, show_spinner=False)
def quotes() -> dict[str, dict]:
    symbols = [s for rows in MARKETS.values() for s, _, _ in rows]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(quote_of, symbols))
    return {s: q for s, q in zip(symbols, got) if q}


def _feed(item: tuple[str, str]) -> list[dict]:
    source, url = item
    try:
        reply = requests.get(url, headers=HEADERS, timeout=15)
        root = ET.fromstring(reply.content)
    except (requests.RequestException, ET.ParseError):
        return []
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        try:
            when = parsedate_to_datetime((it.findtext("pubDate") or "").strip()).astimezone(IST)
        except (TypeError, ValueError):
            continue
        if title and link:
            out.append({"title": title, "link": link, "at": when, "source": source})
    return out


@st.cache_data(ttl=15 * 60, show_spinner=False)
def headlines(hours: int = 18, most: int = 15) -> list[dict]:
    """The latest relevant headlines of the last `hours`, newest first, one per title."""
    with ThreadPoolExecutor(4) as pool:
        items = [i for got in pool.map(_feed, FEEDS.items()) for i in got]
    since = datetime.now(IST) - timedelta(hours=hours)
    seen, out = set(), []
    for i in sorted(items, key=lambda i: i["at"], reverse=True):
        key = re.sub(r"\W+", " ", i["title"].lower())[:60]
        if i["at"] >= since and RELEVANT.search(i["title"]) and key not in seen:
            seen.add(key)
            out.append(i)
    return out[:most]


# Reading a headline (from its words alone, no AI): what it is about, what that means for Indian stocks, which way
# it points and how important it is. UP / DOWN: words for a rise / a fall.
UP = (r"(rise[sn]?|rising|rose|jump(s|ed)?|surge[sd]?|soar(s|ed)?|spike[sd]?|climb(s|ed)?|gain(s|ed)?|rall(y|ies|ied)|"
      r"higher|record high|hits? high|up|strengthens?|firm(s|er)?|hot(ter)?|accelerat\w*|spirals?)")
DOWN = (r"(fall(s|en)?|fell|drop(s|ped)?|slide[s]?|slid|slump(s|ed)?|plunge[sd]?|tumble[sd]?|sink(s)?|sank|"
        r"decline[sd]?|lower|record low|hits? low|down|crash(es|ed)?|sell-?off|weak(ens|er)?|cool(s|ed|ing)?|"
        r"ease[sd]?|eases|slow(s|ed|ing)?|retreat(s|ed)?)")


def _near(subject: str, move: str) -> str:
    """A regex: `move` within a few words after `subject` ("oil prices surge"), or right before it ("higher
    oil"); not across a clause ("rupee falls as crude rises": the rupee falls, crude rises)."""
    return (rf"\b{subject}\w*\b(\W+(?!as\b|while\b|after\b|but\b|amid\b)\w+){{0,4}}?\W+{move}\b|"
            rf"\b{move}\W+{subject}")


# (topic, regex, weight 1-3, what it means for India, good regex, bad regex): the first topic found that gives a
# direction sets the headline's 🟢 / 🔴.
NEWS_TOPICS = [
    ("War / geopolitics", r"\b(war|attack|missile|strike[sd]? on|invasion|ukraine|russia|israel|iran|gaza|houthi|"
                          r"red sea|taiwan|sanction\w*|ceasefire|truce|peace)\b", 3,
     "risk-off worldwide and dearer oil: FIIs sell, OMCs, paints and airlines hurt; a ceasefire / peace eases it",
     r"\b(ceasefire|truce|peace|de-?escalat\w*|talks)\b", r"\b(war|attack\w*|missile\w*|strikes?|invasion|escalat\w*|"
                                                          r"sanction\w*)\b"),
    ("Fed / US rates", r"\b(fed|fomc|powell|warsh|federal reserve|rate (cut|hike)s?|interest rates?)\b", 3,
     "Fed cuts weaken the dollar and bring FII money to India; hikes or a hawkish Fed pull it out",
     r"\b(cuts?|dovish|eas(e|es|ing)|lower rates)\b", r"\b(hikes?|hawkish|raises?|higher for longer|no (rate )?cuts?|rules? out)\b"),
    ("RBI", r"\b(rbi|repo rate|monetary policy committee|mpc)\b", 3,
     "an RBI cut helps banks, NBFCs, autos and realty; a hike or a hawkish RBI hurts them",
     r"\b(cuts?|dovish|eas(e|es|ing))\b", r"\b(hikes?|hawkish|raises?)\b"),
    ("FII flows", r"\b(fiis?|fpis?|foreign (investors?|inflows?|outflows?|funds?))\b", 3,
     "FIIs move the large caps and NIFTY: their selling drags it, buying lifts it",
     r"\b(buy(s|ing|ers)?|bought|inflows?|return|pump\w*|invest(s|ed)?)\b", r"\b(sell(s|ing)?|sold|outflows?|pull(s|ed)? out|exit\w*|dump\w*)\b"),
    ("Tariffs / trade", r"\b(tariffs?|trade (war|deal|pact|talks)|duties|duty)\b", 3,
     "tariffs hit exporters (IT, pharma, textiles, autos) and global growth; a deal or a pause helps",
     r"\b(deal|pact|pause[sd]?|cut[s]?|eases?|exempt\w*|relief|truce)\b",
     r"\b(hikes?|new tariffs?|impose[sd]?|threat\w*|escalat\w*|war)\b"),
    ("Crude oil", r"\b(crude|oil|opec\+?|brent)\b", 2,
     "India imports most of its oil: dearer crude hurts inflation, the rupee, OMCs, paints and airlines",
     _near(r"(crude|oil|brent)", DOWN), _near(r"(crude|oil|brent)", UP)),
    ("Rupee", r"\b(rupee|inr)\b", 2, "a weaker rupee makes FIIs sell (IT and pharma exporters gain); a stronger one "
                                     "brings them back",
     _near("rupee", UP) + r"|\brupee\w*\b.*\bgains?\b", _near("rupee", DOWN) + r"|\brecord low\b"),
    ("Dollar", r"\b(dollar|dxy)\b", 2, "a stronger dollar pulls FII money out of emerging markets like India",
     _near("dollar", DOWN), _near("dollar", UP)),
    ("US yields", r"\b(yields?|treasur\w*|bonds?)\b", 2,
     "higher US yields make US bonds more attractive than Indian stocks for FIIs",
     _near(r"(yields?|treasur\w*)", DOWN), _near(r"(yields?|treasur\w*)", UP)),
    ("Inflation / jobs", r"\b(inflation|cpi|ppi|jobs|payrolls?|unemployment|gdp|recession)\b", 2,
     "hot inflation keeps rates high (bad for stocks); cooler data brings rate cuts closer; a recession is risk-off",
     _near(r"(inflation|cpi|ppi)", DOWN) + r"|\b(soft landing|beats?)\b",
     _near(r"(inflation|cpi|ppi)", UP) + r"|\brecession\b|\bmiss(es|ed)?\b"),
    ("China", r"\bchina'?s?\b|\bchinese\b|\bbeijing\b", 1,
     "China stimulus lifts metals (Tata Steel, Hindalco, Vedanta); a slowdown hurts them",
     r"\b(stimulus|rebound\w*|recover\w*|boost\w*|" + UP[1:-1] + r")\b",
     r"\b(slowdown|slows?|deflation|weak\w*|" + DOWN[1:-1] + r")\b"),
    ("Global markets", r"\b(wall street|s&p|nasdaq|dow|nikkei|hang seng|kospi|asian (markets|shares|stocks)|"
                       r"global (markets|stocks|shares)|world stocks)\b", 1,
     "the overnight mood the Indian open usually follows", rf"\b{UP}\b", rf"\b{DOWN}\b"),
    ("Indian market", r"\b(sensex|nifty|gift nifty|dalal street|indian (shares|stocks|markets?))\b", 1,
     "the Indian market itself", rf"\b{UP}\b", rf"\b{DOWN}\b"),
    ("Tech / AI", r"\b(nvidia|ai stocks|tech stocks|chip\w*|semiconductor\w*|accenture|cognizant)\b", 1,
     "US tech moves Indian IT (TCS, Infosys, Wipro, HCL Tech)", rf"\b{UP}\b", rf"\b{DOWN}\b"),
]
# Words that make a headline bigger news; and a move of 2% or more.
NEWS_BIG = re.compile(r"\b(crash\w*|plunge[sd]?|tumble[sd]?|soar(s|ed)?|record|biggest|worst|best|turmoil|panic|"
                      r"emergency|surprise\w*|shock\w*|sell-?off|rout|historic|unexpected\w*|collapse[sd]?|"
                      r"escalat\w*|halt\w*)\b", re.I)
NEWS_PCT = re.compile(r"(\d+(\.\d+)?)\s?(%|per ?cent)", re.I)
NEWS_IMPORTANT = 6  # importance (0-10) at which a headline is highlighted, by default


def news_side(side: int) -> str:
    return "🟢 likely good for Indian stocks" if side > 0 else "🔴 likely bad for Indian stocks" if side < 0 \
        else "⚪ direction unclear"


def news_read(item: dict, now: datetime | None = None) -> dict:
    """A headline's {"topics", "meaning", "side" (+1 good / -1 bad / 0 unclear for Indian stocks), "importance" (0-10),
    "why" (what added to it)}."""
    title = item["title"]
    found = [t for t in NEWS_TOPICS if re.search(t[1], title, re.I)]
    side = 0
    for _, _, _, _, good, bad in sorted(found, key=lambda t: -t[2]):
        g, b = re.search(good, title, re.I), re.search(bad, title, re.I)
        if g or b:  # both: the word that comes first ("turns hawkish, rules out a rate cut": bad)
            side = 1 if g and (not b or g.start() < b.start()) else -1
            break
    why, score = [], 0
    if found:
        top = max(t[2] for t in found)
        score += 2 * top
        why.append(f"{max(found, key=lambda t: t[2])[0]} +{2 * top}")
        if len(found) > 1:
            score += 1
            why.append("several topics +1")
    if NEWS_BIG.search(title):
        score += 2
        why.append(f"“{NEWS_BIG.search(title).group(0).lower()}” +2")
    pcts = [float(m.group(1)) for m in NEWS_PCT.finditer(title)]
    if pcts and max(pcts) >= 2:
        score += 1
        why.append(f"{max(pcts):g}% move +1")
    now = now or datetime.now(IST)
    if now - item["at"] <= timedelta(hours=3):
        score += 1
        why.append("last 3 hours +1")
    return {"topics": [t[0] for t in sorted(found, key=lambda t: -t[2])],
            "meaning": next((t[3] for t in sorted(found, key=lambda t: -t[2])), ""),
            "side": side, "importance": min(score, 10), "why": ", ".join(why)}


def direction(symbol: str, pct: float) -> int:
    """+1 up, -1 down, 0 flat (FLAT)."""
    flat = FLAT.get(symbol, FLAT_DEFAULT)
    return 0 if abs(pct) < flat else (1 if pct > 0 else -1)


def reading(q: dict[str, dict], g: dict | None = None) -> tuple[list[str], int]:
    """Plain-language points and a score (good minus bad cues) for Indian stocks."""
    def pct(s):
        return q[s]["pct"] if s in q else None

    def avg(symbols):
        got = [pct(s) for s in symbols if pct(s) is not None]
        return sum(got) / len(got) if got else None

    def word(v, flat=FLAT_DEFAULT):
        return "flat" if abs(v) < flat else ("up" if v > 0 else "down")

    points, score = [], 0
    if g:  # GIFT Nifty counts most: it is NIFTY itself, trading now
        d = 0 if abs(g["pct"]) < 0.15 else (1 if g["pct"] > 0 else -1)
        score += d * 4
        points.append(f"{'🟢' if d > 0 else '🔴' if d < 0 else '⚪'} **GIFT Nifty {word(g['pct'], 0.15)} ({g['pct']:+.2f}%, "
                      f"{g['change']:+,.1f} pts)**: NIFTY's own future, trading now: the best read of the open.")
    us, fut, asia = avg(["^GSPC", "^IXIC", "^DJI"]), avg(["ES=F", "NQ=F"]), avg(["^N225", "^HSI", "^KS11", "000001.SS"])
    # The live ones count most: US futures (trading through the night) 3, Asia and the US close 2, the rest 1.
    for name, v, why, weight in (("US closed", us, "sets the overnight mood", 2),
                                 ("US futures are", fut, "how the US is trading now", 3),
                                 ("Asia is", asia, "open before India: the closest read of the open", 2)):
        if v is None:
            continue
        d = 0 if abs(v) < FLAT_DEFAULT else (1 if v > 0 else -1)
        score += d * weight
        points.append(f"{'🟢' if d > 0 else '🔴' if d < 0 else '⚪'} **{name} {word(v)} ({v:+.2f}% average)**: {why}.")
    for s, good_up, text in (
            ("BZ=F", False, "India imports most of its oil: cheaper crude helps (inflation, rupee, OMC / paint / airline "
                            "stocks), dearer hurts"),
            ("DX-Y.NYB", False, "a stronger dollar pulls FII money out of emerging markets like India"),
            ("^TNX", False, "higher US yields make US bonds more attractive than Indian stocks for FIIs"),
            ("INR=X", False, "a weaker rupee (USD / INR up) hurts FII returns: they sell; IT and pharma exporters gain"),
            ("^VIX", False, "the US fear gauge: a jump means risk-off worldwide")):
        v = pct(s)
        if v is None:
            continue
        d = direction(s, v)
        good = -d if not good_up else d
        score += good
        name = next(n for rows in MARKETS.values() for sym, n, _ in rows if sym == s)
        points.append(f"{'🟢' if good > 0 else '🔴' if good < 0 else '⚪'} **{name} {word(v, FLAT.get(s, FLAT_DEFAULT))} "
                      f"({v:+.2f}%, {q[s]['price']:,.2f})**: {text}.")
    return points, score


def mood(score: int) -> str:
    return ("🟢 **Positive** cues for India's open" if score >= 3 else "🔴 **Negative** cues for India's open"
            if score <= -3 else "⚪ **Mixed / neutral** cues for India's open")


def gift_chart(g: dict | None) -> None:
    """GIFT Nifty's own chart as the app draws a stock's: daily (and weekly) candles from NSE IX's bhavcopy (about
    300 days) with today's live candle, SMA 8 / 20 / 50, the volume profile levels and CPRs worked out from them."""
    import cash_stocks
    import pre_open_page as pop

    st.markdown("**📈 GIFT Nifty chart** (daily candles from NSE IX)")
    today = datetime.now(IST).date()
    bars = list(gift_daily(today.isoformat()))
    if g and g["price"] and g["open"] and (not bars or datetime.fromtimestamp(bars[-1][0], IST).date() < today):
        start = int(datetime.combine(today, datetime.min.time(), IST).replace(hour=9).timestamp())
        bars.append((start, g["open"], max(g["high"], g["price"]), min(g["low"] or g["price"], g["price"]),
                     g["price"], 0))  # today so far (its volume isn't known until the bhavcopy)
    if not bars:
        st.caption("No GIFT Nifty candles saved yet.")
        return
    ohlc = [tuple(b[:5]) for b in bars]
    feed = {"tfs": ["D", "W"], "bars": lambda tf: pop.week_bars(ohlc) if tf == "W" else ohlc,
            "row": cash_stocks.profile_row("GIFT NIFTY", [b for b in bars if b[5]]),
            "cprs": cash_stocks.cprs(bars, today), "volume": lambda: bars, "volume_unit": "contracts",
            "note": "GIFT Nifty: NSE IX's daily bhavcopy, the most traded NIFTY future each day (normally the near "
                    "month), and today's candle so far from its market watch; the volume profile from the daily "
                    "candles (each day's volume spread over its range)."}
    pop.show_chart(["GIFT NIFTY"], {}, {}, key="gift-nifty", stock="GIFT NIFTY", start_tf="D", feed=feed)


def gift_at9_table() -> None:
    """GIFT Nifty at 9 AM each day (saved by the 9:01 run), what it implied for NIFTY's open and NIFTY's actual
    open: how well GIFT calls the open."""
    import dhan_data
    import gift_nifty
    import pre_open_page as pop

    saved = gift_saved(gift_nifty.AT9)
    if not saved:
        st.caption("GIFT Nifty at 9 AM: saved by the 9:01 run from the next trading morning.")
        return
    try:
        opens = {datetime.fromtimestamp(b[0], IST).date().isoformat(): b[1]
                 for b in pop.index_bars("NIFTY", "D", pop.cs.bucket(15))}
    except (dhan_data.DhanError, OSError, ValueError):
        opens = {}
    rows = []
    for day, v in sorted(saved.items(), reverse=True):
        implied = v["nifty_prev"] * (1 + v["pct"] / 100) if v.get("nifty_prev") else None
        actual = opens.get(day)
        rows.append({"Day": f"{date.fromisoformat(day):%a %d %b}", "Saved": v.get("saved"),
                     "GIFT at 9 AM": v["price"], "GIFT %": v["pct"], "NIFTY prev close": v.get("nifty_prev"),
                     "Implied open": round(implied) if implied else None,
                     "NIFTY open": actual, "Miss (pts)": round(actual - implied) if actual and implied else None})
    import pandas as pd

    st.markdown("**🕘 GIFT Nifty at 9 AM vs NIFTY's open**")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={"GIFT %": st.column_config.NumberColumn(format="%+.2f%%"),
                                "GIFT at 9 AM": st.column_config.NumberColumn(format="%.1f"),
                                "NIFTY prev close": st.column_config.NumberColumn(format="%.1f"),
                                "NIFTY open": st.column_config.NumberColumn(format="%.1f")})
    st.caption("Implied open: NIFTY's previous close moved by GIFT's % change at 9 AM. Miss: NIFTY's actual open "
               "minus that; small misses mean GIFT called the open well.")


def show_gift() -> None:
    """GIFT NIFTY tab: the live GIFT Nifty price, what it implies for NIFTY's open, the US futures and Asia beside
    it, and the latest GIFT Nifty headlines."""
    g = gift()
    if not g:
        gift.clear()
        st.warning("NSE IX's GIFT Nifty price couldn't be read just now.")
    else:
        m = st.columns(4)
        try:  # the near-month future's expiry (e.g. 29-Dec-2026): named by its month, not shown as a date
            contract = f"{datetime.strptime(g['expiry'], '%d-%b-%Y'):%b} future"
        except (TypeError, ValueError):
            contract = "near-month future"
        m[0].metric(f"GIFT Nifty ({contract})", f"{g['price']:,.1f}", f"{g['change']:+,.1f} ({g['pct']:+.2f}%)",
                    help=f"The NIFTY {contract} traded at GIFT City, expiring {g['expiry']}. "
                         f"vs its previous close {g['prev']:,.1f}; last trade {g['at']} IST. Open {g['open']:,.1f}, "
                         f"high {g['high']:,.1f}, low {g['low']:,.1f}")
        if g["nifty"]:
            implied = g["nifty"] * (1 + g["pct"] / 100)
            m[1].metric(f"NIFTY last close ({g['nifty_day']})", f"{g['nifty']:,.2f}")
            m[2].metric("Implied NIFTY open", f"{implied:,.0f}", f"{implied - g['nifty']:+,.0f} pts",
                        help="NIFTY's last close moved by GIFT Nifty's % change since its own previous close")
            gap = implied - g["nifty"]
            st.markdown(f"**Read:** GIFT Nifty is **{g['pct']:+.2f}%**, so NIFTY may open **around {implied:,.0f}** "
                        f"(**{gap:+,.0f} pts**): " + ("a flat open." if abs(g["pct"]) < 0.15 else
                                                      "a gap-up open." if gap > 0 else "a gap-down open.")
                        + " GIFT Nifty trades almost round the clock, so the nearer 9:15, the better it predicts.")
        m[3].metric("GIFT Nifty range today", f"{g['high'] - g['low']:,.0f} pts",
                    help=f"High {g['high']:,.1f} − low {g['low']:,.1f}")
    q = quotes()
    shown = [(s, n, q[s]) for s, n, _ in MARKETS["🇺🇸 US futures (live)"] + MARKETS["🌏 Asia"] if s in q]
    if shown:
        st.caption("Backing it up: US futures and Asia, now")
        cols = st.columns(len(shown))
        for col, (s, n, v) in zip(cols, shown):
            col.metric(n, f"{v['price']:,.0f}", f"{v['pct']:+.2f}%",
                       help=f"vs the previous close {v['prev']:,.2f}; as of {v['at']:%a %d %b %H:%M} IST")
    gift_chart(g)
    gift_at9_table()
    news = [n for n in headlines(hours=24, most=60) if "gift nifty" in n["title"].lower()]
    if news:
        st.markdown("**📰 GIFT Nifty headlines**")
        for n in news[:6]:
            st.markdown(f"- [{n['title']}]({n['link']}) · *{n['source']}, {n['at']:%a %H:%M}*")
    st.caption("GIFT Nifty: the NIFTY near-month future on NSE International Exchange (GIFT City), from its public "
               "market watch, read again every minute (refresh the page).")


def show_global() -> None:
    """Global news tab: the important news highlighted, the mood for India's open, what each cue says, every market,
    and all the news, each headline read for what it means for Indian stocks."""
    with st.spinner("Headlines..."):
        news = headlines(most=30)
    if not news:
        headlines.clear()
    now = datetime.now(IST)
    read = [(n, news_read(n, now)) for n in news]
    top_row = st.columns([3, 1], vertical_alignment="bottom")
    limit = top_row[1].number_input("Highlight at importance", 1, 10, NEWS_IMPORTANT, key="global-news-limit",
                                    help="Headlines scoring this or more (out of 10) are highlighted at the top")
    big = sorted([x for x in read if x[1]["importance"] >= limit], key=lambda x: (-x[1]["importance"], -x[0]["at"].timestamp()))
    top_row[0].markdown(f"#### 🚨 Important news ({len(big)})" if big else
                        f"#### 🚨 Important news: none scoring {limit} or more")
    for n, r in big:
        box = st.success if r["side"] > 0 else st.error if r["side"] < 0 else st.warning
        box(f"**[{n['title']}]({n['link']})**  \n"
            f"{news_side(r['side'])} · importance **{r['importance']}/10** · {' · '.join(r['topics'])} · "
            f"*{n['source']}, {n['at']:%a %H:%M}*  \n"
            f"**Why it matters:** {r['meaning']}.", icon="🟢" if r["side"] > 0 else "🔴" if r["side"] < 0 else "⚠️")
    with st.spinner("Global markets..."):
        q = quotes()
    if not q:
        quotes.clear()
        st.caption("Global markets couldn't be read just now.")
    else:
        points, score = reading(q, gift())
        st.markdown(f"{mood(score)} (score {score:+d}: good cues minus bad; GIFT Nifty counts 4, US futures 3, Asia "
                    "and the US close 2, the rest 1).")
        with st.expander("What each cue says", expanded=True):
            st.markdown("  \n".join(points) + "  \n*A starting mood, not a forecast: the first 15-30 minutes of "
                        "trading decide the day.*")
        with st.expander("📊 All the markets"):
            for group, rows in MARKETS.items():
                shown = [(s, n, g, q[s]) for s, n, g in rows if s in q]
                if not shown:
                    continue
                st.caption(group + " · green = good for Indian stocks")
                cols = st.columns(5)
                for col, (s, n, g, v) in zip(cols, shown):
                    col.metric(n, f"{v['price']:,.2f}", f"{v['pct']:+.2f}%",
                               delta_color="inverse" if g < 0 else "off" if g == 0 else "normal",
                               help=f"vs the previous close {v['prev']:,.2f}; as of {v['at']:%a %d %b %H:%M} IST")
    with st.expander(f"📰 All market news that can move Indian stocks (last 18 hours, {len(news)})", expanded=True):
        if not news:
            st.caption("No headlines could be read just now.")
        for n, r in read:
            mark = "**" if r["importance"] >= limit else ""
            st.markdown(f"- {news_side(r['side'])[:1]} {mark}[{n['title']}]({n['link']}){mark} · "
                        f"*{n['source']}, {n['at']:%a %H:%M}*  \n"
                        + (f"  <small>{r['importance']}/10 · {' · '.join(r['topics'])}: {r['meaning']}</small>"
                           if r["topics"] else f"  <small>{r['importance']}/10</small>"), unsafe_allow_html=True)
    with st.expander("📖 How the news is read"):
        st.caption("From ET Markets, Livemint, CNBC and BBC, kept when about rates, inflation, oil, the dollar, rupee, "
                   "China, trade, wars, global indices, FIIs or the RBI; newest first. Each headline is read from its "
                   "words alone (no AI): its topics, what the main one means for Indian stocks, and which way it "
                   "points: 🟢 likely good, 🔴 likely bad, ⚪ unclear (e.g. \"crude falls\" 🟢, \"rupee hits record "
                   "low\" 🔴). Importance out of 10: the main topic (war, Fed, RBI, FII flows, tariffs 6; oil, rupee, "
                   "dollar, US yields, inflation 4; China, global and Indian markets, tech 2), +1 for more than one "
                   "topic, +2 for strong words (crash, plunge, record, sell-off...), +1 for a move of 2% or more, +1 "
                   "when in the last 3 hours. Those at the importance chosen or more are highlighted at the top. "
                   "A reading of words, not a forecast: open the story before acting on it.")


# India VIX: NIFTY's expected volatility over the next 30 days, % a year (from NIFTY option prices). Read against
# its own last year: the percentile says how fearful the market is now, the 5-day change which way it's heading.
VIX_UP = 10.0  # % in 5 trading days: rising (or falling, below -VIX_UP)


@st.cache_data(ttl=5 * 60, show_spinner=False)
def india_vix() -> dict | None:
    """{"price", "prev", "pct" (today's change), "week" (% over 5 days), "rank" (percentile of the last year's
    closes), "low", "high", "nifty", "move" (NIFTY's 1-day expected move, points)} or None."""
    try:
        reply = requests.get(YAHOO.format(quote("^INDIAVIX", safe="")), params={"interval": "1d", "range": "1y"},
                             headers=HEADERS, timeout=15)
        result = reply.json()["chart"]["result"][0]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return None
    bars = [(t, c) for t, c in zip(result.get("timestamp") or [], result["indicators"]["quote"][0].get("close") or [])
            if c is not None]
    closes = [c for _, c in bars]
    price = result["meta"].get("regularMarketPrice") or (closes[-1] if closes else None)
    if len(closes) < 30 or not price:
        return None
    now = datetime.fromtimestamp(result["meta"].get("regularMarketTime", bars[-1][0]), IST).date()
    today_bar = datetime.fromtimestamp(bars[-1][0], IST).date() == now  # the last bar is today's (live) one
    prev, week = (closes[-2], closes[-6]) if today_bar else (closes[-1], closes[-5])
    nifty = quote_of("^NSEI")
    return {"price": price, "prev": prev, "pct": 100 * (price / prev - 1), "week": 100 * (price / week - 1),
            "rank": 100 * sum(c <= price for c in closes) / len(closes), "low": min(closes), "high": max(closes),
            "nifty": nifty["price"] if nifty else None,
            "move": nifty["price"] * price / 100 / 365 ** 0.5 if nifty else None,
            "at": datetime.fromtimestamp(result["meta"].get("regularMarketTime", 0), IST)}


def vix_reading(v: dict) -> str:
    rank, week = v["rank"], v["week"]
    rising, falling = week >= VIX_UP, week <= -VIX_UP
    if rank <= 30:
        return ("Calm but waking up: low VIX that's rising often comes before a bigger move. Keep stops a bit "
                "wider; options are still cheap to buy." if rising else
                "Calm: smaller daily ranges, trends tend to drift. Options are cheap to buy, poor to sell.")
    if rank >= 70:
        return ("Fear rising: expect big swings both ways. Smaller size, wider stops; options are expensive."
                if rising else
                "Fear easing: falling from a high VIX often comes near a market low, and rallies hold better."
                if falling else "High fear: big swings both ways. Smaller size, wider stops; options are expensive.")
    return ("Normal, but rising: swings are getting bigger." if rising else
            "Normal, and easing: swings are getting smaller." if falling else "Normal: usual swings.")


def show_vix() -> None:
    """The India VIX card: the level, its change, where it sits in its last year, NIFTY's expected day move."""
    v = india_vix()
    if not v:
        st.caption("India VIX couldn't be read right now.")
        return
    m = st.columns(3)
    m[0].metric("India VIX", f"{v['price']:.2f}", f"{v['pct']:+.1f}% today", delta_color="inverse",
                help="NIFTY's expected volatility over the next 30 days, % a year, from NIFTY's option prices. "
                     "Rising means fear (inverse colours: up is red).")
    m[1].metric("5-day change", f"{v['week']:+.1f}%", delta_color="off")
    if v["move"]:
        m[2].metric("NIFTY's expected day move", f"±{v['move']:.0f} pts", f"±{v['price'] / 365 ** 0.5:.2f}%",
                    delta_color="off", help="VIX ÷ √365 of NIFTY: about 2 days in 3 stay inside it.")
    st.caption(f"📉 **{vix_reading(v)}** · as of {v['at']:%a %d %b %H:%M} IST")


def breadth_reading(b) -> list[str]:
    """Point-wise reading of nse_daily.breadth's table (the last day against BREADTH_DAYS)."""
    last, first = b.iloc[-1], b.iloc[0]
    above = last["Above SMA50 %"]
    out = [("Broad strength, but stretched: most stocks are above their SMA 50, so fresh upside is harder."
            if above >= 70 else "Healthy: most stocks are above their SMA 50." if above >= 50 else
            "Weak: most stocks are below their SMA 50; rallies need care." if above >= 30 else
            "Washed out: few stocks above their SMA 50; sharp bounces are likely.")]
    ad = last["A/D"]
    if ad is not None and ad == ad:
        if ad < 0.5:
            out.append(f"The last day was broad selling: {last['Declines']} stocks fell, {last['Advances']} rose.")
        elif ad > 2:
            out.append(f"The last day was broad buying: {last['Advances']} stocks rose, {last['Declines']} fell.")
    if first["NIFTY"] and last["NIFTY"]:
        nifty = 100 * (last["NIFTY"] / first["NIFTY"] - 1)
        moved = above - first["Above SMA50 %"]
        if nifty >= 1 and moved <= -5:
            out.append(f"⚠️ Narrow rally: NIFTY {nifty:+.1f}% over these days while stocks above SMA 50 fell "
                       f"{moved:+.0f} pts. Fewer stocks carry it; breakouts are less reliable.")
        elif nifty <= -1 and moved >= 5:
            out.append(f"Hidden strength: NIFTY {nifty:+.1f}% while stocks above SMA 50 rose {moved:+.0f} pts. "
                       "Stocks are holding up better than the index.")
        else:
            out.append(f"NIFTY {nifty:+.1f}% over these days, stocks above SMA 50 {moved:+.0f} pts: breadth is "
                       "in step with the index.")
    return out


def show_breadth() -> None:
    """The NIFTY 500's breadth: advances / declines, % above SMA 20 / 50 (with the change over the window), a line
    chart of the last days and a point-wise reading."""
    import nse_daily

    try:
        with st.spinner("Reading the NIFTY 500's breadth from NSE..."):
            b = nse_daily.breadth(datetime.now(IST).date().isoformat())
    except Exception as e:
        st.caption(f"Market breadth couldn't be read: {e}")
        return
    if b.empty:
        st.caption("Market breadth couldn't be read from NSE right now.")
        return
    last, first = b.iloc[-1], b.iloc[0]
    st.markdown(f"**📊 Market breadth (NIFTY 500)** · {last['Day']:%a %d %b}")
    m = st.columns(4)
    m[0].metric("Advances / declines", f"{last['Advances']} / {last['Declines']}",
                f"A/D {last['A/D']:.2f}" if last["A/D"] == last["A/D"] and last["A/D"] is not None else None,
                delta_color="off", help="Stocks closing up / down on the day. A/D above 1: more rising than falling.")
    m[1].metric("Above SMA 20", f"{last['Above SMA20 %']:.0f}%", f"{last['Above SMA20 %'] - first['Above SMA20 %']:+.0f} pts",
                help=f"Of the NIFTY 500, closing above their 20-day average; the change over {len(b)} days.")
    m[2].metric("Above SMA 50", f"{last['Above SMA50 %']:.0f}%", f"{last['Above SMA50 %'] - first['Above SMA50 %']:+.0f} pts",
                help="Above 70 broad strength, 50-70 healthy, 30-50 weak, under 30 washed out.")
    if first["NIFTY"] and last["NIFTY"]:
        m[3].metric("NIFTY", f"{last['NIFTY']:,.0f}", f"{100 * (last['NIFTY'] / first['NIFTY'] - 1):+.1f}%",
                    help=f"Over the same {len(b)} days: compare with the breadth change.")
    for line in breadth_reading(b):
        st.markdown(f"- {line}")
    with st.expander(f"The last {len(b)} days"):
        st.line_chart(b.set_index("Day")[["Above SMA20 %", "Above SMA50 %"]], height=220)
