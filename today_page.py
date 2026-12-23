"""
☀️ Today: the home page, readable on a phone in a minute. Is everything running, what is the market expected to do,
what is open and how is it doing, what fired, and the best option candidates. It reads only small files (the
account, this month's trades and alerts, today's predictor and the sellers' list), then warms the other pages'
data in the background (warmup.py) so they open quickly.
"""

from __future__ import annotations

from datetime import datetime, time

import pandas as pd
import requests
import streamlit as st

import auto_trader_page as atp
import fill_cost
import futures_simulator as fs
import strategies
import telegram_alerts
import warmup

STALE = 40  # minutes without an Auto trader run in market hours: red
MARKET = (time(9, 15), time(15, 30))

now = datetime.now(fs.IST)
today = now.date().isoformat()
weekday = now.weekday() < 5
in_market = weekday and MARKET[0] <= now.time() <= MARKET[1]

st.title(f"☀️ Today · {now:%a %d %b}")


@st.cache_data(ttl=60, show_spinner=False)
def data_json(path: str):
    """A JSON file of the data branch, or None."""
    try:
        reply = fs.data_file(path)
        return reply.json() if reply.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def month_file(folder: str) -> list[dict]:
    """This month's file of a folder (trades/, alerts/), through the page caches (cached by its sha)."""
    name = f"{folder}/{now:%Y-%m}.json"
    try:
        for path, sha in atp.listing(folder):
            if path == name:
                rows = atp.branch_file(path, sha)
                return rows if isinstance(rows, list) else []
    except (requests.RequestException, ValueError):
        pass
    return []


account, error = atp.load_account()

# ---- 1. Is everything running?
health = []
if account:
    last = max(account.get("updated") or 0, account.get("page_run") or 0)
    gap = (now.timestamp() * 1000 - last) / 60_000 if last else None
    ok = not in_market or (gap is not None and gap <= STALE)
    health.append(("🟢" if ok else "🔴", f"Auto trader · last run {atp.when(last)}"
                   + ("" if ok else f" · **{gap:.0f} min ago: stops aren't being checked**")))
else:
    health.append(("🔴", f"Auto trader · {error}"))
pre = data_json(f"pre-open/{today}.json")
if weekday and now.time() >= time(9, 20):
    health.append(("🟢" if pre else "🔴", f"Pre open · saved at {pre['at']}" if pre else "Pre open · **not saved today**"))
sellers = data_json("sell-candidates/latest.json")
made = (sellers or {}).get("updated", "")
if weekday and now.time() >= time(10, 30):
    fresh = made.startswith(today)
    health.append(("🟢" if fresh else "🟠", f"Sellers' list · {made[11:16] if fresh else 'not made today'}"
                   + ("" if fresh else " (start it on GitHub Actions)")))
st.markdown("  \n".join(f"{dot} {text}" for dot, text in health))
import maintenance  # noqa: E402 (the jobs the user does by hand: Dhan renewal, tokens; orange when due soon)

maintenance.show(now.date())

# ---- 2. The market
st.subheader("Market")
cols = st.columns(3)
try:
    import global_cues

    vix = global_cues.india_vix()
except Exception:  # noqa: BLE001
    vix = None
if vix:
    cols[0].metric("India VIX", f"{vix['price']:.2f}", f"{vix['pct']:+.1f}% today", delta_color="inverse",
                   help=f"At the {vix['rank']:.0f}th percentile of its last year. High VIX: bigger days, dearer options.")
else:
    cols[0].metric("India VIX", "—")
for col, (index, folder) in zip(cols[1:], (("NIFTY", "pre-open/nifty"), ("BANKNIFTY", "pre-open/banknifty"))):
    p = data_json(f"{folder}/{today}.json")
    if p and p.get("range"):
        low, high = p["range"]
        col.metric(f"{index} expected range", f"{low:,.0f} – {high:,.0f}",
                   f"{100 * (high - low) / ((high + low) / 2):.1f}% wide · open {p.get('gap %', 0):+.2f}%",
                   delta_color="off",
                   help="The morning predictor's range (backtested: the range and open are useful; its bias and day "
                        "type were a coin toss, so they're not shown here).")
    else:
        col.metric(f"{index} expected range", "—", "from about 9:16", delta_color="off")

# ---- 3. Positions and today's P&L
st.subheader("Positions")
positions = (account or {}).get("positions", [])


def unrealized(p: dict) -> float | None:
    if p.get("ltp") is None:
        return None
    sign = -1 if p.get("side") == "SELL" else 1
    return sign * (p["ltp"] - p["entry"]) * p["qty"]


