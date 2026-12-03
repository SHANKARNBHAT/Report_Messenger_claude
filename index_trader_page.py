"""
Autotrader INDEX\\FUTURES page: the Auto trader's OPT ATM HA strategy (opt_atm.py), the NIFTY and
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
        st.caption("ATM CE / PE charts: Dhan is not set up in the app's secrets (see the Option chain page).")
        return
    underlying = dd.INDICES[name]
    try:
        expiry = oc.fetch(oc.load_expiries, underlying)[0]
        price, rows, at = oc.fetch(oc.load_chain, underlying, expiry)
    except (dd.DhanError, IndexError) as e:
        st.caption(f"No {name} option chain from Dhan: {e}")
        return
    df = oc.regular_strikes(rows, underlying)
    if df.empty:
        st.caption(f"Empty {name} option chain from Dhan.")
        return
    st.caption(f"{name} {price:,.2f} · nearest expiry {expiry} (the one the strategy trades) · Dhan, {at} IST"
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
                                                         help="Opens the underlying's chart on Chartink, with your indicators")
    return config


def table(frame: pd.DataFrame, *columns: str, **kwargs) -> None:
    """st.dataframe with `columns` as Chartink links."""
    frame = frame.copy()
    st.dataframe(frame, column_config=linked(frame, *columns), hide_index=True, **kwargs)



def show_rsi_opt(history: pd.DataFrame, account: dict) -> None:
    """OPT RSI (rsi_opt.py): the RSI 2H / 4H / Daily triggers of the stocks and indices, bought through the
    ATM CE / PE once its 15m / 30m candle agrees. Totals, open positions, today's watched triggers, trades."""
    st.divider()
    st.subheader("OPT RSI · RSI trigger, confirmed on the ATM option")
    st.caption(f"An F&O stock with a daily ATR above ₹{rsi_opt.MIN_ATR}, or NIFTY / BANKNIFTY, on the RSI 2H, 4H or Daily scans today: bullish → its ATM CE, bearish → its ATM PE. "
               "Bought (1 lot) at the close of the option's first 15m or 30m candle after the trigger that is a strong HA "
               "candle (as the HA CE / PE alerts) or a green candle with a higher high. SL the previous HA candle's low, "
               "trailed to each 15-minute HA low; squared off at 3:15 PM. Same-day triggers only, one entry per side a day.")
    trades = history[history["System"] == rsi_opt.SYSTEM]
    positions = [p for p in account["positions"] if p.get("system") == rsi_opt.SYSTEM]
    open_pnl = sum((p["ltp"] - p["entry"]) * p["qty"] for p in positions if p.get("ltp"))
    m = st.columns(4)
    m[0].metric("Net P&L (closed)", f"₹{trades['net'].sum():,.0f}")
    m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
    m[2].metric("Trades closed", len(trades))
    m[3].metric("Win rate", f"{100 * (trades['net'] > 0).mean():.1f}%" if len(trades) else "—")
    if positions:
        st.markdown(f"**Open ({len(positions)})**")
        table(pd.DataFrame([{"Entered": atp.when(p["time"]), "Option": p["symbol"], "Why": p.get("why"),
                                    "Qty": p["qty"], "Entry": p["entry"], "SL now": p.get("stop"), "LTP": p.get("ltp"),
                                    "P&L ₹": round((p["ltp"] - p["entry"]) * p["qty"]) if p.get("ltp") else None}
                                   for p in positions]), "Option", width="stretch")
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
                     [["Exited", "symbol", "Why", "qty", "entry", "exit", "reason", "net", "Entered"]],
                     "symbol", width="stretch")
        dte_split(trades)


