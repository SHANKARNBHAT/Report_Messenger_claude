"""
Fundamentals: the long-term Chartink dashboard, where institutions (FIIs, mutual funds,
insurance companies) are raising their holdings in companies with good fundamentals.

One tab per widget, with the widget's columns as on Chartink, after a Breakouts tab: the
stocks on those lists that the dashboard's weekly breakout scan also finds. Holdings change once a
quarter, so the page does not refresh by itself. Shown as the "Fundamentals" page of
report_app.py.
"""

import importlib
import re
from pathlib import Path

import pandas as pd
import streamlit as st

import chartink_dashboard

# Streamlit Cloud keeps imported modules in memory when it pulls new code, so a
# chartink_dashboard.py changed since the server started is reloaded here.
if Path(chartink_dashboard.__file__).stat().st_mtime > getattr(chartink_dashboard, "_loaded_at", 0):
    chartink_dashboard = importlib.reload(chartink_dashboard)
    chartink_dashboard._loaded_at = Path(chartink_dashboard.__file__).stat().st_mtime

import chart_choice
import nse_daily
from chartink_dashboard import (BREAKOUT_MARK, BREAKOUT_WIDGET, CHART_SITES, DEFAULT_SNAPSHOT, FUNDAMENTALS_DASHBOARD,
                                FUNDAMENTALS_LEVELS, FUNDAMENTALS_ROWS, ChartinkError, fetch_dashboard, show_table,
                                show_widget)
from page_settings import remember

# What each widget finds, by its name on Chartink. "DII" is mutual funds plus insurance
# companies; "good fundamentals" is the filter written out in FUNDAMENTALS_NOTE.
WIDGET_NOTES = {
    "FII DII growing interest": (
        "FIIs or DIIs raised their holding every quarter for 3 quarters, by at least 1 point "
        "in all, in companies with good fundamentals."
    ),
    "Mutual Funds growing Interest": (
        "Mutual funds raised their holding every quarter for 3 quarters, by at least 1 point "
        "in all, and now hold at least 2%. Market cap over ₹1000 Cr and volume over 1 lakh; "
        "no other fundamentals."
    ),
    "FII DII new interest": (
        "FIIs or DIIs started buying last quarter: from under 0.5% to at least 1%, in "
        "companies with good fundamentals."
    ),
    "FII DII Mutual Insurance All have new interest": (
        "FIIs and DIIs both raised their holding for 2 quarters in a row, and all "
        "institutions together hold at least 2 points more than a year ago, in companies "
        "with good fundamentals."
    ),
    "All cash RSI scan": (
        "Weekly breakout scan, on all cash stocks and indices: weekly SMA of RSI(14) between "
        "30 and 60, and this week either RSI(14) crossed above 60 or the close crossed above "
        "its 14-week average."
    ),
}
# On phones the holding history stops at 4 quarters ago, to keep the tables narrow.
PHONE_QUARTERS = 4
FUNDAMENTALS_NOTE = (
    "Good fundamentals: market cap over ₹1000 Cr; yearly sales and profit both up 18% or more "
    "on last year, with a profit last year; this quarter's sales above the same quarter last "
    "year; ROE over 12%; debt to equity under 1; pays a dividend."
)

st.set_page_config(page_title="Fundamentals", page_icon="🏛️", layout="wide",
                   initial_sidebar_state="collapsed")
st.title("🏛️ Fundamentals")
st.caption(
    "Stocks institutions are steadily buying. Shareholding is published once a quarter, about "
    "three weeks after the quarter ends, so these lists change slowly."
)

st.session_state.setdefault("snapshot", DEFAULT_SNAPSHOT)  # for "Chartink"
charts_col, button_col = st.columns([3, 1], vertical_alignment="bottom")
with charts_col:
    chart_choice.picker("fundamentals")
if button_col.button("↻ Refresh now", width="stretch"):
    fetch_dashboard.clear()

try:
    with st.spinner("Loading the dashboard..."):
        data = fetch_dashboard(FUNDAMENTALS_DASHBOARD, FUNDAMENTALS_ROWS)
except ChartinkError as exc:
    st.error(f"Could not load the dashboard: {exc}")
    st.stop()

st.caption(f"Updated {data['fetched_at']:%d %b %Y, %H:%M:%S} IST · {FUNDAMENTALS_NOTE}")
widgets = data["widgets"]
if not widgets:
    st.info("The dashboard has no widgets.")
    st.stop()

breakout = next((w for w in widgets if w["name"] == BREAKOUT_WIDGET and w["table"] is not None), None)
holdings = [w for w in widgets if w["name"] != BREAKOUT_WIDGET]
# The breakout widget goes last: the institutional lists are what this page is about.
widgets = holdings + ([w for w in widgets if w["name"] == BREAKOUT_WIDGET])
breaking = set(breakout["table"]["Symbol"]) if breakout else set()


