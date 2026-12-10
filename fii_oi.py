"""
FII long / short in index futures, from NSE's daily participant-wise open interest (public, no login):
https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_DDMMYYYY.csv, published each trading
evening (about 6-8 PM IST), so at the Pre open it describes the last trading day. Also the other participants
(Client, shown as Retail: retail and other non-institutions; DII; Pro = brokers' own trading) for comparison.
"""

from __future__ import annotations

import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import requests
import streamlit as st

URL = "https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_{:%d%m%Y}.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36", "Accept": "text/csv,*/*"}
PARTIES = ("FII", "DII", "Client", "Pro")
LABELS = {"Client": "Retail"}  # NSE's "Client": retail and other non-institutional traders


def parse(text: str) -> dict[str, dict[str, int]]:
    """party -> {"long", "short"} index futures contracts, and the index options too ("call_long" ...)."""
    rows = list(csv.reader(io.StringIO(text)))
    head = next(i for i, r in enumerate(rows) if r and r[0].strip() == "Client Type")
    cols = [c.strip() for c in rows[head]]
    out = {}
    for r in rows[head + 1:]:
        if r and r[0].strip() in PARTIES:
            v = {c: int(float(x)) for c, x in zip(cols[1:], r[1:]) if x.strip()}
            out[r[0].strip()] = {"long": v["Future Index Long"], "short": v["Future Index Short"],
                                 "call_long": v["Option Index Call Long"], "put_long": v["Option Index Put Long"],
                                 "call_short": v["Option Index Call Short"], "put_short": v["Option Index Put Short"]}
    return out


def day_file(day: date) -> dict | None:
    """A day's figures, or None (no file: a holiday, a weekend or not published yet)."""
    try:
        reply = requests.get(URL.format(day), headers=HEADERS, timeout=15)
    except requests.RequestException:
        return None
    if reply.status_code != 200 or "Client Type" not in reply.text:
        return None
    try:
        return parse(reply.text)
    except (StopIteration, KeyError, ValueError):
        return None


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def history(today: str, days: int = 10) -> list[tuple[str, dict]]:
    """The last `days` trading days' figures before or on `today`, oldest first: [(ISO day, figures)]."""
    end = date.fromisoformat(today)
    wanted = [end - timedelta(days=k) for k in range(days * 2 + 6)]
    wanted = [d for d in wanted if d.weekday() < 5]
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(day_file, wanted))
    found = [(d.isoformat(), g) for d, g in zip(wanted, got) if g]
    return sorted(found)[-days:]


def long_pct(p: dict) -> float:
    total = p["long"] + p["short"]
    return 100 * p["long"] / total if total else 0.0


def lakh(n: float, sign: bool = True) -> str:
    """Contracts in lakhs: -87,516 -> "-0.88 L"."""
    return f"{n / 1e5:{'+' if sign else ''}.2f} L"


def band(pct: float) -> str:
    return ("heavily short (bearish)" if pct < 30 else "leaning short" if pct < 45 else "balanced"
            if pct <= 55 else "leaning long" if pct < 65 else "heavily long (bullish)")


