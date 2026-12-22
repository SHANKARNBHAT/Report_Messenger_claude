"""
Quick trade (OPTIONS): paper trades of the NIFTY / BANKNIFTY ATM CE and PE from the keyboard. The two premium
charts side by side; a click on a chart picks a price (for a limit buy, an SL or a target); the keys below act
while "Hotkeys armed" is on. Paper only, nothing is sent to Dhan: the trades are option_paper.py's (the Option
chain page's, marked "quick"), so they show and are checked there too. A new trade gets the paper form's
default SL (the previous HA candle's low) and target (2R); S / T move them.
"""

from __future__ import annotations

import time
import uuid

import streamlit as st

import dhan_data as dd
import option_charts as oc
import option_paper as op
import option_vp as ovp

SIDES = ("ce", "pe")
TIMEFRAMES = (15, 30, 60)  # minutes of the premium charts
REFRESH = 10  # seconds between updates of the chain, charts and trades
# Streamlit keeps C and R for itself (clear cache, rerun): E is the CE's key.
KEYS = {"ce": "E", "pe": "P", "limit": "Shift+{}", "exit": "X", "exit_all": "Shift+X", "sl": "S", "target": "T",
        "cancel": "Escape"}
SOURCE = "quick"

if not oc.connected():
    st.info("Dhan is not set up: see the Option chain page.")
    st.stop()

st.subheader("⚡ Quick trade · ATM CE / PE (paper)")
top = st.columns([1.5, 2, 1, 1.6, 1.4], vertical_alignment="bottom")
index = top[0].segmented_control("Index", list(dd.INDICES), default="NIFTY", key="qt-index") or "NIFTY"
underlying = dd.INDICES[index]
try:
    expiries = oc.fetch(oc.load_expiries, underlying)
except dd.DhanError as e:
    st.error(str(e))
    st.stop()
if not expiries:
    st.warning(f"No {index} expiries listed.")
    st.stop()
expiry = top[1].selectbox("Expiry", expiries, index=0, key=f"qt-expiry-{index}")
lots = int(top[2].number_input("Lots", min_value=1, max_value=50, value=1, step=1, key="qt-lots"))
minutes = top[3].segmented_control("Timeframe", TIMEFRAMES, default=15, format_func=oc.tf_label, key="qt-tf") or 15
armed = top[4].toggle("⌨️ Hotkeys armed", key="qt-armed",
                      help="Off: the keys do nothing, so a stray key press can't trade")
vp_periods = ovp.picker("qt")
st.caption(
    f"Keys (while armed): **{KEYS['ce']}** buy CE / **{KEYS['pe']}** buy PE at market · **Shift+{KEYS['ce']}** / "
    f"**Shift+{KEYS['pe']}** limit buy at the price clicked on that chart · **{KEYS['sl']}** / **{KEYS['target']}** "
    f"move the last trade's SL / target to the price clicked on its chart · **{KEYS['exit']}** exit the last "
    f"trade at market · **Shift+{KEYS['exit']}** exit all and cancel pending · **Esc** cancel pending limits. "
    "Click a candle to pick a price (its high, low or close). New trades: SL at the previous HA candle's low, "
    "target 2R. Paper only; updates every 10 seconds.")


def pick(side: str, chart_key: str) -> None:
    """A click on a chart: the price clicked becomes that side's picked price."""
    try:
        points = st.session_state[chart_key]["selection"]["points"] or []
    except (KeyError, TypeError):
        points = []
    prices = [p.get("y") for p in points if isinstance(p.get("y"), (int, float))]
    if prices:
        st.session_state[f"qt-px-{side}"] = round(float(prices[0]), 2)


def flash(text: str, error: bool = False) -> None:
    st.session_state["qt-flash"] = (text, error)


