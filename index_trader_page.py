"""
Auto Options Buying page: the Auto trader's OPT ATM HA strategy (opt_atm.py), the NIFTY and
BANKNIFTY ATM CE / PE on 15-minute candles from Dhan, apart from the stock strategies of the Auto
trader page (auto_trader_page.py, whose account, runs and helpers it shares). The retired HA IDX
strategies' trades are below it, folded.

While open in market hours it starts a run every few minutes, as the Auto trader page does,
so the 15-minute signals are checked on time.
"""

from __future__ import annotations

import importlib
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st

import auto_trader_page as atp
import dhan_data as dd
import opt_atm
import opt_stk
import rsi_cross
import rsi_opt
import option_charts as oc
from chartink_dashboard import OPTIONS_SNAPSHOT

# Streamlit Cloud keeps imported modules in memory when it pulls new code, so an
# auto_trader_page.py changed since the server started is reloaded here.
if Path(atp.__file__).stat().st_mtime > getattr(atp, "_loaded_at", 0):
    atp = importlib.reload(atp)
    atp._loaded_at = Path(atp.__file__).stat().st_mtime

fs = atp.fs



CHARTS_EVERY = 60  # seconds between redraws of the CE / PE charts (the rest of the page: on each run)


@st.fragment(run_every=CHARTS_EVERY)
def option_charts(name: str) -> None:
    """The index's ATM CE / PE charts the strategy trades (nearest expiry), at the day's opening ATM
    and the ATM now, as on the Option chain page (option_charts.py); redrawn every CHARTS_EVERY seconds."""
    st.divider()
    if not oc.connected():
        st.caption("ATM CE / PE charts: the data feed is not set up in the app's secrets.")
        return
    underlying = dd.INDICES[name]
    try:
        expiry = oc.fetch(oc.load_expiries, underlying)[0]
        price, rows, at = oc.fetch(oc.load_chain, underlying, expiry)
    except (dd.DhanError, IndexError) as e:
        st.caption(f"No {name} option chain: {e}")
        return
    df = oc.regular_strikes(rows, underlying)
    if df.empty:
        st.caption(f"Empty {name} option chain.")
        return
    st.caption(f"{name} {price:,.2f} · nearest expiry {expiry} (the one the strategy trades) · {at} IST"
               f" · the charts update every {CHARTS_EVERY} seconds")
    oc.atm_section(name, underlying, df, price, prefix="ix")


# Days from the entry to the option's expiry, in buckets: are the early, dear days of a monthly series worse?
DTE_BUCKETS = [(7, "≤ 7 days"), (14, "8–14 days"), (21, "15–21 days"), (999, "22+ days")]


def expiry_of(row) -> str | None:
    """A trade's expiry: saved with it since 29 Nov 2026, else read from its symbol ("KAYNES 29DEC 6000 CE")."""
    if isinstance(row.get("expiry"), str):
        return row["expiry"]
    try:
        entered = datetime.fromtimestamp(row["entry_time"] / 1000, fs.IST).date()
        day = datetime.strptime(f"{str(row['symbol']).split()[1]}{entered.year}", "%d%b%Y").date()
        return (day if day >= entered else day.replace(year=day.year + 1)).isoformat()
    except (ValueError, IndexError, KeyError, TypeError):
        return None


def dte_split(trades: pd.DataFrame) -> None:
    """Trades, win rate and net P&L by days to expiry at entry."""
    if trades.empty:
        return
    days = pd.Series([rsi_cross.days_left(expiry_of(r), r["entry_time"]) for _, r in trades.iterrows()],
                     index=trades.index, dtype="float")
    bucket = pd.cut(days, [-1] + [d for d, _ in DTE_BUCKETS], labels=[label for _, label in DTE_BUCKETS])
    table = trades.assign(DTE=bucket).groupby("DTE", observed=True)["net"].agg(
        Trades="count", Won=lambda n: int((n > 0).sum()), Net="sum").reset_index()
    if table.empty:
        return
    table["Win %"] = (100 * table["Won"] / table["Trades"]).round(1)
    table["Net ₹"] = table.pop("Net").round(0)
    st.markdown("**By days to expiry at entry**")
    st.dataframe(table.rename(columns={"DTE": "Days to expiry"}), hide_index=True, width="content")

def chartink(symbol) -> str:
    """The underlying's Chartink chart with the OPTIONS pages' snapshot; the symbol after "#" is the link's text
    ("KAYNES 29DEC 6000 CE" opens KAYNES)."""
    return f"{OPTIONS_SNAPSHOT}&symbol={quote(str(symbol).split()[0], safe='')}#{symbol}"


def linked(frame: pd.DataFrame, *columns: str) -> dict:
    """Turns `columns` of the frame into Chartink links (in place) and returns their column_config."""
    config = {}
    for column in columns:
        if column in frame:
            frame[column] = frame[column].map(chartink)
            config[column] = st.column_config.LinkColumn(column, display_text=r"#(.+)$",
                                                         help="Opens the underlying's chart, with your indicators")
    return config