def reading(days: list[tuple[str, dict]]) -> list[str]:
    """The steps to read the table, each with what the latest figures say (markdown lines)."""
    (day, last), first = days[-1], days[0][1]
    prev = days[-2][1] if len(days) > 1 else None
    fii, client = last["FII"], last["Client"]
    pct, net = long_pct(fii), fii["long"] - fii["short"]
    steps = [f"**1. Level: where FIIs stand.** FII long % below 30 = heavily short, 30-45 leaning short, 45-55 "
             f"balanced, 55-65 leaning long, above 65 heavily long. **Now {pct:.1f}%: {band(pct)}.**"]
    if prev:
        d1 = pct - long_pct(prev["FII"])
        d10 = pct - long_pct(first["FII"])
        steps.append(f"**2. Direction: more important than the level.** Rising = FIIs covering shorts or adding longs "
                     f"(supportive); falling = adding shorts (pressure). **Now {d1:+.1f} pts on the day, {d10:+.1f} pts over "
                     f"the {len(days)} days: " + ("turning up" if d1 > 0 and d10 > 0 else "still falling" if d1 < 0 and d10 < 0
                                                    else "mixed, no clear turn yet") + ".**")
        dn = net - (prev["FII"]["long"] - prev["FII"]["short"])
        steps.append(f"**3. FII net contracts: the size behind it.** Net = long − short contracts (L = lakh); a change "
                     f"of 0.10 L+ in a day is a big move. **Now {lakh(net)} ({lakh(dn)} on the day): "
                     + ("shorts reduced" if dn > 0 else "shorts added" if dn < 0 else "unchanged") + ".**")
    puts, calls = fii["put_long"] - fii["put_short"], fii["call_long"] - fii["call_short"]
    steps.append("**4. FII index options: their protection and bets.** Puts long − short above 0 = FIIs hold more puts "
                 "than they wrote (hedging, or betting on a fall); calls long − short below 0 = they wrote more calls than "
                 f"they hold (they don't expect a big rally). **Now puts {lakh(puts)}, calls {lakh(calls)}: "
                 + ("bearish / hedged on both sides" if puts > 0 and calls < 0 else "bullish lean" if puts < 0 and calls > 0
                    else "mixed") + ".**")
    cl = long_pct(client)
    steps.append(f"**5. Retail vs FII.** Retail usually sits on the other side of FIIs; when retail is very "
                 f"long and FIIs very short, the FIIs are usually the ones followed. **Now Retail {cl:.1f}% long vs FII "
                 f"{pct:.1f}%: " + ("opposite sides" if (cl - 50) * (pct - 50) < 0 else "same side") + ".**")
    steps.append("**6. Extremes: watch for the turn.** Very short (FII long % around 20-25) is crowded: a short-covering "
                 "rally can be sharp. The signal is the FII long % rising for 2-3 days in a row with net shorts "
                 "falling, not the level alone. "
                 + ("**Now: crowded short, so a 2-3 day rise in the table would be the early sign.**" if pct < 27
                    else "**Now: not at an extreme.**" if 27 <= pct <= 70 else "**Now: crowded long, watch for a fall.**"))
    steps.append("*Index futures (NIFTY, BANKNIFTY ...) from NSE's participant-wise open interest, published each "
                 "evening; long % = long ÷ (long + short). Retail = NSE's Client category (retail and other non-institutional traders); Pro = brokers' own trading. A positioning read, not a "
                 "trade signal: confirm with price (SMAs, levels).*")
    return steps


def show(today: str) -> None:
    """The FII index futures long % (and long / short ratio, net contracts) with the change from the day before,
    and a table of the last 10 trading days for FII, DII, Client and Pro."""
    days = history(today)
    if not days:
        history.clear()  # not kept: the next visit tries again
        st.caption("FII long / short: NSE's participant open interest couldn't be read just now.")
        return
    (day, last), prev = days[-1], (days[-2][1] if len(days) > 1 else None)
    fii = last["FII"]
    pct, ratio, net = long_pct(fii), fii["long"] / fii["short"] if fii["short"] else float("inf"), fii["long"] - fii["short"]
    m = st.columns(4)
    m[0].metric(f"FII index futures long % ({date.fromisoformat(day):%d %b})", f"{pct:.1f}%",
                f"{pct - long_pct(prev['FII']):+.1f} pts" if prev else None)
    m[1].metric("FII long / short ratio", f"{ratio:.2f}",
                f"{ratio - prev['FII']['long'] / prev['FII']['short']:+.2f}" if prev and prev["FII"]["short"] else None)
    m[2].metric("FII net index futures (contracts)", lakh(net),
                lakh(net - (prev['FII']['long'] - prev['FII']['short'])) if prev else None,
                help=f"{net:+,} contracts: long − short (L = lakh)")
    client = long_pct(last["Client"])
    m[3].metric("Retail long %", f"{client:.1f}%",
                f"{client - long_pct(prev['Client']):+.1f} pts" if prev else None, delta_color="off")
    with st.expander("FII / DII / Client / Pro index futures: last 10 trading days"):
        import pandas as pd

        table = pd.DataFrame([{"Day": f"{date.fromisoformat(d):%a %d %b}",
                               **{f"{LABELS.get(p, p)} long %": round(long_pct(g[p]), 1) for p in PARTIES},
                               "FII L/S": round(g["FII"]["long"] / g["FII"]["short"], 2) if g["FII"]["short"] else None,
                               "FII net (L)": round((g["FII"]["long"] - g["FII"]["short"]) / 1e5, 2),
                               "FII index puts long - short (L)": round((g["FII"]["put_long"] - g["FII"]["put_short"]) / 1e5, 2),
                               "FII index calls long - short (L)": round((g["FII"]["call_long"] - g["FII"]["call_short"]) / 1e5, 2)}
                              for d, g in reversed(days)])
        st.markdown("  \n".join(reading(days)))
        st.dataframe(table, hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(c, format="%+.2f", help="Lakh contracts")
                                    for c in table if c.endswith("(L)")})