trades = pd.DataFrame(fill_cost.with_spread(month_file("trades")))
closed_today = pd.DataFrame()
if not trades.empty:
    exited = pd.to_datetime(trades["exit_time"], unit="ms", utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    closed_today = trades[exited == now.date()]
open_pnl = sum(v for v in map(unrealized, positions) if v is not None)
closed_pnl = float(closed_today["net"].sum()) if not closed_today.empty else 0.0
m = st.columns(3)
m[0].metric("Open positions", len(positions))
m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
m[2].metric("Closed today", f"₹{closed_pnl:,.0f}", f"{len(closed_today)} trades", delta_color="off",
            help="Net of charges and the bid-ask spread")
rows = {}
for p in positions:
    name = atp.LIVE_LABELS.get(p.get("system"), p.get("system")) if p.get("live") is True else p.get("system", "RSI")
    r = rows.setdefault(name, {"Strategy": name, "Open": 0, "Open P&L ₹": 0.0, "Closed today": 0, "Closed today ₹": 0.0})
    r["Open"] += 1
    r["Open P&L ₹"] += unrealized(p) or 0
for t in closed_today.to_dict("records"):
    name = t.get("system", "RSI")
    r = rows.setdefault(name, {"Strategy": name, "Open": 0, "Open P&L ₹": 0.0, "Closed today": 0, "Closed today ₹": 0.0})
    r["Closed today"] += 1
    r["Closed today ₹"] += t.get("net") or 0
if rows:
    shown = pd.DataFrame(rows.values()).sort_values("Open", ascending=False)
    shown.insert(1, "What it is", shown["Strategy"].map(strategies.plain))
    st.dataframe(shown, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(c, format="₹%d") for c in ("Open P&L ₹", "Closed today ₹")})
else:
    st.caption("Nothing open or closed today.")

# ---- 4. What fired today
st.subheader("Alerts today")
alerts = [a for a in month_file("alerts")
          if datetime.fromtimestamp((a.get("time") or 0) / 1000, fs.IST).date() == now.date()]
if alerts:
    by_type = pd.Series([a.get("type", "") for a in alerts]).value_counts()
    st.caption(" · ".join(f"**{k}** {v}" for k, v in by_type.items()))
    st.dataframe(pd.DataFrame([{"At": datetime.fromtimestamp(a["time"] / 1000, fs.IST).strftime("%H:%M"),
                                "Type": a.get("type"), "Option": a.get("option") or a.get("symbol"),
                                "Price": a.get("price"), "Why": a.get("rule")} for a in alerts[::-1][:10]]),
                 hide_index=True, width="stretch")
else:
    st.caption("No alerts yet today.")

# ---- 5. Option candidates
st.subheader("Option candidates")
if sellers and sellers.get("stocks"):
    table = pd.DataFrame(sellers["stocks"])
    left, right = st.columns(2)
    sell = (table[table["pass"] == True] if "pass" in table else table.iloc[0:0]).sort_values(  # noqa: E712
        "iv_rv", ascending=False).head(5)
    left.markdown("**🛡️ Top sellers** (rich IV)")
    left.dataframe(sell[["symbol", "iv_rv", "ratio", "spread"]].rename(
        columns={"symbol": "Stock", "iv_rv": "IV ÷ RV", "ratio": "ATR ÷ strike", "spread": "Spread %"}),
        hide_index=True, width="stretch")
    if "iv_rv1y" in table and "buy_pass" in table:
        buy = table[table["buy_pass"] == True].sort_values("iv_rv1y").head(5)  # noqa: E712
        right.markdown("**🎯 Top buyers** (cheap IV)")
        right.dataframe(buy[["symbol", "iv_rv1y", "squeeze", "spread"]].rename(
            columns={"symbol": "Stock", "iv_rv1y": "IV ÷ RV 1Y", "squeeze": "Squeeze", "spread": "Spread %"}),
            hide_index=True, width="stretch")
    st.caption(f"From the sellers' list of {made[:10]} {made[11:16]}.")
    st.page_link("sell_candidates_page.py", label="Full sellers' & buyers' list", icon="🛡️")
else:
    st.caption("No sellers' list yet (made at 10:05 AM on trading days).")

st.divider()
with st.expander("🔔 Telegram alerts: mute or unmute"):
    saved = fs.settings().get("muted_alerts") or []
    picked = st.multiselect("Muted", list(telegram_alerts.MUTABLE), default=[k for k in saved if k in telegram_alerts.MUTABLE],
                            format_func=lambda k: f"{k} · {telegram_alerts.MUTABLE[k]}", key="muted-alerts",
                            placeholder="Nothing muted")
    st.caption("Takes effect from the Auto trader's next run. Problem alerts (a failed or missed run, the watchdog) are "
               "never muted. The trades are still made and recorded; only the message is skipped.")
    if sorted(picked) != sorted(saved) and st.button("Save", key="save-muted", type="primary"):
        error = fs.save_setting("muted_alerts", sorted(picked),
                                "Muted alerts: " + (", ".join(sorted(picked)) or "none"))
        if error:
            st.error(error)
        else:
            st.success("Saved.")
strategies.show_glossary()
links = st.columns(4)
links[0].page_link("pre_open_page.py", label="Pre open", icon="🌅")
links[1].page_link("index_trader_page.py", label="Options buying", icon="📈")
links[2].page_link("index_selling_page.py", label="Options selling", icon="📉")
links[3].page_link("scorecard_page.py", label="Scorecard", icon="📒")

# The page has drawn: warm the other pages' data in the background (at most every few minutes per server).
warmup.start()
