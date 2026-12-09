"""
Option chain page: the NIFTY, BANKNIFTY or an F&O stock (opt_ha_alert.tradable: daily ATR above ₹100 or 3.5× its strike interval)'s option chain from Dhan (dhan_data.py), the ATM strike and
5 strikes each side of it, with OI, volume, IV and premium changes; and below it the ATM call and put
on 15-minute to 4-hour candles, flagging the planned strategy's entry candle (the first
solid green HA candle, no lower wick, after a red one). At the top, a table of the recent RSI 2H / 4H / Daily
signals (signal_options.py) switches the index / stock to the signal's.

Needs DHAN_CLIENT_ID and DHAN_PIN + DHAN_TOTP_SECRET (or DHAN_ACCESS_TOKEN) in the Streamlit secrets.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import dhan_data as dd
import opt_ha_alert
import option_charts as oc
import option_paper as op
import oi_study
import option_snapshot as snap
import signal_options
import strike_steps

st.set_page_config(page_title="Option chain", page_icon="🧮", layout="wide")
st.title("🧮 Option chain")

SETUP = """
**Dhan is not connected yet.** To connect it (the Dhan Data APIs plan must be active):

1. On [web.dhan.co](https://web.dhan.co) → **Profile** → **Trading & Data APIs**, note your
   **Client ID** and set up **TOTP**; keep the secret key shown under the QR code.
2. In Streamlit Cloud: app → **Settings** → **Secrets** (on this PC: `.streamlit/secrets.toml`), add
   ```toml
   DHAN_CLIENT_ID = "your client id"
   DHAN_PIN = "your Dhan PIN"
   DHAN_TOTP_SECRET = "the TOTP secret key"
   ```
   The access token is then made automatically every day. (Or, instead of the PIN and
   TOTP key, a token made by hand there: `DHAN_ACCESS_TOKEN = "..."`, valid 24 hours.)
3. Reload this page.
"""


# The Chartink chart snapshot of the OPTIONS pages (chartink_dashboard.OPTIONS_SNAPSHOT).
CHARTINK_SNAPSHOT = ("simple-moving-average-simple-moving-average-simple-moving-average-pivot-s2-pivot-copy-pivot-"
                     "simple-moving-average-volume-weighted-moving-averag-chart-snapshot-2")

@st.cache_data(ttl=3600, show_spinner=False)
def load_underlyings(min_atr: float) -> tuple[dict[str, dict], str | None]:
    """NIFTY, BANKNIFTY and the F&O stocks whose daily ATR (14) is above `min_atr` rupees (as the HA CE / PE
    alerts and OPT RSI), biggest ATR first, each with a label for the picker; and why the stocks are
    missing, if they are."""
    out = {name: {**u, "label": name} for name, u in dd.INDICES.items()}
    try:
        frame, _, _ = strike_steps.fno_atr()
    except Exception as e:  # no database or strike intervals: the indices only
        return out, f"Could not read the F&O ATR data ({e}): indices only."
    picked = frame[[opt_ha_alert.tradable(a, s, min_atr) for a, s in zip(frame["atr_14"], frame["step"])]].dropna(subset=["dhan_id"]).sort_values("atr_14", ascending=False)
    for row in picked.itertuples():
        out[row.symbol] = {**dd.stock(row.symbol, row.dhan_id, row.step),
                           "label": f"{row.symbol} · ATR ₹{row.atr_14:,.0f}",
                           "lot": int(row.lot_size) if pd.notna(row.lot_size) and row.lot_size else None}
    return out, None


@st.cache_data(ttl=600, show_spinner=False)
def load_expiries(name: str) -> list[str]:
    return dd.expiries(UNDERLYINGS[name])


@st.cache_data(ttl=5, show_spinner=False)  # Dhan allows one chain request every 3 seconds
def load_chain(name: str, expiry: str) -> tuple[float, list[dict], str]:
    price, rows = dd.option_chain(expiry, UNDERLYINGS[name])
    return price, rows, datetime.now(dd.IST).strftime("%H:%M:%S")


if not dd.secret("DHAN_CLIENT_ID") or not (dd.can_make_token() or dd.secret("DHAN_ACCESS_TOKEN")):
    st.info(SETUP)
    st.stop()

MIN_ATR = opt_ha_alert.MIN_ATR
UNDERLYINGS, missing = load_underlyings(MIN_ATR)
if missing:
    load_underlyings.clear()  # a failed read is not kept: the next rerun tries again
    st.warning(missing)
# A recent RSI 2H / 4H signal picked here switches the index / stock below to its stock.
signal = signal_options.picker(UNDERLYINGS, "oc-underlying")
index = st.selectbox("Index / stock", list(UNDERLYINGS), index=0, key="oc-underlying",
                     format_func=lambda n: UNDERLYINGS[n]["label"],
                     help=f"NIFTY, BANKNIFTY and the {len(UNDERLYINGS) - len(dd.INDICES)} F&O stocks whose "
                          f"{opt_ha_alert.ATR_RULE}, biggest ATR first (as the HA CE / PE alerts and OPT RSI).")
underlying = UNDERLYINGS[index]
if signal and signal["symbol"] == index:
    bullish = signal["bias"] == "Bullish"
    st.info(f"**{index}**: RSI {signal_options.SYSTEMS[signal['system']]} {signal['bias'].lower()} signal at "
            f"{datetime.fromtimestamp(signal['time'] / 1000, dd.IST):%d %b %H:%M} @ {signal['price']:g} "
            f"({signal.get('status') or 'seen'}): its side is the **{'CE' if bullish else 'PE'}**. Set the CE / PE "
            "charts below to 2 hour or 4 hour to see the signal's timeframe (4 hour is the longest).")
# The chosen index / stock's chart on Chartink, with the dashboard's indicator snapshot or plain.
_chartink = "https://chartink.com/stocks-new?symbol=" + quote(index, safe="")
# and this app's own chart (stock_chart_page.py: SMA, CPR, volume profile), in a new browser tab.
_app_chart = f"/chart?stock={quote(index, safe='')}" + ("&kind=index" if index in dd.INDICES else "") + "&tf=15m"
st.markdown(f"📈 **{index}** chart: [my indicators]({_chartink}&load-snapshot={CHARTINK_SNAPSHOT})"
            f" · [plain]({_chartink}) · <a href=\"{_app_chart}\" target=\"_blank\">with volume profile & CPR</a>",
            unsafe_allow_html=True)

# Outside market hours (before 9:15, after 15:30, weekends, holidays) Dhan isn't asked: the last chain saved in
# market hours is shown instead.
LIVE = snap.market_open()
saved = None if LIVE else snap.load(index)
if not LIVE:
    st.info("🌙 **Market closed** (opens 9:15 IST on trading days): Dhan isn't asked for data now. "
            + (f"Showing {index}'s last saved option chain, from "
               f"{datetime.fromisoformat(saved['at']).astimezone(dd.IST):%a %d %b %H:%M} IST."
               if saved else f"No saved option chain for {index} yet: it is kept as the page shows it in market "
                             "hours (every 15 min and near the close)."))
    if not saved:
        st.divider()
        op.positions_section(live=False)
        st.stop()
    expiries = saved["expiries"] or [saved["expiry"]]
else:
    try:
        expiries = oc.fetch(load_expiries, index)
    except dd.DhanError as e:
        if "813" in str(e) or "Invalid SecurityId" in str(e):  # a stock NSE dropped from F&O since strike_steps.json
            st.warning(f"No {index} options listed: NSE seems to have dropped it from F&O. It leaves this list "
                       "when strike_steps.json is rebuilt (monthly, or run the Strike steps workflow).")
        else:
            st.error(str(e))
        st.stop()
if not expiries:
    st.warning(f"No {index} expiries listed.")
    st.stop()

AROUND = 5  # strikes shown each side of the ATM one

top = st.columns([3, 1, 1])
expiry = top[0].selectbox("Expiry", expiries, index=expiries.index(saved["expiry"]) if saved and saved["expiry"] in expiries else 0,
                          key=f"oc-expiry-{index}", disabled=not LIVE,
                          help=None if LIVE else "The saved chain's expiry; the others once the market opens")
auto = LIVE and top[1].toggle("Auto refresh", value=True, key="oc-auto",
                              help="Every 15 seconds: the chain, the stock chart and the CE / PE charts")
if top[2].button("↻ Refresh", width="stretch", disabled=not LIVE):
    wait = dd.renew_wait()
    if wait:  # Dhan is refusing tokens: asking again would only keep its lock on
        st.info(f"⏳ The data feed is busy right now: the page keeps showing the last data (see the \"Data as of\" "
                f"times). Please wait about {wait // 60 + 1} min for the data to refresh.")
    else:
        load_chain.clear()
        oc.load_candles.clear()


def fmt_lakh(v):
    return None if v is None or pd.isna(v) else round(v / 1e5, 2)


CANDLE_UP, CANDLE_DOWN = oc.CANDLE_UP, oc.CANDLE_DOWN


# The day chart's candles: minutes -> calendar days of bars; 2 and 4 hours are made from 15-minute ones and
# show several days (the shorter ones only the latest day). Enough days for the SMA 50 to cover the chart.
# 1440: daily candles (Dhan's historical data, with today's made from its 15-minute ones).
DAY_TIMEFRAMES = {1: 5, 5: 5, 15: 5, 120: 35, 240: 70, 1440: 200}


@st.cache_data(ttl=60, show_spinner=False)
def load_underlying_bars(name: str, minutes: int) -> list[tuple]:
    u = UNDERLYINGS[name]
    if minutes == 1440:
        bars = dd.daily_candles(u["id"], days=DAY_TIMEFRAMES[1440],
                                instrument="INDEX" if u["segment"] == "IDX_I" else "EQUITY", segment=u["segment"])
        today = datetime.now(dd.IST).date()
        if not bars or datetime.fromtimestamp(bars[-1][0], dd.IST).date() < today:
            intraday = [b for b in dd.underlying_candles(u, minutes=15, days=1)
                        if datetime.fromtimestamp(b[0], dd.IST).date() == today]
            if intraday:  # today's candle so far
                bars = bars + [(intraday[0][0], intraday[0][1], max(b[2] for b in intraday),
                                min(b[3] for b in intraday), intraday[-1][4], sum(b[5] or 0 for b in intraday))]
        return bars
    if minutes > 15:
        return oc.resample(dd.underlying_candles(UNDERLYINGS[name], minutes=15, days=DAY_TIMEFRAMES[minutes]), minutes)
    return dd.underlying_candles(UNDERLYINGS[name], minutes=minutes, days=5)


def day_chart(resistance: float | None, support: float | None) -> None:
    """The index or stock's latest trading day in normal or Heikin Ashi candles (Dhan), with the max call OI
    (resistance) and max put OI (support) strikes as lines, and the SMA 8, 14 and 50 of the close."""
    head = st.columns([3, 2.4, 1.6])
    minutes = head[1].segmented_control("Candles", list(DAY_TIMEFRAMES), default=5, format_func=oc.tf_label,
                                        key="oc-day-minutes") or 5
    style = head[2].segmented_control("Chart candles", oc.CANDLE_STYLES, default="Normal",
                                      key="oc-day-candles") or "Normal"
    try:
        bars = oc.fetch(load_underlying_bars, index, minutes)
    except dd.DhanError as e:
        st.caption(f"No {index} candles: {e}")
        return
    if not bars:
        st.caption(f"No {index} candles.")
        return
    day = datetime.fromtimestamp(bars[-1][0], dd.IST).date()
    many = minutes > 15  # 2 and 4 hours: the last 40 candles, over several days
    # The SMAs are worked out over all the bars loaded, so the lines start at the chart's left edge.
    smas = {length: oc.sma([b[4] for b in bars], length) for length in oc.SMAS}
    # Heikin Ashi: worked out over all the bars loaded too; the SMAs and the heading stay on the normal candles.
    drawn = ([(c["start"], c["open"], c["high"], c["low"], c["close"]) for c in dd.heikin_ashi(bars)]
             if style == "Heikin Ashi" else bars)
    keep = (list(range(len(bars)))[-40:] if many
            else [k for k, b in enumerate(bars) if datetime.fromtimestamp(b[0], dd.IST).date() == day])
    bars, drawn = [bars[k] for k in keep], [drawn[k] for k in keep]
    first = datetime.fromtimestamp(bars[0][0], dd.IST).date()
    span = f"{first:%d %b} to " if many else ""
    head[0].markdown(f"**{index} · {span}{day:%a %d %b}** · open {bars[0][1]:,.2f}"
                     f" · high {max(b[2] for b in bars):,.2f} · low {min(b[3] for b in bars):,.2f}")
    times = [datetime.fromtimestamp(b[0], dd.IST).strftime("%d %b" if minutes == 1440 else "%d %b %H:%M") if many
             else datetime.fromtimestamp(b[0], dd.IST).replace(tzinfo=None) for b in bars]
    figure = go.Figure(go.Candlestick(
        x=times, open=[b[1] for b in drawn], high=[b[2] for b in drawn], low=[b[3] for b in drawn],
        close=[b[4] for b in drawn], name=f"{index} HA" if style == "Heikin Ashi" else index,
        increasing=dict(line=dict(color=CANDLE_UP, width=1), fillcolor=CANDLE_UP),
        decreasing=dict(line=dict(color=CANDLE_DOWN, width=1), fillcolor=CANDLE_DOWN)))
    for length, color in oc.SMAS.items():
        figure.add_trace(go.Scatter(
            x=times, y=[smas[length][k] for k in keep], mode="lines", name=f"SMA {length}",
            line=dict(color=color, width=1.3), hovertemplate=f"SMA {length} %{{y:,.2f}}<extra></extra>"))
    low, high = min(b[3] for b in drawn), max(b[2] for b in drawn)
    for level, label, color in ((resistance, "Max call OI", CANDLE_DOWN), (support, "Max put OI", CANDLE_UP)):
        # Only a level near the day's range: a far one would squash the candles.
        if level and low - (high - low) <= level <= high + (high - low):
            figure.add_hline(y=level, line=dict(color=color, width=1, dash="dash"),
                             annotation_text=f"{label} {level:,.0f}", annotation_position="top left")
    figure.update_layout(height=380, margin=dict(l=4, r=4, t=4, b=4), showlegend=False, hovermode="x", dragmode="pan",
                         xaxis=dict(rangeslider_visible=False, gridcolor="rgba(128,128,128,0.10)",
                                    **({"type": "category", "nticks": 8} if many else {"tickformat": "%H:%M"})),
                         yaxis=dict(tickformat=",.0f", gridcolor="rgba(128,128,128,0.15)", side="right", fixedrange=True))
    st.plotly_chart(figure, width="stretch", key=f"oc-day-{index}-{minutes}-{style}",
                    config={"displayModeBar": False, "scrollZoom": True})
    st.caption("Lines: SMA 8 (blue), SMA 14 (pink) and SMA 50 (brown) of the normal candles' close."
               + (" The open, high and low above are the normal candles'." if style == "Heikin Ashi" else ""))


OI_PERIODS = ("Daily", "Weekly", "Monthly", "3M", "6M", "1Y")
OI_LEVELS = ("POC", "VAH", "VAL")


@st.cache_data(ttl=3600, show_spinner=False)
def vp_levels(name: str, sid: int, live: bool) -> dict[str, float]:
    """The stock's volume profile levels ("Weekly POC" ... "1Y VAL"; the stored daily file) and, in market hours,
    the last session's ("Daily POC" ...; Dhan's 15-minute bars). {} for an index (no stored profile)."""
    import pre_open_page as pop

    try:
        row = pop.profile_rows().get(name) or {}
    except Exception:  # no profile file: no levels
        row = {}
    out = {f"{p} {lv}": row[f"{p} {lv}"] for p in OI_PERIODS for lv in OI_LEVELS if row.get(f"{p} {lv}")}
    if live and row:
        days = pop.daily_profiles(sid, datetime.now(dd.IST).date().isoformat())
        if days:
            last = days[max(days)]
            out |= {f"Daily {lv}": last[lv] for lv in OI_LEVELS if last.get(lv)}
    return out


def oi_vs_levels(df: pd.DataFrame, atm: float, price: float) -> None:
    """The highest call OI strike above the ATM and the highest put OI strike below it, each against the stock's
    POC / VAH / VAL of every period: the ones within one strike interval of it."""
    step = underlying["step"]
    levels = vp_levels(index, int(underlying["id"]), LIVE)
    rows, sides = [], {}
    for side, part, col in (("CE above ATM", df[df["strike"] > atm], "ce_oi"),
                            ("PE below ATM", df[df["strike"] < atm], "pe_oi")):
        part = part[part[col].fillna(0) > 0]
        if part.empty:
            continue
        top = part.loc[part[col].idxmax()]
        k = float(top["strike"])
        near = sorted(((abs(v - k), name, v) for name, v in levels.items()), key=lambda x: x[0])
        at = [f"{name} {v:,.2f}" for d, name, v in near if d <= step]
        sides[col[:2].upper()] = {"strike": k, "oi": float(top[col]), "at": [name for d, name, v in near if d <= step],
                                  "nearest": near[0][1] if near else None,
                                  "nearest_pts": round(near[0][2] - k, 2) if near else None}
        rows.append({"Highest OI": side, "Strike": k, "OI (L)": fmt_lakh(top[col]),
                     "From price %": round((k / price - 1) * 100, 2),
                     f"At a level (within 1 strike, ₹{step:g})": ", ".join(at) or "none",
                     "Nearest level": (f"{near[0][1]} {near[0][2]:,.2f} ({near[0][2] - k:+,.0f} pts, "
                                       f"{abs(near[0][2] - k) / step:.1f} strikes)" if near else "–")})
    st.markdown("**Highest OI vs volume profile levels**")
    if LIVE and levels and sides:  # the study log (oi_study.py): market hours, stocks with levels
        ce_all, pe_all = df["ce_oi"].fillna(0).sum(), df["pe_oi"].fillna(0).sum()
        error = oi_study.log({"symbol": index, "price": round(float(price), 2), "atm": float(atm), "step": step,
                              "expiry": expiry, "pcr": round(float(pe_all / ce_all), 3) if ce_all else None, **sides, "levels": {k: round(v, 2) for k, v in levels.items()}},
                             datetime.now(dd.IST))
        if error:
            st.caption(f"⚠️ {error}")
    if not rows:
        st.caption("No open interest beyond the ATM.")
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={"Strike": st.column_config.NumberColumn(format="%.0f")})
    st.caption("The strike with the most call OI above the ATM (resistance) and put OI below it (support), and the "
               "POC / VAH / VAL of the Daily (last session" + ("" if LIVE else ", in market hours only") + "), "
               "Weekly, Monthly, 3M, 6M and 1Y profiles within one strike interval of it."
               + ("" if levels else f" No volume profile levels stored for {index}.")
               + (" Logged for the study once per 15-minute candle in market hours." if levels else ""))
    study_view()


def study_view() -> None:
    """The OI study log: this month's checks, and how often each side's highest-OI strike sat on a level."""
    month = datetime.now(dd.IST).strftime("%Y-%m")
    with st.expander("📊 OI study log (this month)"):
        logged = oi_study.load(month)
        if not logged:
            st.caption("Nothing logged yet: a stock's check is logged when its option chain is shown in market hours.")
            return
        rows = []
        for r in logged:
            for leg in ("CE", "PE"):
                side = r.get(leg)
                if side:
                    rows.append({"Time": r["time"][5:16].replace("T", " "), "Stock": r["symbol"], "Price": r["price"],
                                 "PCR": r.get("pcr"), "Side": leg, "Strike": side["strike"], "OI (L)": fmt_lakh(side["oi"]),
                                 "At a level": ", ".join(side["at"]) or "none",
                                 "Nearest": f"{side['nearest']} ({side['nearest_pts']:+,.0f} pts)"
                                 if side.get("nearest") else "–"})
        table = pd.DataFrame(rows)
        hit = table["At a level"] != "none"
        st.markdown(f"**{len(logged)} checks** of {table['Stock'].nunique()} stocks · highest-OI strike within 1 strike "
                    f"of a level: CE {hit[table['Side'] == 'CE'].mean():.0%}, PE {hit[table['Side'] == 'PE'].mean():.0%}")
        counts = pd.Series([n for r in logged for leg in ("CE", "PE") for n in (r.get(leg) or {}).get("at", [])])
        if not counts.empty:
            st.caption("Levels hit most: " + ", ".join(f"{k} {v}" for k, v in counts.value_counts().head(8).items()))
        st.dataframe(table.iloc[::-1], hide_index=True, width="stretch", height=300,
                     column_config={"Strike": st.column_config.NumberColumn(format="%.0f")})


@st.fragment(run_every=15 if auto else None)
def chain_view() -> None:
    if LIVE:
        try:
            price, rows, at = oc.fetch(load_chain, index, expiry)
        except dd.DhanError as e:
            st.error(str(e))
            return
        snap.save(index, expiry, expiries, price, rows)
    else:
        price, rows = saved["price"], saved["rows"]
        at = f"{datetime.fromisoformat(saved['at']).astimezone(dd.IST):%a %d %b %H:%M:%S} (saved)"
    if not rows:
        st.warning("Empty option chain.")
        return
    df = pd.DataFrame(rows)
    # Regular strikes only: after a dividend NSE also lists adjusted ones (e.g. 364.75 by 365).
    step = underlying["step"]
    df = df[((df["strike"] / step) - (df["strike"] / step).round()).abs() < 1e-6].reset_index(drop=True)
    if df.empty:
        st.warning("No regular strikes in the option chain.")
        return
    atm = dd.atm_strike(price, underlying)
    i = (df["strike"] - atm).abs().idxmin()
    view = df.iloc[max(0, i - AROUND): i + AROUND + 1].reset_index(drop=True)

    ce_oi, pe_oi = df["ce_oi"].fillna(0).sum(), df["pe_oi"].fillna(0).sum()
    m = st.columns(5)
    m[0].metric(index, f"{price:,.2f}")
    m[1].metric("ATM strike", f"{atm:,.0f}")
    m[2].metric("PCR (OI)", f"{pe_oi / ce_oi:.2f}" if ce_oi else "–")
    m[3].metric("Max call OI (resistance)", f"{df.loc[df['ce_oi'].idxmax(), 'strike']:,.0f}" if ce_oi else "–")
    m[4].metric("Max put OI (support)", f"{df.loc[df['pe_oi'].idxmax(), 'strike']:,.0f}" if pe_oi else "–")
    if LIVE:
        day_chart(df.loc[df["ce_oi"].idxmax(), "strike"] if ce_oi else None,
                  df.loc[df["pe_oi"].idxmax(), "strike"] if pe_oi else None)

    table = pd.DataFrame({
        "CE OI chg (L)": view["ce_oi_chg"].map(fmt_lakh),
        "CE OI (L)": view["ce_oi"].map(fmt_lakh),
        "CE Vol (L)": view["ce_volume"].map(fmt_lakh),
        "CE IV": pd.to_numeric(view["ce_iv"], errors="coerce").round(1),
        "CE Chg": view["ce_chg"],
        "CE LTP": view["ce_ltp"],
        "Strike": view["strike"].astype(int),
        "PE LTP": view["pe_ltp"],
        "PE Chg": view["pe_chg"],
        "PE IV": pd.to_numeric(view["pe_iv"], errors="coerce").round(1),
        "PE Vol (L)": view["pe_volume"].map(fmt_lakh),
        "PE OI (L)": view["pe_oi"].map(fmt_lakh),
        "PE OI chg (L)": view["pe_oi_chg"].map(fmt_lakh),
    })

    def shade(row):
        strike = row["Strike"]
        styles = []
        for col in row.index:
            if strike == atm:
                styles.append("background-color: #fff3c4; font-weight: 700")
            elif (col.startswith("CE") and strike < price) or (col.startswith("PE") and strike > price):
                styles.append("background-color: #f3f6fb")  # in the money
            elif col == "Strike":
                styles.append("font-weight: 600")
            else:
                styles.append("")
        return styles

    def updown(v):
        if v is None or pd.isna(v) or v == 0:
            return ""
        return "color: #0a7d3b" if v > 0 else "color: #c0392b"

    styled = (table.style.apply(shade, axis=1)
              .map(updown, subset=["CE OI chg (L)", "CE Chg", "PE Chg", "PE OI chg (L)"])
              .format(precision=2, na_rep="–"))
    st.dataframe(styled, hide_index=True, width="stretch", height=min(35 * (len(table) + 1) + 3, 900))
    st.caption(f"{at} IST · expiry {expiry} · shaded: in the money · highlighted: ATM · OI and volume in lakh.")
    oi_vs_levels(df, atm, price)

    if LIVE:
        oc.atm_section(index, underlying, df, price, prefix="oc", paper=True)
    else:
        st.caption("The index / stock chart and the ATM CE / PE charts come back when the market opens.")
    st.divider()
    op.positions_section(live=LIVE)


chain_view()