def table(frame: pd.DataFrame, *columns: str, key: str | None = None, details: list[dict] | None = None,
          **kwargs) -> None:
    """st.dataframe with `columns` as Chartink links; with a key, a picked row opens its details (row_details.py):
    `details` the full records behind the rows."""
    frame = frame.copy()
    config = linked(frame, *columns)
    if "Required ₹" in frame:
        config["Required ₹"] = st.column_config.NumberColumn(format="₹%.2f", help="Entry × Qty + Charges")
    if key:
        import row_details

        row_details.table(frame, key, details=details, column_config=config,
                          title=lambda r: r.get("symbol") or r.get("Option") or r.get("Underlying") or "Details", **kwargs)
    else:
        st.dataframe(frame, column_config=config, hide_index=True, **kwargs)



def show_rsi_opt(history: pd.DataFrame, account: dict) -> None:
    """OPT RSI (rsi_opt.py): the RSI 2H / 4H / Daily triggers of the stocks and indices, bought through the
    ATM CE / PE once its 15m / 30m candle agrees. Totals, open positions, today's watched triggers, trades."""
    st.divider()
    st.subheader("OPT RSI · RSI trigger, confirmed on the ATM option")
    with st.expander("📖 The rules"):
        st.caption(f"An F&O stock with a {rsi_opt.oha.ATR_RULE}, or NIFTY / BANKNIFTY, on the RSI 2H, 4H or Daily scans today: bullish → its ATM CE, bearish → its ATM PE. "
                   "Bought (1 lot) at the close of the option's first 15m or 30m candle after the trigger that is a strong HA "
                   "candle (as the HA CE / PE alerts) or a green candle with a higher high. SL the previous HA candle's low, "
                   "trailed to each 15-minute HA low; squared off at 3:15 PM. Same-day triggers only, one entry per side a day.")
    trades = history[history["System"] == rsi_opt.SYSTEM]
    positions = [p for p in account["positions"] if p.get("system") == rsi_opt.SYSTEM]
    open_pnl = sum((p["ltp"] - p["entry"]) * p["qty"] for p in positions if p.get("ltp"))
    m = st.columns(4)
    m[0].metric("Net P&L (closed)", f"₹{trades['net'].sum():,.0f}", help=atp.spread_help(trades))
    m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
    m[2].metric("Trades closed", len(trades))
    m[3].metric("Win rate", f"{100 * (trades['net'] > 0).mean():.1f}%" if len(trades) else "—")
    if positions:
        st.markdown(f"**Open ({len(positions)})**")
        table(pd.DataFrame([{"Entered": atp.when(p["time"]), "Option": p["symbol"], "Why": p.get("why"),
                                    "Qty": p["qty"], "Entry": p["entry"],
                                    "Required ₹": atp.required_money(p["entry"], p["qty"], p.get("charges")),
                                    "SL now": p.get("stop"), "LTP": p.get("ltp"),
                                    "P&L ₹": round((p["ltp"] - p["entry"]) * p["qty"]) if p.get("ltp") else None}
                                   for p in positions]), "Option", width="stretch", key="rsi-open", details=positions)
    watch = (account.get("rsi_opt") or {}).get("watch") or {}
    if watch:
        with st.expander(f"Triggers of {account['rsi_opt']['day']}: {len(watch)}"):
            table(pd.DataFrame([{"Underlying": w["symbol"], "Option": w["leg"], "RSI": "/".join(w["timeframes"]),
                                        "Seen": atp.when(w["since"] * 1000), "Status": w["status"]}
                                       for w in watch.values()]), "Underlying", width="stretch")
    if not trades.empty:
        st.markdown(f"**Closed ({len(trades)})**")
        table(trades.assign(Entered=trades["entry_time"].map(atp.when), Exited=trades["exit_time"].map(atp.when),
                                   Why=trades["strategies"].map(lambda v: v[0] if isinstance(v, list) and v else None))
                     [["Exited", "symbol", "Why", "qty", "entry", "exit", "reason", "net", "Entered"]]
                     .assign(**{"Required ₹": [atp.required_money(e, q, c) for e, q, c in
                                                zip(trades["entry"], trades["qty"], trades["charges"])]}),
                     "symbol", width="stretch", key="rsi-closed", details=trades.to_dict("records"))
        dte_split(trades)


