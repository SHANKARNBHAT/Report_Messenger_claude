"""
Commodities and sectors (Pre open page): how the commodities that drive Indian sectors moved over the last 1, 3 and
5 months, which sectors and stocks each one helps or hurts, the NSE sector indices over the same spans (and against
NIFTY), the sectors to keep an eye on, and each sector's news of the last 5 months (Google News, public RSS).
Prices: Yahoo's daily candles (no login).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.parse import quote, quote_plus
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

IST = ZoneInfo("Asia/Kolkata")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
HEADERS = {"User-Agent": "Mozilla/5.0"}
SPANS = {"1M": 21, "3M": 63, "5M": 105}  # trading days back

# Yahoo symbol, name, a rise helps, a rise hurts, the sector to search the news for
COMMODITIES = [
    ("BZ=F", "Brent crude", "Upstream oil (ONGC, OIL)",
     "Oil marketing (BPCL, HPCL, IOC), paints (ASIANPAINT, BERGEPAINT), aviation (INDIGO), tyres (MRF, APOLLOTYRE)",
     "India oil marketing companies crude"),
    ("NG=F", "Natural gas", "Gas producers (ONGC, OIL)",
     "City gas (IGL, MGL, GUJGASLTD), fertilisers (CHAMBLFERT, COROMANDEL)", "India city gas distribution stocks"),
    ("GC=F", "Gold", "Gold lenders (MUTHOOTFIN, MANAPPURAM), jewellers' inventory (TITAN, KALYANKJIL)",
     "Jewellery demand (volumes)", "India gold price jewellery stocks"),
    ("SI=F", "Silver", "Silver producer (HINDZINC)", "", "Hindustan Zinc silver price"),
    ("HG=F", "Copper", "Copper producers (HINDCOPPER, VEDL)", "Cables and wires (POLYCAB, KEI, HAVELLS)",
     "India copper price stocks"),
    ("ALI=F", "Aluminium", "Aluminium producers (HINDALCO, NATIONALUM, VEDL)", "", "India aluminium Hindalco NALCO"),
    ("TIO=F", "Iron ore", "Iron ore miner (NMDC)", "Steelmakers' costs", "India iron ore NMDC price"),
    ("HRC=F", "Steel (HRC, US)", "Steelmakers (TATASTEEL, JSWSTEEL, SAIL, JINDALSTEL)",
     "Steel users (autos, capital goods)", "India steel prices stocks"),
    ("CT=F", "Cotton", "", "Textiles (ARVIND, TRIDENT, WELSPUNLIV, KPRMILL)", "India cotton prices textile stocks"),
    ("SB=F", "Sugar", "Sugar mills (BALRAMCHIN, EIDPARRY, TRIVENI)", "", "India sugar stocks prices"),
    ("ZW=F", "Wheat", "", "Packaged food (BRITANNIA, NESTLEIND)", "India wheat prices FMCG"),
]
SECTORS = [("^NSEBANK", "Bank"), ("^CNXPSUBANK", "PSU Bank"), ("^CNXIT", "IT"), ("^CNXPHARMA", "Pharma"),
           ("^CNXAUTO", "Auto"), ("^CNXFMCG", "FMCG"), ("^CNXMETAL", "Metal"), ("^CNXENERGY", "Energy"),
           ("^CNXREALTY", "Realty"), ("^CNXINFRA", "Infra"), ("^CNXPSE", "PSE"), ("^CNXCONSUM", "Consumption")]
BENCH = "^NSEI"
# Watch: a commodity that moved WATCH_3M % in 3 months or WATCH_1M % in one; a sector WATCH_REL % ahead of or
# behind NIFTY over 3 months.
WATCH_3M, WATCH_1M, WATCH_REL = 10.0, 7.0, 5.0


def closes(symbol: str) -> list[float]:
    try:
        reply = requests.get(YAHOO.format(quote(symbol, safe="")), params={"interval": "1d", "range": "6mo"},
                             headers=HEADERS, timeout=20)
        result = reply.json()["chart"]["result"][0]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return []
    return [c for c in result["indicators"]["quote"][0].get("close") or [] if c is not None]


def changes(series: list[float]) -> dict[str, float | None]:
    out = {"Price": series[-1] if series else None}
    for span, back in SPANS.items():
        out[span] = round(100 * (series[-1] / series[-1 - back] - 1), 1) if len(series) > back else None
    return out


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def moves() -> dict[str, dict]:
    symbols = [c[0] for c in COMMODITIES] + [s for s, _ in SECTORS] + [BENCH]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(closes, symbols))
    return {s: changes(c) for s, c in zip(symbols, got) if len(c) > 2}


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def news(query: str, days: int = 150, most: int = 12, edition: str = "IN") -> list[dict]:
    """Google News headlines for `query` over the last `days`, newest first; `edition` IN (Indian news) or US
    (world news)."""
    url = (f"https://news.google.com/rss/search?q={quote_plus(query)}+when:{days}d&hl=en-{edition}&gl={edition}"
           f"&ceid={edition}:en")
    try:
        root = ET.fromstring(requests.get(url, headers=HEADERS, timeout=20).content)
    except (requests.RequestException, ET.ParseError):
        return []
    out = []
    for it in root.iter("item"):
        try:
            when = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(IST)
        except (TypeError, ValueError):
            continue
        title = re.sub(r"\s+", " ", it.findtext("title") or "").strip()
        out.append({"title": title, "link": (it.findtext("link") or "").strip(), "at": when})
    return sorted(out, key=lambda i: i["at"], reverse=True)[:most]


def commodity_points(m: dict[str, dict]) -> list[str]:
    points = []
    for sym, name, helps, hurts, _ in COMMODITIES:
        v = m.get(sym)
        if not v or v["3M"] is None:
            continue
        big3, big1 = abs(v["3M"]) >= WATCH_3M, v["1M"] is not None and abs(v["1M"]) >= WATCH_1M
        if not (big3 or big1):
            continue
        up = (v["3M"] if big3 else v["1M"]) > 0
        gain, lose = (helps, hurts) if up else (hurts, helps)
        points.append(f"{'📈' if up else '📉'} **{name} {'up' if up else 'down'} {v['3M']:+.1f}% in 3 months** "
                      f"({v['1M']:+.1f}% in 1): " + (f"🟢 good for {gain}" if gain else "")
                      + ("; " if gain and lose else "") + (f"🔴 bad for {lose}" if lose else "") + ".")
    return points


def sector_points(m: dict[str, dict]) -> list[str]:
    points = []
    bench = (m.get(BENCH) or {}).get("3M")
    if bench is not None:
        for sym, name in SECTORS:
            v = m.get(sym)
            if not v or v["3M"] is None:
                continue
            rel = v["3M"] - bench
            if abs(rel) >= WATCH_REL:
                points.append(f"{'🟢' if rel > 0 else '🔴'} **NIFTY {name} {'leading' if rel > 0 else 'lagging'}**: "
                              f"{v['3M']:+.1f}% in 3 months vs NIFTY {bench:+.1f}% ({rel:+.1f} pts).")
    return points


PCT = {s: st.column_config.NumberColumn(s, format="%+.1f%%") for s in SPANS}


def _moves() -> dict[str, dict] | None:
    with st.spinner("Commodities and sector indices..."):
        m = moves()
    if not m:
        moves.clear()
        st.caption("Couldn't read the prices just now.")
    return m or None


def _news_picker(topics: dict[str, str], key: str, edition: str) -> None:
    pick = st.selectbox("Headlines for", list(topics), index=None, placeholder="Pick one", key=key)
    if pick:
        with st.spinner("Headlines..."):
            got = news(topics[pick], edition=edition)
        if not got:
            st.caption("No headlines found.")
        for n in got:
            st.markdown(f"- [{n['title']}]({n['link']}) · *{n['at']:%d %b %Y}*")


def show_global() -> None:
    """Sector news → Global: the world commodity prices that drive Indian sectors, which sectors and stocks each
    helps or hurts, and the world news about each."""
    m = _moves()
    if not m:
        return
    points = commodity_points(m)
    st.markdown("**👀 Keep an eye on**  \n" + ("  \n".join(points) if points else
                f"No commodity moved {WATCH_3M:g}% in 3 months or {WATCH_1M:g}% in 1."))
    st.markdown("**Commodities: last 1, 3 and 5 months**")
    rows = [{"Commodity": name, **m[sym], "A rise helps": helps, "A rise hurts": hurts}
            for sym, name, helps, hurts, _ in COMMODITIES if sym in m]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config=PCT | {"Price": st.column_config.NumberColumn(format="%.2f")})
    st.markdown("**📰 World news (last 5 months)**")
    _news_picker({name: f"{name.split(' (')[0]} prices" for _, name, _, _, _ in COMMODITIES}, "sector-news-global", "US")
    st.caption(f"1M / 3M / 5M: change over the last {', '.join(str(d) for d in SPANS.values())} trading days "
               "(Yahoo). Global futures prices (steel: US Midwest HRC): a guide to direction, not Indian prices. "
               "News: Google News (world edition), newest first.")


def show_local() -> None:
    """Sector news → Local: the NSE sector indices over 1, 3 and 5 months against NIFTY, the leaders and laggards,
    and Indian news about each sector and the commodities' effect on Indian stocks."""
    m = _moves()
    if not m:
        return
    points = sector_points(m)
    st.markdown("**👀 Leading and lagging sectors**  \n" + ("  \n".join(points) if points else
                f"No sector {WATCH_REL:g} pts ahead of or behind NIFTY over 3 months."))
    st.markdown("**NSE sector indices: last 1, 3 and 5 months**")
    bench = m.get(BENCH, {})
    rows = [{"Sector": f"NIFTY {name}", **m[sym],
             "3M vs NIFTY": round(m[sym]["3M"] - bench["3M"], 1) if m[sym]["3M"] is not None
             and bench.get("3M") is not None else None} for sym, name in SECTORS if sym in m]
    if bench:
        rows.append({"Sector": "NIFTY 50", **bench, "3M vs NIFTY": 0.0})
    st.dataframe(pd.DataFrame(rows).sort_values("3M vs NIFTY", ascending=False), hide_index=True, width="stretch",
                 column_config=PCT | {"Price": st.column_config.NumberColumn("Level", format="%.0f"),
                                      "3M vs NIFTY": st.column_config.NumberColumn(format="%+.1f pts")})
    st.markdown("**📰 Indian sector news (last 5 months)**")
    topics = {f"NIFTY {name} sector": f"India {name} sector stocks" for _, name in SECTORS}
    topics |= {f"{name} → Indian stocks": query for _, name, _, _, query in COMMODITIES}
    _news_picker(topics, "sector-news-local", "IN")
    st.caption("Sector indices: NSE's, from Yahoo. News: Google News (India edition), newest first.")
