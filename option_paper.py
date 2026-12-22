"""
Paper trades of options from the Option chain page (option_chain_page.py): buying a CE or PE of the
chain at market (NIFTY and BANKNIFTY only) or with a limit order, with an SL and a target set in a form
under its chart or by tapping the chart (option_charts.leg_charts). Nothing is sent to Dhan.

The trades are kept on the auto-trader-data branch (option-paper/trades.json), so the phone and the PC
see the same ones; this needs the GITHUB_TOKEN secret with Contents: write. They are checked whenever the
page shows (or refreshes): a limit order fills when the premium trades at or below its price, and an open
trade closes at its SL or target when a 1-minute candle (or the latest price) reaches it (the SL first if one candle reaches
both). Nothing is checked while the page is closed: a trade then closes at the next check, at its level.
P&L is before charges.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from datetime import datetime

import pandas as pd
import requests
import streamlit as st

import dhan_data as dd

STORE = "option-paper/trades.json"
MARKET_ALLOWED = set(dd.INDICES)  # market orders: NIFTY and BANKNIFTY only; stocks take limit orders
RELOAD_EVERY = 60  # seconds between re-reading the trades from GitHub (sooner after a change here)
CHECK_MINUTES = 1  # candles used to check fills, SL and target
ENTRY, SL, TARGET = "Entry", "SL", "Target"
LEVEL_COLORS = {ENTRY: "#2f6fde", SL: "#d64545", TARGET: "#1a9e6f"}


# --- Storage (GitHub) ----------------------------------------------------------------------------
def _url() -> str:
    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{STORE}"


def _read() -> tuple[list[dict], str | None]:
    reply = requests.get(_url(), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=15)
    if reply.status_code == 404:
        return [], None
    reply.raise_for_status()
    meta = reply.json()
    return json.loads(base64.b64decode(meta.get("content") or "") or b"[]"), meta.get("sha")


def trades(force: bool = False) -> list[dict]:
    """All the paper trades, newest first (kept in the session, re-read every RELOAD_EVERY seconds)."""
    held = st.session_state.get("paper-trades")
    if force or not held or time.time() - held["at"] > RELOAD_EVERY:
        try:
            rows, sha = _read()
            held = {"rows": rows, "sha": sha, "at": time.time()}
            st.session_state["paper-trades"] = held
        except (requests.RequestException, ValueError) as e:
            if not held:
                st.caption(f"Paper trades could not be read from GitHub: {e}")
                return []
    return held["rows"]


def save(rows: list[dict], note: str) -> str | None:
    """Write the trades back; an error message, or None. Retries once if they changed elsewhere."""
    if not dd.secret("GITHUB_TOKEN"):
        return "The GITHUB_TOKEN secret is needed to keep paper trades."
    held = st.session_state.get("paper-trades") or {}
    sha = held.get("sha")
    for _ in range(2):
        body = {"message": f"Option paper trade: {note}", "branch": dd.SHARED_BRANCH,
                "content": base64.b64encode(json.dumps(rows, indent=1).encode()).decode()}
        if sha:
            body["sha"] = sha
        try:
            reply = requests.put(_url(), json=body, headers=dd._github_headers(), timeout=15)
        except requests.RequestException as e:
            return f"Could not save the paper trade: {e}"
        if reply.status_code in (200, 201):
            st.session_state["paper-trades"] = {"rows": rows, "sha": reply.json()["content"]["sha"],
                                                "at": time.time()}
            return None
        if reply.status_code not in (409, 422):
            return f"Could not save the paper trade: HTTP {reply.status_code} {reply.text[:150]}"
        # Changed on another device meanwhile: merge ours into theirs by id and try again.
        theirs, sha = _read()
        ours = {r["id"]: r for r in rows}
        rows = [ours.pop(r["id"], r) for r in theirs] + list(ours.values())
    return "Could not save the paper trade (it kept changing elsewhere); try again."


def sid_text(security_id) -> str:
    """A Dhan security id as text ("51234", also from a float 51234.0)."""
    return str(int(float(security_id)))


# --- Checks --------------------------------------------------------------------------------------
@st.cache_data(ttl=60, show_spinner=False)
def _bars(security_id: int, instrument: str, days: int) -> list[tuple]:
    return dd.candles(security_id, minutes=CHECK_MINUTES, days=days, instrument=instrument)


def bars_for(trade: dict) -> list[tuple]:
    since = datetime.fromtimestamp(trade["created"] / 1000, dd.IST).date()
    days = min(30, (datetime.now(dd.IST).date() - since).days + 2)
    import option_charts as oc  # the last data when Dhan does not answer
    return oc.fetch(_bars, int(trade["security_id"]), trade["instrument"], days)


def advance(trade: dict, bars: list[tuple]) -> bool:
    """Fill a pending limit order, close an open trade at its SL or target; True if it changed."""
    changed = False
    if trade["status"] == "pending":
        for start, open_, high, low, close, *_ in bars:
            if start + CHECK_MINUTES * 60 <= trade["created"] / 1000:
                continue  # over before the order was placed
            if low <= trade["limit"]:
                # A candle that opened below the limit, after the order, fills at its open.
                after = start >= trade["created"] / 1000
                price = open_ if after and open_ < trade["limit"] else trade["limit"]
                trade.update(status="open", entry=round(price, 2), entry_time=max(start * 1000, trade["created"]))
                changed = True
                break
        if trade["status"] == "pending" and bars and bars[-1][4] <= trade["limit"]:  # the latest price
            trade.update(status="open", entry=round(bars[-1][4], 2), entry_time=int(time.time() * 1000))
            changed = True
    if trade["status"] == "open":
        for start, open_, high, low, close, *_ in bars:
            if start * 1000 <= trade["entry_time"]:
                continue  # the entry candle: what came before the fill is not known
            hit = None
            if trade.get("sl") and low <= trade["sl"]:
                hit = ("SL", min(trade["sl"], open_))
            elif trade.get("target") and high >= trade["target"]:
                hit = ("Target", max(trade["target"], open_))
            if hit:
                close_trade(trade, hit[1], hit[0], start * 1000)
                return True
        # The latest price too (the candle the trade was entered on is not checked above).
        ltp = bars[-1][4] if bars else None
        if ltp is not None and trade.get("sl") and ltp <= trade["sl"]:
            close_trade(trade, ltp, "SL")
            return True
        if ltp is not None and trade.get("target") and ltp >= trade["target"]:
            close_trade(trade, ltp, "Target")
            return True
    return changed


def close_trade(trade: dict, price: float, reason: str, at_ms: int | None = None) -> None:
    trade.update(status="closed", exit=round(price, 2), exit_time=at_ms or int(time.time() * 1000), reason=reason,
                 pnl=round((price - trade["entry"]) * trade["qty"], 2))


def check_all(rows: list[dict]) -> tuple[dict[str, float], list[str]]:
    """Advance every pending / open trade; the latest premium per security id, and Dhan problems."""
    ltps, problems, changed = {}, [], []
    for trade in rows:
        if trade["status"] not in ("pending", "open"):
            continue
        try:
            bars = bars_for(trade)
        except dd.DhanError as e:
            problems.append(f"{trade['contract']}: {e}")
            continue
        if bars:
            ltps[trade["security_id"]] = bars[-1][4]
        if advance(trade, bars):
            changed.append(f"{trade['contract']} {trade['status']}")
    if changed:
        error = save(rows, ", ".join(changed))
        if error:
            problems.append(error)
    return ltps, problems


# --- Form under a CE / PE chart ------------------------------------------------------------------
def default_levels(ha: list[dict], ltp: float) -> dict:
    """Entry at the LTP, SL at the previous HA candle's low (the strategy's), target 2R."""
    sl = ha[-2]["low"] if len(ha) > 1 and ha[-2]["low"] < ltp else ltp * 0.8
    sl = float(sl)
    return {ENTRY: round(ltp, 2), SL: round(sl, 2), TARGET: round(ltp + 2 * (ltp - sl), 2)}


def pick_into(chart_key: str, form_key: str) -> None:
    """The chart's tap callback: the tapped price goes to the field chosen in the form."""
    state = st.session_state.get(chart_key)
    try:
        points = state["selection"]["points"] or []
    except (KeyError, TypeError):
        points = []
    prices = [pt.get("y") for pt in points if isinstance(pt.get("y"), (int, float))]
    if not prices:
        return
    field = st.session_state.get(f"{form_key}-tap") or ENTRY
    st.session_state[f"{form_key}-{field}"] = round(float(prices[0]), 2)