def show_rsi_cross(history: pd.DataFrame, account: dict) -> None:
    """OPT RSI X (rsi_cross.py): the stock's own RSI 60 / SMA 14 cross on 2H, 4H, Daily, bought straight through
    the ATM CE / PE. Totals, open positions, today's triggers, trades, by timeframe and days to expiry."""
    st.divider()
    st.subheader(f"{rsi_cross.SYSTEM} · stock RSI / SMA 14 cross, straight into the ATM option")
    with st.expander("📖 The rules"):
        st.caption(f"NIFTY, BANKNIFTY and F&O stocks with a {rsi_cross.oha.ATR_RULE}, on their own 2H, 4H or Daily candle. "
                   "CE: SMA 14 of the RSI 14 above 40, and the previous candle closed at or below the price's SMA 14 (or RSI 60) "
                   "while this one is above it. PE: the mirror (SMA of RSI below 60; below the SMA 14, or RSI under 40). "
                   "Bought (1 lot) at the candle's open if it opens past the level, else at its close (a close after 3 PM: "
                   "the next 9:15 AM open). No CE on a day it opens above the previous day's high, no PE below its low. "
                   "2H: SL the option's previous 2H HA candle low, trailed; out at 3:15 PM. 4H / Daily: held with the futures RSI exit on the "
                   "option's premium (SL its previous 2H low or 1.5% below; at +3% a 1.5% trail; profit lock at 1.5R trailing 2.5x its "
                   "daily ATR; out when its 30m SMA RSI is below 40); out by "
                   f"3:15 PM of the day before expiry. Stock options roll to the next month with {rsi_cross.ROLL_DAYS} days or fewer left. "
                   "Run beside OPT RSI to compare.")
    trades = history[history["System"] == rsi_cross.SYSTEM]
    positions = [p for p in account["positions"] if p.get("system") == rsi_cross.SYSTEM]
    open_pnl = sum((p["ltp"] - p["entry"]) * p["qty"] for p in positions if p.get("ltp"))
    m = st.columns(4)
    m[0].metric("Net P&L (closed)", f"₹{trades['net'].sum():,.0f}", help=atp.spread_help(trades))
    m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
    m[2].metric("Trades closed", len(trades))
    m[3].metric("Win rate", f"{100 * (trades['net'] > 0).mean():.1f}%" if len(trades) else "—")
    if positions:
        st.markdown(f"**Open ({len(positions)})**")
        table(pd.DataFrame([{"Entered": atp.when(p["time"]), "Option": p["symbol"], "TF": p.get("frame"),
                                    "Why": p.get("why"), "Qty": p["qty"], "Entry": p["entry"], "SL now": p.get("stop"),
                                    "Required ₹": atp.required_money(p["entry"], p["qty"], p.get("charges")),
                                    "LTP": p.get("ltp"),
                                    "P&L ₹": round((p["ltp"] - p["entry"]) * p["qty"]) if p.get("ltp") else None,
                                    "Days to expiry": rsi_cross.days_left(p.get("expiry"), p["time"])}
                                   for p in positions]), "Option", width="stretch", key="rsix-open", details=positions)
    state = account.get("rsi_cross") or {}
    seen = state.get("seen") or []
    if seen:
        with st.expander(f"Triggers of {state.get('day')}: {len(seen)}"):
            table(pd.DataFrame([{"At": atp.when(r["moment"] * 1000), "Underlying": r["symbol"], "Option": r["leg"],
                                        "TF": r["frame"], "Cross": r["rule"], "At the candle's": r["when"],
                                        "RSI": r.get("rsi"), "SMA RSI": r.get("sma_rsi"), "Status": r["status"]}
                                       for r in seen]), "Underlying", width="stretch")
    if not trades.empty:
        st.markdown(f"**Closed ({len(trades)})**")
        frames = trades.get("frame", pd.Series(index=trades.index, dtype="object"))
        table(trades.assign(Entered=trades["entry_time"].map(atp.when), Exited=trades["exit_time"].map(atp.when),
                                   TF=frames, Why=trades["strategies"].map(lambda v: v[0] if isinstance(v, list) and v else None))
                     [["Exited", "symbol", "TF", "Why", "qty", "entry", "exit", "reason", "net", "Entered"]]
                     .assign(**{"Required ₹": [atp.required_money(e, q, c) for e, q, c in
                                                zip(trades["entry"], trades["qty"], trades["charges"])]}),
                     "symbol", width="stretch", key="rsix-closed", details=trades.to_dict("records"))
        by = trades.assign(TF=frames).groupby("TF")["net"].agg(Trades="count", Won=lambda n: int((n > 0).sum()),
                                                              Net="sum").reset_index()
        by["Win %"] = (100 * by["Won"] / by["Trades"]).round(1)
        by["Net ₹"] = by.pop("Net").round(0)
        st.markdown("**By timeframe**")
        st.dataframe(by, hide_index=True, width="content")
        dte_split(trades)


def index_chart(name: str) -> None:
    """NIFTY / BANKNIFTY tab: the index's chart as the Pre open page's (Dhan candles 15m to Daily, SMA 8 / 20 / 50,
    the index's volume profile levels and CPRs), and a link opening it in a new browser tab."""
    import pre_open_page as pop

    st.link_button(f"↗ Open the {name} chart in a new tab", f"{pop.CHART_PAGE}?stock={name}&kind=index&tf=15m")
    import nse_daily

    deliv = nse_daily.delivery_text(name)
    if deliv:
        st.caption(f"Delivery: {deliv} · its stocks' delivery % weighted by turnover (NSE); 🔥 at "
                   f"{nse_daily.INDEX_HOT:g}× the 5-day average, marked on the chart")
    try:
        feed = pop.index_feed(name)
    except (dd.DhanError, OSError, ValueError) as e:
        st.error(f"No {name} candles: {e}")
        return
    pop.show_chart([name], {}, {}, key=f"index-tab-{name}", stock=name, start_tf="15m", feed=feed)


OPTION_SYSTEMS = ("OPT ATM HA", "OPT RSI", "OPT RSI X")


