"""
What's going for it page: the F&O stocks that have something going for them (strength_scan.py's evening file),
each with a short write-up of why, every stock's score, and the history of the picks (first picked date and price,
how it has done since).
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

import futures_simulator as fs
import strength_scan as ss

st.title("🌱 What's going for it")


@st.cache_data(ttl=600, show_spinner=False)
def load(name: str) -> dict:
    reply = fs.data_file(f"{ss.FOLDER}/{name}")
    reply.raise_for_status()
    return reply.json()


try:
    latest = load("latest.json")
except Exception as exc:  # not made yet, or GitHub not answering
    st.info(f"No scan yet: it runs each trading day at about 6:30 PM ({exc}).")
    st.stop()
try:
    history = load("history.json")
except Exception:
    history = {}

rows = pd.DataFrame(latest.get("rows", []))
if rows.empty:
    st.info("The scan found no stocks.")
    st.stop()
made = date.fromisoformat(latest["date"]).strftime("%d %b %Y") if latest.get("date") else "–"
picked = rows[rows["picked"]].sort_values(["score", "6m"], ascending=False)
st.caption(f"Scan of {made} · {len(rows)} F&O stocks · **{len(picked)} picked** (score {ss.PICK_SCORE}+ of "
           f"{len(ss.CHECKS)}, no warning) · NSE's shareholding and results filings, Dhan prices")


def pct(v, digits: int = 0):
    return None if v is None or pd.isna(v) else round(v * 100, digits)


def table(frame: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame({
        "Stock": frame["Symbol"],
        "Score": frame["score"],
        "Price": frame["Price"],
        "6m %": frame["6m"].map(pct),
        "Sector": frame["Sector"],
        "Sector 6m %": frame["Sector 6m"].map(pct),
        "From 52w high %": frame["From high"].map(pct),
        "FII chg": frame["FII chg"],
        "DII chg": frame["DII chg"],
        "Retail chg": frame["Retail chg"],
        "Profit growth %": frame["Profit growth"].map(pct),
        "Why": frame["Why"],
    })
    return out.reset_index(drop=True)


COLUMNS = {
    "Why": st.column_config.TextColumn("Why", width="large"),
    "Price": st.column_config.NumberColumn(format="%.2f"),
    "FII chg": st.column_config.NumberColumn(help="Change in FIIs' holding last quarter, in points of the company's shares"),
    "DII chg": st.column_config.NumberColumn(help="Change in DIIs' holding (mutual funds, insurers...) last quarter"),
    "Retail chg": st.column_config.NumberColumn(help="Change in small investors' holding (up to ₹2 lakh) last quarter"),
    "Profit growth %": st.column_config.NumberColumn(help="Latest quarter's profit per share vs the same quarter a year before"),
}

picks_tab, all_tab, history_tab, rules_tab = st.tabs(["Picks", "All stocks", "History", "How it works"])

with picks_tab:
    if picked.empty:
        st.info("No stock passes every check today.")
    for _, row in picked.iterrows():
        with st.container(border=True):
            top = st.columns([3, 1, 1, 1], vertical_alignment="center")
            top[0].markdown(f"**{row['Symbol']}** · {row['Sector'] or '–'}")
            top[1].metric("Score", f"{row['score']} / {len(ss.CHECKS)}")
            top[2].metric("6 months", f"{pct(row['6m']):+.0f}%" if pct(row["6m"]) is not None else "–")
            first = history.get(row["Symbol"], {}).get("first")
            since = (row["Price"] / first[1] - 1) if first and first[1] else None
            top[3].metric("Since first picked", f"{since:+.1%}" if since is not None else "–",
                          help=f"First picked {first[0]} at {first[1]:g}" if first else None)
            st.write(row["Why"])
            checks = row["checks"] or {}
            passed = [ss.CHECKS[k][0] for k in ss.CHECKS if checks.get(k)]
            missing = [ss.CHECKS[k][0] for k in ss.CHECKS if not checks.get(k)]
            st.caption("✅ " + " · ".join(passed) + ("  ·  ⬜ " + " · ".join(missing) if missing else ""))

with all_tab:
    least = st.segmented_control("Minimum score", list(range(len(ss.CHECKS) + 1)), default=3, key="strength-min")
    shown = rows[rows["score"] >= (least or 0)].sort_values(["score", "6m"], ascending=False)
    warned = st.toggle("Hide stocks with a warning", value=False, key="strength-warned")
    if warned:
        shown = shown[shown["warnings"].map(lambda w: not w)]
    st.caption(f"{len(shown)} stocks")
    st.dataframe(table(shown), hide_index=True, column_config=COLUMNS, height=600)

with history_tab:
    st.caption("Every stock the scan has picked: when it was first picked, at what price, and how it has done since. "
               "Kept for future reference, to see whether the picks keep working.")
    price_now = dict(zip(rows["Symbol"], rows["Price"]))
    today_picked = set(picked["Symbol"])
    past = []
    for symbol, item in history.items():
        first = item.get("first")
        if not first:
            continue
        days = item.get("days", [])
        picked_days = [d for d, _, p in days if p]
        now = price_now.get(symbol)
        past.append({
            "Stock": symbol,
            "First picked": first[0],
            "Price then": first[1],
            "Price now": now,
            "Since %": round((now / first[1] - 1) * 100, 1) if now and first[1] else None,
            "Days picked": len(picked_days),
            "Last picked": picked_days[-1] if picked_days else None,
            "Picked today": symbol in today_picked,
        })
    if past:
        frame = pd.DataFrame(past).sort_values("First picked", ascending=False)
        gains = frame["Since %"].dropna()
        if len(gains):
            st.markdown(f"**{len(frame)}** stocks picked so far · average since first picked **{gains.mean():+.1f}%** · "
                        f"{(gains > 0).mean():.0%} up")
        st.dataframe(frame, hide_index=True, height=500,
                     column_config={"Price then": st.column_config.NumberColumn(format="%.2f"),
                                    "Price now": st.column_config.NumberColumn(format="%.2f")})
    else:
        st.info("No picks yet.")

with rules_tab:
    st.markdown(
        "Last year's big gainers (Dec 2025 → Dec 2026) mostly had the same things going for them: a rising sector, "
        "beating that sector, institutions buying while retail sold, and growing profit. Losers were mostly the "
        "opposite: retail buying what institutions sold, and falling profit. Each check is worth one point:")
    for short, meaning in ss.CHECKS.values():
        st.markdown(f"- **{short}**: {meaning}")
    st.markdown(
        f"""A stock is **picked** with **{ss.PICK_SCORE}+ points and no warning**. The warnings: *institutions selling
while retail buys*, and *profit falling*.

Where the numbers come from: shareholding and quarterly results from NSE's filings (each stock's lists re-read every
{ss.RECHECK_DAYS} days), prices and sector indices from Dhan. Big money = FII + DII up by at least {ss.INST_MIN:g}
points of the company's shares.

**Caution:** this describes what last year's winners looked like; it is not yet proven to pick next year's. The
History tab keeps the record so you can see whether it works.""")
    st.markdown("**Run it yourself on Screener.in** (paste into a new screen's query; check each field name in "
                "Screener's query builder, as names change):")
    st.code(
        "Change in FII holding + Change in DII holding > 0.25 AND\n"
        "YOY Quarterly profit growth > 15 AND\n"
        "Return over 6months > 0 AND\n"
        "Current price > High price * 0.85 AND\n"
        "Market Capitalization > 5000",
        language=None)
    st.caption("Chartink can't do this one: it has no shareholding or results data. Screener has no sector-index "
               "comparison, so check that by eye.")
