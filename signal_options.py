"""
The RSI 2H, 4H and Daily signal picker of the Option chain page: the Auto trader's signal log (the
auto-trader-data branch, signals/YYYY-MM-DD.json: every signal it saw, whatever it did with it) for
a recent day, in a table per timeframe (2H, 4H, Daily; plus vp_signals.py's Volume profile tab) sorted by price (highest first); ticking a row switches the page's index / stock to the signal's, so its option chain and
ATM CE / PE charts show. Only stocks the page lists (ATR above the F&O ATR page's ratio).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import requests
from urllib.parse import quote
import streamlit as st

import chartink_dashboard as cd
import dhan_data as dd
import futures_simulator as fs

SYSTEMS = {"RSI": "2H", "RSI 4H": "4H", "RSI Daily": "Daily"}  # the signal log's strategies, and their timeframe
CHART_TF = {"2H": "2H", "4H": "4H", "Daily": "D"}  # the app's chart opens on the signal's timeframe
CHART_COLUMN = st.column_config.LinkColumn("Chart", display_text="📈", width="small",
                                           help="Opens this app's chart of the stock (volume profile, CPR, SMAs) "
                                                "in a new tab, on the signal's timeframe")
RETIRED = "Strategy retired"  # the Auto trader's status for a signal of a strategy it no longer trades: not shown
DAYS_BACK = 10  # calendar days searched for logged signals


def app_chart(symbol: str, tf: str) -> str:
    """This app's chart of the stock (stock_chart_page.py) on the signal's timeframe."""
    return f"/chart?stock={quote(symbol, safe='')}&tf={CHART_TF[tf]}"


def chartink_link(symbol: str) -> str:
    """The stock's Chartink chart with the dashboard's indicator snapshot (as "my indicators" above the
    option chain). The symbol is added after a # (Chartink ignores it) so the table can show it as is."""
    snapshot = cd.DEFAULT_SNAPSHOT.split("load-snapshot=")[1]
    return cd.CHART_SITES[cd.MY_LAYOUT](symbol, snapshot) + "#" + symbol


@st.cache_data(ttl=300, show_spinner=False)
def load_days(today: str) -> dict[str, list[dict]]:
    """Up to three recent days with logged RSI 2H / 4H / Daily signals on F&O stocks, newest first:
    day -> its signals, by first seen time."""
    found: dict[str, list[dict]] = {}
    day = date.fromisoformat(today)
    for back in range(DAYS_BACK):
        if len(found) == 3:
            break
        name = (day - timedelta(days=back)).isoformat()
        try:
            response = fs.data_file(f"signals/{name}.json")
            if response.status_code == 404:
                continue
            response.raise_for_status()
            rows = response.json()
        except (requests.RequestException, ValueError):
            continue
        rows = sorted((r for r in rows.values() if r.get("system") in SYSTEMS and r.get("fno")),
                      key=lambda r: r["time"])
        if rows:
            found[name] = rows
    return found


def label(signal: dict) -> str:
    return (f"{datetime.fromtimestamp(signal['time'] / 1000, dd.IST):%H:%M} · {signal['symbol']} · "
            f"{SYSTEMS[signal['system']]} · {signal['bias']} @ {signal['price']:g}")


def common_signals(shown: list[dict]) -> list[dict]:
    """The stocks with a signal on two or more of 2H, 4H and Daily that day, those on all three first, then
    the highest price: {symbol, frames: {tf: its first signal}, signal: the one of its highest timeframe}."""
    by: dict[str, dict[str, dict]] = {}
    for s in shown:  # by first seen time, so each timeframe keeps its first signal
        by.setdefault(s["symbol"], {}).setdefault(SYSTEMS[s["system"]], s)
    rows = []
    for symbol, frames in by.items():
        if len(frames) >= 2:
            top = [frames[tf] for tf in SYSTEMS.values() if tf in frames][-1]
            rows.append({"symbol": symbol, "frames": frames, "signal": top})
    return sorted(rows, key=lambda r: (-len(r["frames"]), -r["signal"]["price"]))


def show_common(common: list[dict], day: str, target_key: str, picked_key: str) -> None:
    """The Common tab: a column per timeframe with the signal's bias and time; ticking a row shows its stock."""
    if not common:
        st.caption("No stock had a signal on two or more of 2H, 4H and Daily that day.")
        return

    def cell(signal: dict | None) -> str:
        if not signal:
            return ""
        return (("🟢 " if signal["bias"] == "Bullish" else "🔴 ")
                + datetime.fromtimestamp(signal["time"] / 1000, dd.IST).strftime("%H:%M"))

    table = pd.DataFrame({
        "Price": [r["signal"]["price"] for r in common],
        "Symbol": [chartink_link(r["symbol"]) for r in common],
        "Chart": [app_chart(r["symbol"], SYSTEMS[r["signal"]["system"]]) for r in common],
        "On": [f"{len(r['frames'])} of {len(SYSTEMS)}" for r in common],
        "Bias": [next(iter(b)) if len(b := {s["bias"] for s in r["frames"].values()}) == 1 else "Mixed"
                 for r in common],
        **{tf: [cell(r["frames"].get(tf)) for r in common] for tf in SYSTEMS.values()},
    })
    key = f"oc-signal-table-{day}-common"

    def apply():
        rows = st.session_state[key].selection.rows
        if rows:
            st.session_state[target_key] = common[rows[0]]["symbol"]
            st.session_state[picked_key] = (day, common[rows[0]]["signal"])

    st.dataframe(table, key=key, on_select=apply, selection_mode="single-row", hide_index=True,
                 width="stretch", height=min(35 * (len(table) + 1) + 3, 360),
                 column_config={"Price": st.column_config.NumberColumn("Price", format="%.2f"),
                                "Symbol": st.column_config.LinkColumn(
                                    "Symbol", display_text=r"#(.+)$",
                                    help="Opens the stock's chart with your indicators"),
                                "Chart": CHART_COLUMN})
    st.caption("Stocks with a signal on two or more timeframes, those on all three first. Each timeframe shows "
               "its first signal's bias and time. Ticking a row shows the stock with its highest timeframe's signal.")