def show_otm_compare(history: pd.DataFrame, name: str) -> None:
    """ATM vs out of the money: the index's OPT ATM HA trades (the RSI ones are always ATM) by how many strikes out
    they were bought (trades before the setting, 3 Dec 2026, were all at the ATM): how often the SL took them out
    at a loss, how much those lost, and the net."""
    st.divider()
    st.subheader(f"{name} · ATM vs OTM strikes")
    t = history[history["System"].isin(OPTION_SYSTEMS)].copy()
    t = t[t["symbol"].astype(str).str.split().str[0] == name]
    if t.empty:
        st.caption(f"No {name} option trades yet.")
        return
    t["Strike"] = t["otm"].fillna(0).astype(int) if "otm" in t else 0
    t["Strike"] = t["Strike"].map(lambda n: "ATM" if n == 0 else f"{n} out")
    stopped = t["reason"].astype(str).str.contains("SL|Stop", case=False) & (t["net"] < 0)
    t["_stopped"], t["_win"] = stopped, t["net"] > 0
    t["_loss %"] = ((t["exit"] - t["entry"]) / t["entry"] * 100).where(stopped)
    rows = []
    for (system, strike), g in t.groupby(["System", "Strike"]):
        rows.append({"Strategy": system, "Strike": strike, "Trades": len(g),
                     "Won %": round(g["_win"].mean() * 100), "Stopped at a loss %": round(g["_stopped"].mean() * 100),
                     "Avg stopped loss ₹": round(g.loc[g["_stopped"], "net"].mean()) if g["_stopped"].any() else None,
                     "Avg stopped loss % of premium": round(g["_loss %"].mean(), 1) if g["_stopped"].any() else None,
                     "Avg premium": round(g["entry"].mean(), 1), "Net per trade ₹": round(g["net"].mean()),
                     "Net ₹": round(g["net"].sum())})
    table = pd.DataFrame(rows).sort_values(["Strategy", "Strike"])
    st.dataframe(table, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(c, format="localized")
                                for c in ("Avg stopped loss ₹", "Net per trade ₹", "Net ₹")})
    st.caption("Strike: how many strikes out of the money the option was bought (the box above). Stopped at a loss: "
               "closed by the SL or trailing SL below the entry (a trailing SL above the entry counts as a win). "
               "Before 3 Dec 2026 every trade was at the ATM. A few weeks of trades are needed before the rows mean much.")


def otm_choice(account: dict, name: str) -> None:
    """How many strikes out of the money the index's OPT ATM HA options are bought (OPT RSI and RSI X: always ATM): saved by
    an Auto trader run (action "otm"), so it holds for every run after it."""
    saved = (account.get("otm_steps") or {}).get(name, dd.OTM_STEPS.get(name, 0))
    pending = st.session_state.get(f"otm-pending-{name}")
    step = dd.INDICES[name]["step"]

    def label(n: int) -> str:
        return "ATM" if n == 0 else f"{n} out (CE ATM+{n * step:g}, PE ATM−{n * step:g})"

    def changed() -> None:
        n = st.session_state[f"otm-{name}-{saved}"]
        if atp.dispatch("otm", f"{name}={n}"):
            st.session_state[f"otm-pending-{name}"] = n
            st.toast(f"{name}: {label(n)} from the next trade. Saved by a run in about a minute; reload then.")

    st.selectbox(f"{name} strike: strikes out of the money", list(range(dd.MAX_OTM + 1)), index=saved,
                 format_func=label, key=f"otm-{name}-{saved}", on_change=changed,
                 help="For OPT ATM HA (and SELL ATM HA) on this index: 0 trades the ATM; 1 buys the CE one strike above "
                      "the ATM and the PE one strike below. OPT RSI and OPT RSI X always trade the ATM (their trigger is "
                      "the index's RSI). Open positions keep their strike.")
    if pending is not None and pending != saved:
        st.caption(f"Saving {label(pending)}: the run takes about a minute (reload to see it).")


def main() -> None:
    st.set_page_config(page_title="Auto Options Buying", page_icon="📈", layout="wide")
    st.title("📈 Auto Options Buying")
    import strategies

    strategies.show_glossary(["OPT ATM HA", "OPT OTM HA live", "OPT STK HA", "OPT RSI", "OPT RSI X"])
    account, error = atp.load_account()
    top = st.columns([1, 1, 4])
    if top[0].button("↻ Reload", width="stretch", key="index-reload"):
        atp.load_account.clear()
        atp.listing.clear()
        st.rerun()
    if top[1].button("▶ Run now", width="stretch", key="index-run", help="Check the positions and signals now"):
        if atp.dispatch("run"):
            st.toast("Started a run: it takes about a minute. Reload then.")
    top[2].caption(f"[Runs on GitHub]({atp.RUNS_URL}) · the same account and runs as the Auto trader tab. "
                   f"Last run {atp.when((account or {}).get('updated'))}.")
    atp.live((account or {}).get("updated"))
    trader, stocks_tab, results_tab, *charts = st.tabs(["🤖 Autotrader", "📊 Stocks", "🏆 Stock results"]
                                                       + [f"📈 {n}" for n in dd.INDICES])
    for tab, index in zip(charts, dd.INDICES):
        with tab:
            index_chart(index)
    with trader:
        trader_body(account, error)
    with stocks_tab:
        if account is None:
            st.info(error)
        else:
            stocks_body(account)
    with results_tab:
        stock_results()