def levels_on_chart(form_key: str, security_id) -> list[tuple[float, str, str, str]]:
    """Lines for the chart: the form's levels (dotted) and this contract's pending / open trades'."""
    out = []
    for field in (ENTRY, SL, TARGET):
        value = st.session_state.get(f"{form_key}-{field}")
        if value:
            out.append((value, f"New {field.lower()} {value:,.2f}", LEVEL_COLORS[field], "dot"))
    for t in trades():
        if t.get("security_id") == sid_text(security_id) and t["status"] in ("pending", "open"):
            entry = t["entry"] if t["status"] == "open" else t["limit"]
            word = "Bought" if t["status"] == "open" else "Limit"
            out.append((entry, f"{word} {entry:,.2f}", LEVEL_COLORS[ENTRY], "solid"))
            for field, name in ((SL, "sl"), (TARGET, "target")):
                if t.get(name):
                    out.append((t[name], f"{field} {t[name]:,.2f}", LEVEL_COLORS[field], "solid"))
    return out


def order_form(index: str, underlying: dict, strike: float, side: str, security_id, ltp, ha: list[dict],
               lot: int | None, form_key: str, targets: dict[str, float] | None = None) -> None:
    """Buy this CE / PE on paper: lots, market (indices only) or limit at Entry, SL and target. The
    fields start at the LTP, the previous HA low and 2R, and a tap on the chart fills the one chosen;
    `targets` (option_vp.targets: the volume profile's VAH and High above the LTP) fill the target with one tap."""
    if ltp is None or pd.isna(ltp) or not lot:
        st.caption("Paper trade: no LTP or lot size for this option.")
        return
    for field, value in default_levels(ha, float(ltp)).items():
        st.session_state.setdefault(f"{form_key}-{field}", value)
    contract = f"{index} {int(strike)} {side.upper()}"
    with st.expander(f"📝 Paper trade: buy {contract}"):
        st.segmented_control("Tap the chart to set", [ENTRY, SL, TARGET], default=ENTRY, key=f"{form_key}-tap",
                             help="Tap a candle on the chart above: its price at that point goes into this field.")
        market_ok = index in MARKET_ALLOWED
        kinds = ["Market", "Limit"] if market_ok else ["Limit"]
        c = st.columns([1, 1])
        kind = c[0].segmented_control("Order", kinds, default=kinds[0], key=f"{form_key}-kind") or kinds[0]
        lots = c[1].number_input("Lots", min_value=1, max_value=50, value=1, step=1, key=f"{form_key}-lots")
        c = st.columns(3)
        entry = c[0].number_input("Entry (limit)" if kind == "Limit" else "Entry (at LTP)", min_value=0.05,
                                  step=0.05, format="%.2f", key=f"{form_key}-{ENTRY}", disabled=kind == "Market")
        sl = c[1].number_input("SL", min_value=0.0, step=0.05, format="%.2f", key=f"{form_key}-{SL}")
        target = c[2].number_input("Target", min_value=0.0, step=0.05, format="%.2f", key=f"{form_key}-{TARGET}")
        if targets:
            chosen = f"{form_key}-vp-target"

            def use():
                if st.session_state[chosen] in targets:
                    st.session_state[f"{form_key}-{TARGET}"] = targets[st.session_state[chosen]]
                st.session_state[chosen] = None  # a button, not a setting: the Target field shows what is set
            st.pills("Target at", list(targets), key=chosen, on_change=use,
                     format_func=lambda n: f"{n} {targets[n]:,.2f} ({(targets[n] / float(ltp) - 1) * 100:+.0f}%)",
                     help="The volume profile's VAH and High above the LTP (W: this week, M: this month, LW / LM: "
                          "last). The target stays at the price picked, also when the level moves later.")
        price = float(ltp) if kind == "Market" else float(entry)
        qty = int(lots) * lot
        risk = (price - sl) * qty if sl else None
        reward = (target - price) * qty if target else None
        st.caption(f"{lots} lot × {lot} = {qty} qty · premium ₹{price * qty:,.0f}"
                   + (f" · risk ₹{risk:,.0f}" if risk is not None else "")
                   + (f" · reward ₹{reward:,.0f}" if reward is not None else "")
                   + ("" if market_ok else " · stock options: limit orders only"))
        problem = ("SL must be below the entry." if sl and sl >= price else
                   "Target must be above the entry." if target and target <= price else None)
        if problem:
            st.caption(f"⚠️ {problem}")
        b = st.columns(2)
        if b[0].button("Buy (paper)", key=f"{form_key}-buy", type="primary", disabled=bool(problem),
                       width="stretch"):
            now = int(time.time() * 1000)
            trade = {"id": uuid.uuid4().hex[:10], "created": now, "index": index, "contract": contract,
                     "strike": strike, "side": side.upper(), "security_id": sid_text(security_id),
                     "instrument": underlying["instrument"], "lots": int(lots), "lot": lot, "qty": qty,
                     "order": kind.upper(), "limit": round(price, 2), "sl": round(sl, 2) or None,
                     "target": round(target, 2) or None, "status": "pending"}
            if kind == "Market":
                trade.update(status="open", entry=round(price, 2), entry_time=now)
            rows = [trade] + trades(force=True)
            error = save(rows, f"buy {contract} {kind.lower()} @ {price:.2f}")
            if error:
                st.error(error)
            else:  # draw again so the chart shows the trade's lines; the note shows above the trades
                st.session_state["paper-flash"] = (f"Paper {'bought' if kind == 'Market' else 'limit order placed:'} "
                                                   f"{contract} {qty} qty @ {price:,.2f}.")
                _rerun()
        def reset():
            for field, value in default_levels(ha, float(ltp)).items():
                st.session_state[f"{form_key}-{field}"] = value

        b[1].button("Reset levels", key=f"{form_key}-reset", width="stretch", on_click=reset)