def old_quarters(widget: dict) -> list[str]:
    """The widget's columns of a holding more than PHONE_QUARTERS quarters ago ("5 quarters ago
    Mutual funds or uti percentage"), not changes worked out from one."""
    select = re.split(r"\bWHERE\b", widget["query"], maxsplit=1, flags=re.IGNORECASE)[0]
    expressions = re.findall(r"([^,]*?)\s+as\s+'[^']*'", select, re.IGNORECASE)
    columns = list(widget["table"].columns[1:])
    if len(expressions) != len(columns):
        return []
    return [column for column, expression in zip(columns, expressions)
            if (m := re.match(r"\s*(?:select\s+)?(\d+)\s+quarters?\s+ago\b", expression, re.IGNORECASE))
            and int(m.group(1)) > PHONE_QUARTERS and not re.search(r"[-+*/]", expression)]


def change_columns(table: pd.DataFrame) -> tuple[str, str] | None:
    """The table's FII change and DII change columns ("FII 3Q change", "DII 3Q change"), if it has both."""
    def find(who):
        return next((c for c in table.columns if re.search(rf"\b{who}\b", c, re.IGNORECASE)
                     and "change" in c.lower() and pd.api.types.is_numeric_dtype(table[c])), None)
    fii, dii = find("FII"), find("DII")
    return (fii, dii) if fii and dii else None


def show_groups(widget: dict, fii: str, dii: str) -> None:
    """A widget's stocks in three groups: FIIs and DIIs both buying, both selling, or one each way."""
    table = widget["table"]
    as_of = f" · data as of {widget['as_of']:%d %b, %H:%M} IST" if widget["as_of"] else ""
    st.caption(f"{widget['name']} · {len(table)} stock(s){as_of}")
    up, down = table[fii].gt(0) & table[dii].gt(0), table[fii].lt(0) & table[dii].lt(0)
    for label, rows, note in (
        ("🟢 Both buying", up, f"{fii} and {dii} both above 0"),
        ("🔴 Both selling", down, f"{fii} and {dii} both below 0"),
        ("↔️ Mixed (sideways)", ~up & ~down, "one buying, the other selling (or unchanged)"),
    ):
        group = table[rows]
        st.markdown(f"**{label}** · {len(group)} stock(s)")
        st.caption(note)
        if group.empty:
            st.info("None right now.")
        else:
            # Biggest combined change first.
            show_table(group.loc[(group[fii] + group[dii]).sort_values(ascending=False).index])


def breakouts_table() -> pd.DataFrame:
    """Stocks breaking out that institutions are buying, with the lists each one is in; the strongest
    lists first (FUNDAMENTALS_LEVELS weighs them 8, 4, 2, 1, so one stronger list beats all weaker ones)."""
    found = [w for w in holdings if w["table"] is not None]
    listed = set().union(*(set(w["table"]["Symbol"]) for w in found)) if found else set()
    table = breakout["table"][breakout["table"]["Symbol"].isin(listed)].reset_index(drop=True)
    for w in found:
        table[w["name"]] = table["Symbol"].map(lambda s, names=set(w["table"]["Symbol"]): "✅" if s in names else "")
    weights = {name: 2 ** (len(FUNDAMENTALS_LEVELS) - 1 - i) for i, (name, _, _) in enumerate(FUNDAMENTALS_LEVELS)}
    score = sum(table[name].eq("✅") * weight for name, weight in weights.items() if name in table)
    return table.loc[pd.Series(score, index=table.index).sort_values(ascending=False, kind="stable").index]


phone = bool(re.search(r"Mobi|Android|iPhone", st.context.headers.get("User-Agent", "")))
all_quarters = not phone or st.toggle("Show all 8 quarters", help=f"On a phone the tables show the holding up to "
                                      f"{PHONE_QUARTERS} quarters ago, to keep them narrow.")
# Short names for the lists (as on the Technical Triggers page), the full name on each tab's table.
SHORT = {name: short for name, _, short in FUNDAMENTALS_LEVELS} | {BREAKOUT_WIDGET: "RSI scan"}
tabs = st.tabs([f"{BREAKOUT_MARK} Breakouts"] * bool(breakout) + [SHORT.get(w["name"], w["name"]) for w in widgets]
               + ["🤝 Bulk / block deals"])