def trader_body(account: dict | None, error: str) -> None:
    """The Autotrader tab: the OPT ATM HA strategy and the retired HA IDX trades."""
    if account is None:
        st.info(error)
        return

    with st.expander("📖 The rules"):
        st.caption(f"**{opt_atm.NAME}** (NIFTY and BANKNIFTY, nearest expiry, 1 lot): buys the ATM CE or PE at the close "
                   "of the Option chain page's star: a 15-minute Heikin Ashi candle that completes solid green (no "
                   "lower wick) right after a red one. SL at the previous HA candle's low, moved up to each completed "
                   "HA candle's low; squared off at 3:15 PM. Prices: 1-minute bars, LTP as of the last run.")
    # One index for the whole page: the totals, positions, trades, the index chart and the CE / PE charts.
    name = st.segmented_control("Index", list(dd.INDICES), default="NIFTY", key="index-page-symbol") or "NIFTY"
    otm_choice(account, name)
    history = atp.load_trades("trades")
    mine = history[history["System"] == opt_atm.SYSTEM]
    trades = mine[mine["symbol"].astype(str).str.startswith(f"{name} ")]  # e.g. "NIFTY 01DEC 25350 PE"
    positions = [p for p in account["positions"] if p.get("system") == opt_atm.SYSTEM and p.get("underlying") == name]
    # The option's last price is saved by each run (Dhan), not looked up here.
    quotes = {p["symbol"]: {"price": p.get("ltp"), "prev": None} for p in positions if p.get("ltp")}

    def unrealized(p):
        q = quotes.get(p["symbol"])
        return None if not q else round((q["price"] - p["entry"]) * p["qty"], 2)

    atp.show_index(trades, positions, unrealized, quotes, symbol=name, link=chartink,
                   link_column=linked(pd.DataFrame(columns=["Symbol"]), "Symbol")["Symbol"])
    option_charts(name)
    show_otm_compare(history, name)
    # OPT RSI and OPT RSI X: their buys were switched off on 23 Dec 2026 and removed from this page on 26 Dec 2026;
    # their signals still open the SELL / HEDGED trades (Auto Options selling page). show_rsi_opt / show_rsi_cross kept.

    # The retired HA IDX strategies (24 Nov 2026): their trades, and any position until its exit.
    retired = history[history["System"].isin(list(atp.INDEX_SYSTEMS))]
    still_open = [p for p in account["positions"] if p.get("system") in atp.INDEX_SYSTEMS]
    if not retired.empty or still_open:
        with st.expander(f"Retired HA IDX strategies: {len(retired)} trades, net ₹{retired['net'].sum():,.0f}"
                         + (f", {len(still_open)} still open" if still_open else "")):
            if still_open:
                st.dataframe(pd.DataFrame([{"Symbol": p["symbol"], "Strategy": p["system"], "Side": p["side"],
                                            "Entry": p["entry"], "SL": p.get("stop")} for p in still_open]),
                             hide_index=True, width="stretch")
            st.dataframe(retired.assign(Entered=retired["entry_time"].map(atp.when),
                                        Exited=retired["exit_time"].map(atp.when))
                         [["Exited", "symbol", "System", "side", "qty", "entry", "exit", "reason", "net", "Entered"]],
                         hide_index=True, width="stretch")


# --- Stocks: OPT STK HA, the NIFTY tab's rule on the ATM CE / PE of the stocks picked --------------------------
@st.cache_data(ttl=6 * 3600, show_spinner=False)
def stock_names() -> list[str]:
    return [u["name"] for u in opt_stk.stocks()]


def stock_choice(account: dict) -> list[str]:
    """The stocks OPT STK HA trades: picked here, saved by an Auto trader run (action "stk-ha")."""
    saved = account.get("stk_ha_stocks") or []
    names = stock_names()
    pending = st.session_state.get("stk-pending")
    with st.form("stk-pick"):
        picked = st.multiselect(f"Stocks to auto trade ({len(names)} F&O option stocks)", names,
                                default=[n for n in (pending if pending is not None else saved) if n in names],
                                placeholder="Choose stocks")
        go_ = st.form_submit_button("💾 Save the stocks", type="primary")
    if go_ and picked != saved:
        if atp.dispatch("stk-ha", ",".join(picked)):
            st.session_state["stk-pending"] = picked
            st.toast("Saved by a run in about a minute; reload then. Trades from the next run on.")
    if pending is not None and pending != saved:
        st.caption(f"Saving {len(pending)} stock(s): the run takes about a minute (reload to see it).")
    st.caption(f"Trading now: **{', '.join(saved) or 'none'}**. Each run checks every stock picked (about 4 "
               "seconds each, the option chain's limit), so a long list makes the runs slower.")
    return saved