@st.fragment(run_every=REFRESH)
def board() -> None:
    try:
        price, rows, at = oc.fetch(oc.load_chain, underlying, expiry)
    except dd.DhanError as e:
        st.error(str(e))
        return
    df = oc.regular_strikes(rows, underlying)
    if df.empty:
        st.warning("Empty option chain.")
        return
    atm = dd.atm_strike(price, underlying)
    row = df.loc[(df["strike"] - atm).abs().idxmin()]
    lot = oc.lot_size(index, underlying)
    if not lot:
        st.error(f"No lot size for {index}.")
        return
    qty = lots * lot
    ltp_by_id = {op.sid_text(r[f"{s}_id"]): r[f"{s}_ltp"] for _, r in df.iterrows() for s in SIDES
                 if r.get(f"{s}_id") and r.get(f"{s}_ltp") is not None}

    def ltp_of(trade: dict) -> float | None:
        got = ltp_by_id.get(trade["security_id"])
        if got is None:
            try:
                bars = op.bars_for(trade)
                got = bars[-1][4] if bars else None
            except dd.DhanError:
                got = None
        return None if got is None else float(got)

    if st.session_state.get("qt-flash"):
        text, error = st.session_state.pop("qt-flash")
        (st.error if error else st.success)(text)
    m = st.columns(4)
    m[0].metric(index, f"{price:,.2f}")
    m[1].metric("ATM strike", f"{atm:,.0f}")
    m[2].metric("Quantity", f"{qty} ({lots} × {lot})")
    m[3].metric("Chain at", at)

    trades = op.trades()
    live = [t for t in trades if t.get("source") == SOURCE and t["status"] in ("pending", "open")]
    opened = sorted((t for t in live if t["status"] == "open"), key=lambda t: t["entry_time"])
    last = opened[-1] if opened else None

    def save(note: str, done: str) -> None:
        error = op.save(trades, note)
        flash(error or done, bool(error))
        op._rerun()

    has = {}

    def buy(side: str, limit: float | None) -> None:
        if side not in has:
            flash(f"No {side.upper()} price to trade at.", True)
            return op._rerun()
        sid, ltp, ha, contract = has[side]
        price = ltp if limit is None else limit
        levels = op.default_levels(ha, price)
        now = int(time.time() * 1000)
        trade = {"id": uuid.uuid4().hex[:10], "created": now, "index": index, "contract": contract,
                 "strike": float(row["strike"]), "side": side.upper(), "security_id": op.sid_text(sid),
                 "instrument": underlying["instrument"], "lots": lots, "lot": lot, "qty": qty,
                 "order": "MARKET" if limit is None else "LIMIT", "limit": round(price, 2),
                 "sl": levels[op.SL], "target": levels[op.TARGET], "status": "pending", "source": SOURCE}
        if limit is None:
            trade.update(status="open", entry=round(price, 2), entry_time=now)
        trades.insert(0, trade)
        save(f"quick buy {contract} @ {price:.2f}",
             f"{'Bought' if limit is None else 'Limit order placed:'} {contract} {qty} qty @ {price:,.2f} · "
             f"SL {levels[op.SL]:,.2f} · target {levels[op.TARGET]:,.2f}")

    def exit_trades(chosen: list[dict], word: str) -> None:
        done = []
        for t in chosen:
            if t["status"] == "pending":
                t.update(status="cancelled", exit_time=int(time.time() * 1000))
                done.append(f"cancelled {t['contract']}")
                continue
            ltp = ltp_of(t)
            if ltp is None:
                flash(f"No LTP for {t['contract']}: not exited.", True)
                continue
            op.close_trade(t, ltp, "Manual")
            done.append(f"exited {t['contract']} @ {ltp:,.2f} (₹{t['pnl']:,.0f})")
        if done:
            text = "; ".join(done)
            save(f"quick {word}", text[:1].upper() + text[1:])

    def move(level: str) -> None:
        if not last:
            flash("No open quick trade.", True)
            return op._rerun()
        side = last["side"].lower()
        picked = st.session_state.get(f"qt-px-{side}")
        if not picked:
            flash(f"Click the {last['side']} chart first to pick the {level}.", True)
            return op._rerun()
        now = ltp_of(last)
        if now is not None and (picked >= now if level == "sl" else picked <= now):
            flash(f"The {level.upper() if level == 'sl' else level} must be "
                  f"{'below' if level == 'sl' else 'above'} the LTP {now:,.2f}.", True)
            return op._rerun()
        last[level] = picked
        save(f"quick {level} {last['contract']} {picked:.2f}",
             f"{last['contract']}: {'SL' if level == 'sl' else 'target'} moved to {picked:,.2f}")

    cols = st.columns(2)
    for col, side in zip(cols, SIDES):
        sid, ltp = row.get(f"{side}_id"), row.get(f"{side}_ltp")
        contract = f"{index} {int(row['strike'])} {side.upper()}"
        picked = st.session_state.get(f"qt-px-{side}")
        with col:
            st.markdown(f"**{contract}** · LTP **{ltp if ltp is not None else '–'}**"
                        + (f" · picked {picked:,.2f}" if picked else ""))
            if not sid or ltp is None:
                st.caption("No security id or LTP for this option.")
                continue
            try:
                ask, days_shown = oc.LEG_TIMEFRAMES[minutes]
                raw = oc.resample(oc.fetch(oc.load_candles, int(sid), underlying["instrument"], ask), minutes)
                ha = dd.heikin_ashi(raw)
            except dd.DhanError as e:
                st.error(str(e))
                continue
            if not ha:
                st.caption("No candles yet.")
                continue
            has[side] = (sid, float(ltp), ha, contract)
            chart_key = f"qt-chart-{index}-{side}-{minutes}"
            levels = op.levels_on_chart(f"qt-none-{side}", sid)
            if picked:
                levels.append((picked, f"Picked {picked:,.2f}", "#6b7280", "dot"))
            volume = ovp.for_contract(sid, underlying["instrument"], vp_periods)
            oc.ha_chart(ha, key=chart_key, volume=volume, days_shown=days_shown, closes=[b[4] for b in raw], levels=levels,
                        normal=[{"start": b[0], "open": b[1], "high": b[2], "low": b[3], "close": b[4]} for b in raw],
                        on_pick=lambda s=side, k=chart_key: pick(s, k))
            ovp.caption(volume, vp_periods)
            b = st.columns(2)
            key = KEYS[side]
            if b[0].button(f"Buy {side.upper()} at market ({key})", key=f"qt-buy-{side}", type="primary",
                           width="stretch", shortcut=key if armed else None):
                buy(side, None)
            if b[1].button(f"Limit at picked (Shift+{key})", key=f"qt-limit-{side}", width="stretch",
                           disabled=not picked, shortcut=KEYS["limit"].format(key) if armed else None):
                buy(side, picked)

    c = st.columns(5)
    if c[0].button(f"Exit last ({KEYS['exit']})", key="qt-exit", width="stretch", disabled=not last,
                   shortcut=KEYS["exit"] if armed else None):
        exit_trades([last], "exit last")
    if c[1].button(f"Exit all ({KEYS['exit_all']})", key="qt-exit-all", width="stretch", disabled=not live,
                   shortcut=KEYS["exit_all"] if armed else None):
        exit_trades(list(live), "exit all")
    if c[2].button(f"SL to picked ({KEYS['sl']})", key="qt-sl", width="stretch", disabled=not last,
                   shortcut=KEYS["sl"] if armed else None):
        move("sl")
    if c[3].button(f"Target to picked ({KEYS['target']})", key="qt-target", width="stretch", disabled=not last,
                   shortcut=KEYS["target"] if armed else None):
        move("target")
    pending = [t for t in live if t["status"] == "pending"]
    if c[4].button("Cancel pending (Esc)", key="qt-cancel", width="stretch", disabled=not pending,
                   shortcut=KEYS["cancel"] if armed else None):
        exit_trades(pending, "cancel pending")

    st.divider()
    op.positions_section()


board()