def picker(listed: dict[str, dict], target_key: str) -> dict | None:
    """A day picker and that day's signals in a tab per timeframe (2H, 4H, Daily), each a table with the
    highest price first; ticking a row puts its stock in the selectbox of `target_key`. The signal last
    ticked (or None). `listed`: the page's stocks, so only theirs are shown."""
    try:
        days = load_days(date.today().isoformat())
    except Exception:  # no GitHub access: the page works without the picker
        days = {}
    if not days:
        return None
    day = st.selectbox("Signals of", list(days), key="oc-signal-day",
                       format_func=lambda d: datetime.fromisoformat(d).strftime("%a %d %b"))
    shown = [s for s in days[day] if s["symbol"] in listed and s.get("status") != RETIRED]
    st.markdown(f"**RSI signals ({len(shown)} on the high-ATR stocks)**, highest price first")
    picked_key = "oc-signal-picked"
    common = common_signals(shown)
    names = ([f"{tf} ({sum(SYSTEMS[s['system']] == tf for s in shown)})" for tf in SYSTEMS.values()]
             + [f"Common ({len(common)})", "Volume profile"])
    # A count that changes (a new signal, another day) makes Streamlit start the tabs afresh: on the one open before.
    start = st.session_state.get("oc-signal-start")  # (the labels, the tab they started on)
    if not start or start[0] != names:
        was = st.session_state.get("oc-signal-open")
        start = (names, next((n for n in names if n.split(" (")[0] == was), names[0]))
        st.session_state["oc-signal-start"] = start
    tabs = st.tabs(names, key="oc-signal-tabs", on_change="rerun", default=start[1])
    st.session_state["oc-signal-open"] = next((n.split(" (")[0] for n, t in zip(names, tabs) if t.open), None)
    with tabs[-2]:
        show_common(common, day, target_key, picked_key)
    with tabs[-1]:
        if tabs[-1].open:  # read only while it is the one shown
            import vp_signals

            vp_signals.show_picker(listed, target_key, picked_key, chartink_link,
                                   {"Symbol": st.column_config.LinkColumn(
                                       "Symbol", display_text=r"#(.+)$",
                                       help="Opens the stock's chart with your indicators"),
                                    "Chart": CHART_COLUMN})
    for tab, (system, tf) in zip(tabs, SYSTEMS.items()):
        signals = sorted((s for s in shown if s["system"] == system), key=lambda s: s["price"], reverse=True)
        with tab:
            if not signals:
                st.caption(f"No {tf} signals on the stocks this page lists that day.")
                continue
            table = pd.DataFrame({
                "Price": [s["price"] for s in signals],
                "Symbol": [chartink_link(s["symbol"]) for s in signals],
                "Chart": [app_chart(s["symbol"], tf) for s in signals],
                "Bias": [("🟢 " if s["bias"] == "Bullish" else "🔴 ") + s["bias"] for s in signals],
                "Time": [datetime.fromtimestamp(s["time"] / 1000, dd.IST).strftime("%H:%M") for s in signals],
                "Status": [s.get("status") or "seen" for s in signals],
            })
            key = f"oc-signal-table-{day}-{tf}"

            def apply(key=key, signals=signals):
                rows = st.session_state[key].selection.rows
                if rows:
                    st.session_state[target_key] = signals[rows[0]]["symbol"]
                    st.session_state[picked_key] = (day, signals[rows[0]])

            st.dataframe(table, key=key, on_select=apply, selection_mode="single-row", hide_index=True,
                         width="stretch", height=min(35 * (len(table) + 1) + 3, 360),
                         column_config={"Price": st.column_config.NumberColumn("Price", format="%.2f"),
                                        "Symbol": st.column_config.LinkColumn(
                                            "Symbol", display_text=r"#(.+)$",
                                            help="Opens the stock's chart with your indicators"),
                                        "Chart": CHART_COLUMN})
    if not tabs[-1].open:
        st.caption("The Auto trader's signal log. Tap a stock name for its Chartink chart, 📈 for this app's chart; tap a column heading to sort by it. Tick a row to show its stock "
                   "below: CE for a bullish signal, PE for a bearish one.")
    picked = st.session_state.get(picked_key)
    return picked[1] if picked and picked[0] == day else None