def stocks_body(account: dict) -> None:
    """The Stocks tab: the stocks to trade, OPT STK HA's open positions and closed trades, and a stock's CE / PE
    charts."""
    with st.expander("📖 The rules"):
        st.caption(f"**{opt_stk.NAME}**: the NIFTY tab's rule on each picked stock's ATM CE and PE (this month's "
                   "expiry; the next month's from 5 days before it), 1 lot: bought at the close of a 15-minute Heikin "
                   "Ashi candle that completes solid green (no lower wick) right after a red one. SL at the previous HA "
                   "candle's low, moved up to each completed HA candle's low; squared off at 3:15 PM, no entries from "
                   "3 PM.")
    saved = stock_choice(account)
    pre_open_triggers(account)
    history = atp.load_trades("trades")
    trades = history[history["System"] == opt_stk.SYSTEM]
    positions = [p for p in account["positions"] if p.get("system") == opt_stk.SYSTEM]

    def unrealized(p):
        return None if p.get("ltp") is None else round((p["ltp"] - p["entry"]) * p["qty"], 2)

    today = datetime.now(dd.IST).date()
    stats = st.columns(5)
    stats[0].metric("Net P&L (closed)", f"₹{trades['net'].sum():,.0f}", help=atp.spread_help(trades))
    stats[1].metric("Today (closed)", f"₹{trades.loc[trades['Date'] == today, 'net'].sum():,.0f}")
    stats[2].metric("Open P&L", f"₹{sum(v for v in map(unrealized, positions) if v is not None):,.0f}")
    stats[3].metric("Trades closed", len(trades))
    stats[4].metric("Win rate", f"{100 * (trades['net'] > 0).mean():.1f}%" if len(trades) else "—")
    st.markdown(f"**Open ({len(positions)})**")
    if positions:
        table = pd.DataFrame([{"Option": p["symbol"], "From": f"Pre open {p['frame']}" if p.get("frame") else "Picked",
                               "Qty": p["qty"], "Entry": p["entry"], "LTP": p.get("ltp"),
                               "Required ₹": atp.required_money(p["entry"], p["qty"], p.get("charges")),
                               "Initial SL": p["sl"], "Trailing SL": p.get("stop"), "Unrealized ₹": unrealized(p),
                               "Entered": atp.when(p["time"]), "Why": p.get("why", "")} for p in positions])
        picked = st.dataframe(table, hide_index=True, width="stretch", on_select="rerun",
                              selection_mode="single-row", key="stk-open",
                              column_config={"Required ₹": st.column_config.NumberColumn(
                                  format="₹%.2f", help="Entry × Qty + Charges")})
        if picked.selection.rows:
            position = positions[picked.selection.rows[0]]
            label = atp.REQUESTS["exit"]
            act = st.columns([1, 3])
            if act[0].button("🔎 Details", key=f"stk-details-{position['id']}"):
                import row_details

                row_details.popup(position, position["symbol"], table.iloc[picked.selection.rows[0]].to_dict())
            if act[1].button(f"{label}: {position['symbol']}", key=f"stk-exit-{position['id']}"):
                if atp.dispatch("exit", position["id"]):
                    st.toast(f"Sent: {label} for {position['symbol']}. Applies in about a minute; Reload then.")
        else:
            st.caption("Select a row for its details or to exit it now. LTP: as of the last run.")
    else:
        st.caption("None open.")
    if not trades.empty:
        by_stock = trades.assign(Stock=trades["symbol"].astype(str).str.split().str[0])
        left, right = st.columns([3, 2])
        with left:
            st.markdown("**Closed trades**")
            frame = trades["frame"] if "frame" in trades else pd.Series("", index=trades.index)
            import row_details

            done = (trades.assign(Exited=trades["exit_time"].map(atp.when), Entered=trades["entry_time"].map(atp.when),
                                  From=frame.map(lambda f: f"Pre open {f}" if isinstance(f, str) and f else "Picked"))
                    .sort_values("exit_time", ascending=False))
            done["Required ₹"] = [atp.required_money(e, q, c) for e, q, c in
                                  zip(done["entry"], done["qty"], done["charges"])]
            row_details.table(done[["Exited", "symbol", "From", "qty", "entry", "Required ₹", "exit", "sl", "reason",
                                    "gross", "charges", "net", "Entered"]], "stk-closed",
                              details=done.to_dict("records"),
                              title=lambda r: r.get("symbol", "Trade"), width="stretch",
                              column_config={"Required ₹": st.column_config.NumberColumn(
                                  format="₹%.2f", help="Entry × Qty + Charges")})
        with right:
            st.markdown("**By stock**")
            st.dataframe(by_stock.groupby("Stock").agg(Trades=("net", "size"), Won=("net", lambda x: int((x > 0).sum())),
                                                       Net=("net", "sum")).sort_values("Net", ascending=False)
                         .round(0), width="stretch")
    else:
        st.caption("No closed stock option trades yet.")

    st.divider()
    names = saved or stock_names()
    if not oc.connected():
        st.caption("ATM CE / PE charts: the data feed is not set up in the app's secrets.")
        return
    name = st.selectbox("CE / PE charts of", names, key="stk-chart-stock")
    stock_option_charts(name)