if breakout:
    with tabs[0]:
        st.markdown(
            f"Stocks on the **{BREAKOUT_WIDGET}** that are also on at least one institutional "
            "list, with a ✅ under each list it is on."
        )
        table = nse_daily.add_delivery(breakouts_table())
        st.caption(f"{len(table)} stock(s) · breakout data as of {breakout['as_of']:%d %b, %H:%M} IST"
                   if breakout["as_of"] else f"{len(table)} stock(s)")
        if table.empty:
            st.info("None of the stocks breaking out this week is on an institutional list.")
        else:
            show_table(table, {w["name"]: st.column_config.TextColumn(SHORT[w["name"]], help=w["name"], width="small")
                               for w in holdings if w["name"] in SHORT and w["name"] in table})
            st.caption(nse_daily.delivery_note())
for tab, widget in zip(tabs[bool(breakout):-1], widgets):
    with tab:
        if widget["name"] in WIDGET_NOTES:
            st.markdown(WIDGET_NOTES[widget["name"]])
        if widget is not breakout and widget["table"] is not None:
            table = widget["table"] if all_quarters else widget["table"].drop(columns=old_quarters(widget))
            if breakout:
                # Mark this list's stocks that are breaking out, right after the symbol.
                table = table.copy()
                table.insert(1, "Breakout", table["Symbol"].map(lambda s: BREAKOUT_MARK if s in breaking else ""))
            # NSE's delivery %, after the symbol (and the breakout mark)
            table = nse_daily.add_delivery(table, after="Breakout" if "Breakout" in table else "Symbol")
            widget = {**widget, "table": table}
        changes = change_columns(widget["table"]) if widget["table"] is not None else None
        if changes and not widget["error"] and not widget["table"].empty:
            show_groups(widget, *changes)
        else:
            show_widget(None, widget)
        if widget["table"] is not None and "Deliv %" in widget["table"]:
            st.caption(nse_daily.delivery_note())
def deals_by_stock(deals: pd.DataFrame) -> pd.DataFrame:
    """The day's deals (nse_daily.deals), one row per stock: the deal kinds, how many, who bought or sold (each
    client netted, trading desks left out: chartink_dashboard.deal_names), and the ₹ crore bought, sold and in all."""
    value = deals["Value (₹ cr)"]
    day = pd.to_datetime(deals["Date"].iloc[0], format="%d-%b-%Y", errors="coerce")
    names = chartink_dashboard.deal_names(deals, day.strftime("%Y-%m-%d")) if pd.notna(day) else None
    names = names or {}
    out = (deals.assign(bought=value.where(deals["Side"].eq("Buy"), 0.0), sold=value.where(deals["Side"].eq("Sell"), 0.0))
           .groupby("Symbol", as_index=False, sort=False)
           .agg(Date=("Date", "first"), Kind=("Kind", lambda k: " / ".join(sorted(set(k)))), Deals=("Client", "size"),
                **{"Bought (₹ cr)": ("bought", "sum"), "Sold (₹ cr)": ("sold", "sum"),
                   "Value (₹ cr)": ("Value (₹ cr)", "sum")}))
    out["Who"] = out["Symbol"].map(lambda s: names.get(s) or "Trading desks only (bought and sold about the same)")
    return out[["Date", "Kind", "Symbol", "Deals", "Who", "Bought (₹ cr)", "Sold (₹ cr)", "Value (₹ cr)"]]


with tabs[-1]:
    deals = nse_daily.deals()
    listed = set().union(*(set(w["table"]["Symbol"]) for w in widgets if w["table"] is not None))
    if deals.empty:
        st.info("NSE's bulk / block deals couldn't be read just now (or none were reported).")
    else:
        mine = st.toggle("Only stocks on these lists", value=True, key="deals-mine",
                         help="Off: every bulk / block deal NSE reported, all stocks")
        stocks = deals_by_stock(deals)
        shown = stocks[stocks["Symbol"].isin(listed)] if mine else stocks
        st.caption(f"{deals['Date'].iloc[0].title()} · {len(shown)} of {len(stocks)} stocks ({len(deals)} deals), one "
                   "row per stock · biggest value first")
        if shown.empty:
            st.info("No bulk or block deal in the stocks on these lists that day.")
        else:
            show_table(shown.sort_values("Value (₹ cr)", ascending=False).reset_index(drop=True),
                       {"Deals": st.column_config.NumberColumn("Deals", width="small",
                                                               help="How many deals NSE listed in the stock that day"),
                        "Who": st.column_config.TextColumn(
                            "Who", width="large",
                            help="Who bought or sold, biggest first: each client's trades that day netted, a trade "
                                 "listed as both bulk and block counted once, trading desks (bought and sold about the "
                                 "same) left out")})
        st.caption("Bulk deal: one client trading over 0.5% of a company's shares in a day. Block deal: a single big "
                   "trade (₹10 crore+) in the block window. NSE's list for the last trading day, published about "
                   "6 PM. A known fund or FII buying is the signal to look for; promoters, brokers and "
                   "arbitrage desks trade both sides.")