def _rerun() -> None:
    """Draw again: just the fragment the page draws this in, else the whole page."""
    try:
        st.rerun(scope="fragment")
    except st.errors.StreamlitAPIException:
        st.rerun()


# --- The trades table ----------------------------------------------------------------------------
def when(ms) -> str:
    return datetime.fromtimestamp(ms / 1000, dd.IST).strftime("%d %b %H:%M") if ms else "–"


def positions_section(live: bool = True) -> None:
    """Pending and open paper trades (checked now, with exit / cancel), then the closed ones and totals.
    `live` False (market closed): not checked against Dhan, no LTP."""
    st.subheader("📝 Option paper trades")
    if st.session_state.get("paper-flash"):
        st.success(st.session_state.pop("paper-flash"))
    rows = trades()
    if not rows:
        st.caption("No paper trades yet: open the 📝 Paper trade box under a CE / PE chart above.")
        return
    ltps, problems = check_all(rows) if live else ({}, [])
    for p in problems:
        st.caption(f"⚠️ {p}")
    live = [t for t in rows if t["status"] in ("pending", "open")]
    if live:
        st.markdown(f"**Open and pending ({len(live)})**")
    for t in live:
        ltp = ltps.get(t["security_id"])
        c = st.columns([4, 1])
        if t["status"] == "open":
            pnl = (ltp - t["entry"]) * t["qty"] if ltp is not None else None
            c[0].markdown(
                f"**{t['contract']}** · {t['qty']} qty · bought {t['entry']:,.2f} ({when(t['entry_time'])})"
                f" · LTP {ltp if ltp is not None else '–'} · SL {t.get('sl') or '–'} · target {t.get('target') or '–'}"
                + (f" · P&L :{'green' if pnl >= 0 else 'red'}[₹{pnl:,.0f}]" if pnl is not None else ""))
            if c[1].button("Exit at LTP", key=f"paper-exit-{t['id']}", disabled=ltp is None, width="stretch"):
                close_trade(t, ltp, "Manual")
                error = save(rows, f"exit {t['contract']} @ {ltp:.2f}")
                st.error(error) if error else _rerun()
        else:
            c[0].markdown(f"**{t['contract']}** · {t['qty']} qty · limit {t['limit']:,.2f} (placed {when(t['created'])})"
                          f" · LTP {ltp if ltp is not None else '–'} · SL {t.get('sl') or '–'} · target "
                          f"{t.get('target') or '–'} · waiting to fill")
            if c[1].button("Cancel", key=f"paper-cancel-{t['id']}", width="stretch"):
                t.update(status="cancelled", exit_time=int(time.time() * 1000))
                error = save(rows, f"cancel {t['contract']}")
                st.error(error) if error else _rerun()
    closed = [t for t in rows if t["status"] == "closed"]
    if closed:
        total = sum(t["pnl"] for t in closed)
        wins = sum(t["pnl"] > 0 for t in closed)
        st.markdown(f"**Closed ({len(closed)})** · net P&L :{'green' if total >= 0 else 'red'}[₹{total:,.0f}]"
                    f" · {wins} won, {len(closed) - wins} lost (before charges)")
        st.dataframe(pd.DataFrame({
            "Option": [t["contract"] for t in closed], "Qty": [t["qty"] for t in closed],
            "Entry": [t["entry"] for t in closed], "Entry time": [when(t["entry_time"]) for t in closed],
            "Exit": [t["exit"] for t in closed], "Exit time": [when(t["exit_time"]) for t in closed],
            "Exit by": [t["reason"] for t in closed], "P&L ₹": [round(t["pnl"]) for t in closed],
        }), hide_index=True, width="stretch")
    st.caption("Paper only, nothing is sent to the broker. Checked whenever this page shows or refreshes (1-minute "
               "candles): limit orders fill when the premium trades at or below the limit; SL / target close at "
               "their level (the SL if a candle reaches both). P&L before charges.")