def pre_open_triggers(account: dict) -> None:
    """The switch for trading the Pre open VP RULES triggers (saved by a run, action "stk-vp"), and today's
    triggers with what became of them (account["stk_vp"]["watch"])."""
    on = account.get("stk_vp_on", True)

    def changed():
        want = st.session_state[f"stk-vp-{on}"]
        if atp.dispatch("stk-vp", "on" if want else "off"):
            st.toast("Saved by a run in about a minute; reload then.")
    st.toggle("Also trade the Pre open VP RULES triggers (Bullish → CE, Bearish → PE, on the trigger's timeframe)",
              value=on, key=f"stk-vp-{on}", on_change=changed)
    with st.expander("📖 The rules"):
        st.caption("Once every 15-minute candle the runs find each stock's VP RULES Bullish / Bearish break of today "
                   "(Daily: yesterday's candle) on 15m, 2H, 4H and Daily, and take that moment's ATM CE (Bullish) or PE "
                   "(Bearish). It is bought at the first Heikin Ashi candle of the option on the same timeframe that "
                   "completes solid green right after a red one, at or after the trigger; SL: the previous HA candle's "
                   "low, trailed to each completed HA candle's low. 15m and 2H: squared off at 3:15 PM, no entries "
                   "from 3 PM; 4H and Daily: held to the SL or the day before expiry. A stock's CE / PE is held once.")
    state = account.get("stk_vp") or {}
    watch = state.get("watch") or {}
    if state.get("day") != datetime.now(dd.IST).date().isoformat() or not watch:
        st.caption("No Pre open triggers today yet.")
        return
    rows = [{"Stock": w["stock"], "Timeframe": w["tf"], "Leg": w["leg"], "Strike": w.get("strike"),
             "Triggered": datetime.fromtimestamp(w["time"], dd.IST).strftime("%d %b %H:%M"), "Status": w["status"],
             "Why": w["why"]} for w in watch.values()]
    with st.expander(f"Today's Pre open triggers ({len(rows)}: "
                     f"{sum(r['Status'] == 'entered' for r in rows)} entered, "
                     f"{sum(r['Status'] == 'watching' for r in rows)} watched)"):
        st.dataframe(pd.DataFrame(rows).sort_values("Triggered", ascending=False), hide_index=True, width="stretch")


@st.fragment(run_every=CHARTS_EVERY)
def stock_option_charts(name: str) -> None:
    """A stock's ATM CE / PE charts (the expiry OPT STK HA trades), as the NIFTY tab's."""
    import rsi_opt
    underlying = rsi_opt.underlying(name)
    if underlying is None:
        st.caption(f"No strike data for {name}.")
        return
    try:
        expiries = oc.fetch(oc.load_expiries, underlying)
        expiry = rsi_cross.pick_expiry(expiries, datetime.now(dd.IST).date(), "OPTSTK")
        price, rows, at = oc.fetch(oc.load_chain, underlying, expiry)
    except (dd.DhanError, IndexError) as e:
        st.caption(f"No {name} option chain: {e}")
        return
    df = oc.regular_strikes(rows, underlying)
    if df.empty:
        st.caption(f"Empty {name} option chain.")
        return
    st.caption(f"{name} {price:,.2f} · expiry {expiry} (the one the strategy trades) · {at} IST"
               f" · the charts update every {CHARTS_EVERY} seconds")
    oc.atm_section(name, underlying, df, price, prefix="stk")


# --- Stock results: the same rule replayed over a session on every stock, the top gainers and losers -----------
RESULT_TOP = 10


@st.cache_data(ttl=15 * 60, show_spinner=False)
def stock_row(name: str, day: str | None, stamp: str) -> dict | None:
    """opt_stk.stock_result of one stock as a row (`day`: that session, None the last one); None when its data
    isn't there. `stamp` (the 15-minute candle) works it out again when a candle finishes."""
    import rsi_opt
    now = datetime.now(dd.IST)
    u = rsi_opt.underlying(name)
    lot = {i["symbol"]: i["lot"] for i in fs.load_instruments()}.get(name)
    if u is None or not lot:
        return None
    try:
        expiry = opt_stk.expiry_of(u, now.date(), stock_expiry_cache())
        got = opt_stk.stock_result(u, expiry, lot, now, datetime.fromisoformat(day).date() if day else None)
    except (dd.DhanError, IndexError, ValueError, KeyError, StopIteration):
        return None
    row = {"Stock": name, "Session": got["day"].isoformat(), "Strike": got["strike"], "Lot": lot}
    net_all = 0.0
    for leg in opt_stk.LEGS:
        trades = got[leg]
        net = sum((t["exit"] - t["entry"]) * lot - opt_atm.charges(t["entry"] * lot, t["exit"] * lot) for t in trades)
        row[f"{leg} trades"] = len(trades)
        row[f"{leg} won"] = sum(t["exit"] > t["entry"] for t in trades)
        row[f"{leg} net ₹"] = round(net)
        row[f"{leg} %"] = round(sum(t["exit"] / t["entry"] - 1 for t in trades) * 100, 1) if trades else None
        row[f"_{leg}"] = trades
        net_all += net
    row["Net ₹"] = round(net_all)
    row["Open"] = sum(t["reason"] == "open" for leg in opt_stk.LEGS for t in got[leg])
    return row