def show_rsi_cross(history: pd.DataFrame, account: dict) -> None:
    """OPT RSI X (rsi_cross.py): the stock's own RSI 60 / SMA 14 cross on 2H, 4H, Daily, bought straight through
    the ATM CE / PE. Totals, open positions, today's triggers, trades, by timeframe and days to expiry."""
    st.divider()
    st.subheader(f"{rsi_cross.SYSTEM} · stock RSI / SMA 14 cross, straight into the ATM option")
    st.caption(f"NIFTY, BANKNIFTY and F&O stocks with a daily ATR above ₹{rsi_cross.MIN_ATR}, on their own 2H, 4H or Daily candle. "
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
    m[0].metric("Net P&L (closed)", f"₹{trades['net'].sum():,.0f}")
    m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
    m[2].metric("Trades closed", len(trades))
    m[3].metric("Win rate", f"{100 * (trades['net'] > 0).mean():.1f}%" if len(trades) else "—")
    if positions:
        st.markdown(f"**Open ({len(positions)})**")
        table(pd.DataFrame([{"Entered": atp.when(p["time"]), "Option": p["symbol"], "TF": p.get("frame"),
                                    "Why": p.get("why"), "Qty": p["qty"], "Entry": p["entry"], "SL now": p.get("stop"),
                                    "LTP": p.get("ltp"),
                                    "P&L ₹": round((p["ltp"] - p["entry"]) * p["qty"]) if p.get("ltp") else None,
                                    "Days to expiry": rsi_cross.days_left(p.get("expiry"), p["time"])}
                                   for p in positions]), "Option", width="stretch")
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
                     [["Exited", "symbol", "TF", "Why", "qty", "entry", "exit", "reason", "net", "Entered"]],
                     "symbol", width="stretch")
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
    try:
        feed = pop.index_feed(name)
    except (dd.DhanError, OSError, ValueError) as e:
        st.error(f"No {name} candles from Dhan: {e}")
        return
    pop.show_chart([name], {}, {}, key=f"index-tab-{name}", stock=name, start_tf="15m", feed=feed)


OPTION_SYSTEMS = ("OPT ATM HA", "OPT RSI", "OPT RSI X")


def show_otm_compare(history: pd.DataFrame, name: str) -> None:
    """ATM vs out of the money: the index's option trades (OPT ATM HA, OPT RSI, OPT RSI X) by how many strikes out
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
    """How many strikes out of the money the index's options are bought (OPT ATM HA, OPT RSI, OPT RSI X): saved by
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
                 help="For OPT ATM HA, OPT RSI and OPT RSI X on this index: 0 buys the ATM; 2 buys the CE two "
                      "strikes above the ATM and the PE two strikes below. Open positions keep their strike.")
    if pending is not None and pending != saved:
        st.caption(f"Saving {label(pending)}: the run takes about a minute (reload to see it).")


def main() -> None:
    st.set_page_config(page_title="Autotrader INDEX\\FUTURES", page_icon="📈", layout="wide")
    st.title("📈 Autotrader INDEX\\FUTURES")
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
    trader, *charts = st.tabs(["🤖 Autotrader"] + [f"📈 {n}" for n in dd.INDICES])
    for tab, index in zip(charts, dd.INDICES):
        with tab:
            index_chart(index)
    with trader:
        trader_body(account, error)


def trader_body(account: dict | None, error: str) -> None:
    """The Autotrader tab: the OPT ATM HA strategy, OPT RSI, OPT RSI X and the retired HA IDX trades."""
    if account is None:
        st.info(error)
        return

    st.caption(f"**{opt_atm.NAME}** (NIFTY and BANKNIFTY, nearest expiry, 1 lot): buys the ATM CE or PE at the close "
               "of the Option chain page's star: a 15-minute Heikin Ashi candle that completes solid green (no "
               "lower wick) right after a red one. SL at the previous HA candle's low, moved up to each completed "
               "HA candle's low; squared off at 3:15 PM. Prices: Dhan's 1-minute bars, LTP as of the last run.")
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
    show_rsi_opt(history, account)
    show_rsi_cross(history, account)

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


if __name__ == "__main__":
    main()