@st.cache_resource(ttl=6 * 3600)
def stock_expiry_cache() -> dict:
    """The stock option expiry, asked once for all the stocks (opt_stk.expiry_of)."""
    return {}


def scan_results(day: str | None, stamp: str) -> tuple[list[dict], list[str]]:
    """stock_row of every stock, with a progress bar, and the stocks without data."""
    names = stock_names()
    bar = st.progress(0.0, text="Replaying the rule on each stock's CE and PE...")
    rows, failed = [], []
    for k, name in enumerate(names):
        bar.progress((k + 1) / len(names), text=f"{name} ({k + 1}/{len(names)})")
        row = stock_row(name, day, stamp)
        (rows.append(row) if row else failed.append(name))
    bar.empty()
    return rows, failed


def stock_results() -> None:
    """The Stock results tab: every stock's opening-ATM CE and PE with the NIFTY tab's rule replayed over a
    session, the top gainers and losers by net rupees (1 lot)."""
    import candle_store as cs
    with st.expander("📖 The rules"):
        st.caption("Each F&O option stock's CE and PE at the session's opening ATM strike (the expiry OPT STK HA "
                   "trades), with the rule replayed over the session: bought at the close of each 15-minute HA candle "
                   "that completes solid green after a red one, out at the trailing HA-low SL or 3:15 PM, then the "
                   "next one, 1 lot. Net ₹ after charges. A replay of the rule, not trades made.")
    c1, c2 = st.columns([2, 3])
    back = c1.selectbox("Session", [0, 1, 2, 3], format_func=lambda n: "The last one" if n == 0 else f"{n} back",
                        key="stk-res-day", help="The 1-minute option bars go back 4 days")
    if not c2.toggle("Run the scan (about 8 minutes the first time, the option chains are rate limited; kept 15 minutes)", key="stk-res-run"):
        st.info("Turn on the scan to see the top gainers and losers.")
        return
    day = None
    if back:
        days = sorted({datetime.fromtimestamp(b[0], dd.IST).date().isoformat()
                       for b in dd.underlying_candles(dd.NIFTY, minutes=15, days=8)})
        if len(days) <= back:
            st.info("Not that many sessions in the data.")
            return
        day = days[-1 - back]
    rows, failed = scan_results(day, cs.bucket(15))
    if failed:
        st.caption(f"No data for {len(failed)}: {', '.join(failed)}")
    if not rows:
        st.info("No results.")
        return
    table = pd.DataFrame(rows).sort_values("Net ₹", ascending=False).reset_index(drop=True)
    st.caption(f"Session {table['Session'].iloc[0]} · {len(table)} stocks · "
               f"{int((table['Net ₹'] > 0).sum())} up, {int((table['Net ₹'] < 0).sum())} down, "
               f"{int((table[['CE trades', 'PE trades']].sum(axis=1) == 0).sum())} without a trade · net "
               f"₹{table['Net ₹'].sum():,.0f}")
    shown = ["Stock", "Net ₹", "CE trades", "CE won", "CE net ₹", "CE %", "PE trades", "PE won", "PE net ₹", "PE %",
             "Strike", "Lot", "Open"]
    fmt = {c: st.column_config.NumberColumn(c, format="localized") for c in ("Net ₹", "CE net ₹", "PE net ₹")}
    left, right = st.columns(2)
    with left:
        st.markdown(f"**🟢 Top gainers**")
        st.dataframe(table[table["Net ₹"] > 0].head(RESULT_TOP)[shown], hide_index=True, width="stretch",
                     column_config=fmt)
    with right:
        st.markdown(f"**🔴 Top losers**")
        st.dataframe(table[table["Net ₹"] < 0].sort_values("Net ₹").head(RESULT_TOP)[shown], hide_index=True,
                     width="stretch", column_config=fmt)
    with st.expander(f"All {len(table)} stocks"):
        st.dataframe(table[shown], hide_index=True, width="stretch", column_config=fmt)
    pick = st.selectbox("Trades of", table["Stock"], key="stk-res-pick")
    one = table[table["Stock"] == pick].iloc[0]
    trades = [{"Leg": leg, "In": datetime.fromtimestamp(t["in"], dd.IST).strftime("%H:%M"), "Entry": t["entry"],
               "SL": round(t["sl"], 2), "Out": datetime.fromtimestamp(t["out"], dd.IST).strftime("%H:%M") if t["out"] else "",
               "Exit": t["exit"], "Why": t["reason"], "Points": round(t["exit"] - t["entry"], 2)}
              for leg in opt_stk.LEGS for t in one[f"_{leg}"]]
    if trades:
        st.dataframe(pd.DataFrame(trades).sort_values("In"), hide_index=True, width="stretch")
    else:
        st.caption(f"No trades on {pick}'s CE or PE that session.")
    st.caption(f"Open: trades still open at the time of the scan (valued at the last price). %: the sum of each "
               f"trade's change on its premium. Strike: the ATM at the session's open. Lot sizes from the F&O list.")


if __name__ == "__main__":
    main()
