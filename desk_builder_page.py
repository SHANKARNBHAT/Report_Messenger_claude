"""Strategy builder: pick the legs (a ready-made strategy or your own), see the payoff, the real margin with the
hedge benefit, the chance of profit and the Greeks, and save it as a paper position."""

from __future__ import annotations

import time
from datetime import datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import dhan_data as dd
from desk import instruments
from desk import market
from desk import pricing
from desk import store
from desk.helpers import live_price, rs

# The ready-made strategies by the view they suit. Each leg: (side, type, "away" steps, "hedge" steps[, lots ratio]),
# counted in listed strikes from the ATM ("away": Sold strikes from ATM, "hedge": Hedge strikes further).
VIEWS = {
    "Bullish": {
        "Buy call": ([("BUY", "CE", 0, 0)], "Buy the at-the-money call. Earns as the price rises; the most you lose is the premium."),
        "Sell put": ([("SELL", "PE", -1, 0)], "Sell a put below the price. Earns the premium if the price stays above it. Big risk on a fall."),
        "Bull call spread": ([("BUY", "CE", 0, 0), ("SELL", "CE", 1, 0)],
                             "Buy the ATM call, sell one higher up to pay for part of it. Capped profit and loss."),
        "Bull put spread": ([("SELL", "PE", -1, 0), ("BUY", "PE", -1, -1)],
                            "Sell a put below the price, buy a cheaper one further down. Earns if the price stays above the sold put."),
        "Call ratio back spread": ([("SELL", "CE", 0, 0, 1), ("BUY", "CE", 1, 0, 2)],
                                   "Sell one ATM call, buy two higher up. Gains most on a big rise; loses most if the price ends at the bought strike."),
    },
    "Bearish": {
        "Buy put": ([("BUY", "PE", 0, 0)], "Buy the at-the-money put. Earns as the price falls; the most you lose is the premium."),
        "Sell call": ([("SELL", "CE", 1, 0)], "Sell a call above the price. Earns the premium if the price stays below it. Unlimited risk."),
        "Bear put spread": ([("BUY", "PE", 0, 0), ("SELL", "PE", -1, 0)],
                            "Buy the ATM put, sell one lower down to pay for part of it. Capped profit and loss."),
        "Bear call spread": ([("SELL", "CE", 1, 0), ("BUY", "CE", 1, 1)],
                             "Sell a call above the price, buy a cheaper one further up. Earns if the price stays below the sold call."),
        "Put ratio back spread": ([("SELL", "PE", 0, 0, 1), ("BUY", "PE", -1, 0, 2)],
                                  "Sell one ATM put, buy two lower down. Gains most on a big fall; loses most if the price ends at the bought strike."),
    },
    "Rangebound": {
        "Short strangle": ([("SELL", "CE", 1, 0), ("SELL", "PE", -1, 0)],
                           "Sell an out-of-the-money call and put. Earns if the price stays between them. Unlimited risk."),
        "Iron condor": ([("SELL", "CE", 1, 0), ("BUY", "CE", 1, 1), ("SELL", "PE", -1, 0), ("BUY", "PE", -1, -1)],
                        "A short strangle with a bought option further out on each side: the loss is capped, the margin small."),
        "Short straddle": ([("SELL", "CE", 0, 0), ("SELL", "PE", 0, 0)],
                           "Sell the at-the-money call and put. Most premium, earns only if the price barely moves. Unlimited risk."),
        "Iron fly": ([("SELL", "CE", 0, 0), ("SELL", "PE", 0, 0), ("BUY", "CE", 0, 1), ("BUY", "PE", 0, -1)],
                     "A short straddle with protection bought on both sides: capped loss."),
        "Long call butterfly": ([("BUY", "CE", -1, 0, 1), ("SELL", "CE", 0, 0, 2), ("BUY", "CE", 1, 0, 1)],
                                "Buy one call below and one above, sell two at the money. Cheap; earns most if the price ends at the ATM."),
    },
    "Big move": {
        "Long straddle": ([("BUY", "CE", 0, 0), ("BUY", "PE", 0, 0)],
                          "Buy the ATM call and put. Earns on a big move either way; loses the premium if the price stays put."),
        "Long strangle": ([("BUY", "CE", 1, 0), ("BUY", "PE", -1, 0)],
                          "Buy an out-of-the-money call and put. Cheaper than a straddle; needs a bigger move."),
        "Reverse iron condor": ([("BUY", "CE", 1, 0), ("SELL", "CE", 1, 1), ("BUY", "PE", -1, 0), ("SELL", "PE", -1, -1)],
                                "A long strangle with options sold further out to pay for part of it: capped profit and loss."),
    },
}
TEMPLATES = {name: spec for group in VIEWS.values() for name, spec in group.items()}
COLUMNS = ["Side", "Type", "Strike", "Lots", "Price"]
NEAR = 10  # strikes either side of the ATM offered in the legs table


def snap(strikes: list[float], want: float) -> float:
    return min(strikes, key=lambda s: abs(s - want))


def template_legs(name: str, atm: float, away: int, hedge: int, lots: int, strikes: list[float]) -> pd.DataFrame:
    """The template's legs, counted in listed strikes from the ATM (far expiries list fewer, wider-apart strikes)."""
    rows, at = [], strikes.index(atm)
    for side, kind, a, h, *ratio in TEMPLATES[name][0]:
        strike = strikes[min(max(at + a * away + h * hedge, 0), len(strikes) - 1)]
        rows.append({"Side": side, "Type": kind, "Strike": strike, "Lots": lots * (ratio[0] if ratio else 1), "Price": None})
    return pd.DataFrame(rows, columns=COLUMNS)


def build_legs(table: pd.DataFrame, rows: dict[float, dict], lot: int, atm_iv: float) -> tuple[list[dict], list[str]]:
    """The legs for pricing.py from the edited table: live price when Price is blank, the chain's IV (else ATM IV)."""
    legs, problems = [], []
    for _, r in table.dropna(subset=["Side", "Type", "Strike"]).iterrows():
        row = rows.get(float(r["Strike"]))
        if row is None:
            problems.append(f"{r['Strike']:g} isn't a listed strike")
            continue
        k = r["Type"].lower()
        price = r["Price"] if pd.notna(r["Price"]) and r["Price"] else live_price(row, r["Type"], r["Side"])
        if not price:
            problems.append(f"{r['Strike']:g} {r['Type']}: no price")
            continue
        lots = int(r["Lots"]) if pd.notna(r["Lots"]) and r["Lots"] else 1
        legs.append({"side": r["Side"], "kind": r["Type"], "strike": float(r["Strike"]), "lots": lots,
                     "qty": lots * lot, "price": float(price), "iv": float(row.get(f"{k}_iv") or atm_iv),
                     "security_id": row.get(f"{k}_id"), "ltp": row.get(f"{k}_ltp"),
                     "bid": row.get(f"{k}_bid"), "ask": row.get(f"{k}_ask"), "oi": row.get(f"{k}_oi")})
    return legs, problems


def chart(legs: list[dict], spot: float, t: float, days_ahead: float, iv_shift: float, breakevens: list[float]):
    xs = pricing.grid(legs, spot)
    at_expiry = pricing.payoff_at_expiry(legs, xs)
    later = pricing.payoff_before(legs, xs, max(t - days_ahead / pricing.YEAR_DAYS, 0), iv_shift)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=xs, y=np.where(at_expiry >= 0, at_expiry, 0), fill="tozeroy", mode="none",
                             fillcolor="rgba(26,127,55,0.15)", hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=xs, y=np.where(at_expiry < 0, at_expiry, 0), fill="tozeroy", mode="none",
                             fillcolor="rgba(207,34,46,0.13)", hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=xs, y=at_expiry, name="At expiry", line=dict(color="#2a78d6", width=2.5),
                             hovertemplate="Price %{x:,.0f}<br>P&L ₹%{y:,.0f}<extra>At expiry</extra>"))
    label = "Today" if days_ahead == 0 else f"In {days_ahead:g} days"
    fig.add_trace(go.Scatter(x=xs, y=later, name=label + (f", IV {iv_shift:+g}" if iv_shift else ""),
                             line=dict(color="#eb6834", width=2, dash="dot"),
                             hovertemplate="Price %{x:,.0f}<br>P&L ₹%{y:,.0f}<extra>" + label + "</extra>"))
    fig.add_vline(x=spot, line=dict(color="#7f8c8d", width=1), annotation_text=f"Now {spot:,.0f}",
                  annotation_position="top")
    for b in breakevens:
        fig.add_vline(x=b, line=dict(color="#9b59d0", width=1, dash="dash"), annotation_text=f"{b:,.0f}",
                      annotation_position="bottom")
    fig.add_hline(y=0, line=dict(color="#555", width=1))
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
                      legend=dict(orientation="h", y=1.08), xaxis_title="Price at the time", yaxis_title="P&L ₹")
    return fig


st.title("Strategy builder")
names = instruments.names()
top = st.columns([2, 2, 1, 3], vertical_alignment="bottom")
name = top[0].selectbox("Underlying", names, index=0, key="desk-name")
try:
    expiry_list = market.expiries(name)
except dd.DhanError as exc:
    st.error(f"Dhan: {exc}")
    st.stop()
expiry = top[1].selectbox("Expiry", expiry_list[:8], key="desk-expiry",
                          format_func=lambda e: f"{datetime.fromisoformat(e):%d %b %Y}")
if top[2].button("↻ Refresh", width="stretch"):
    market.chain.clear()
u = instruments.underlying(name)
try:
    spot, chain_rows = market.chain(name, expiry)
except dd.DhanError as exc:
    st.error(f"Dhan: {exc}")
    st.stop()
for note in (market.stale(name), market.stale(name, expiry)):
    if note:
        st.warning(note, icon="⚠️")
rows = {r["strike"]: r for r in chain_rows if r.get("ce_id") or r.get("pe_id")}
strikes = sorted(rows)
if not strikes or not spot:
    st.warning("No option chain for this expiry right now.")
    st.stop()
atm = snap(strikes, spot)
atm_row = rows[atm]
atm_iv = float(np.mean([v for v in (atm_row.get("ce_iv"), atm_row.get("pe_iv")) if v]) or 15)
now = datetime.now(dd.IST)
t = pricing.years_left(expiry, now)
days = t * pricing.YEAR_DAYS
top[3].markdown(f"**{name} {spot:,.2f}** · ATM {atm:g} · IV {atm_iv:.1f}% · {days:.1f} days left · lot {u['lot']}")
move = spot * atm_iv / 100 * np.sqrt(t)
st.caption(f"The option prices expect {name} to stay within ±{move:,.0f} ({move / spot:.1%}) by expiry about two times "
           f"in three ({spot - move:,.0f} to {spot + move:,.0f}).")

def mini_payoff(legs: list[dict], spot: float, move: float, uid: str) -> str:
    """A small picture of the strategy's P&L at expiry (profit green, loss red) as SVG, from the live prices."""
    w, h, pad = 160, 56, 4
    reach = max([move * 2.2] + [abs(l["strike"] - spot) * 1.6 for l in legs])
    xs = np.linspace(spot - reach, spot + reach, 120)
    ys = pricing.payoff_at_expiry(legs, xs)
    lo, hi = min(ys.min(), 0), max(ys.max(), 0)
    span = (hi - lo) or 1
    px = lambda x: pad + (x - xs[0]) / (xs[-1] - xs[0]) * (w - 2 * pad)
    py = lambda y: pad + (hi - y) / span * (h - 2 * pad)
    line = " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in zip(xs, ys))
    zero, now = py(0), px(spot)
    return f"""<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" xmlns="http://www.w3.org/2000/svg">
<defs><clipPath id="up{uid}"><rect x="0" y="0" width="{w}" height="{zero:.1f}"/></clipPath>
<clipPath id="dn{uid}"><rect x="0" y="{zero:.1f}" width="{w}" height="{h}"/></clipPath></defs>
<line x1="0" y1="{zero:.1f}" x2="{w}" y2="{zero:.1f}" stroke="#b8c0cc" stroke-dasharray="3 3"/>
<line x1="{now:.1f}" y1="0" x2="{now:.1f}" y2="{h}" stroke="#d5dbe3"/>
<polyline points="{line}" fill="none" stroke="#1a7f37" stroke-width="2.2" clip-path="url(#up{uid})"/>
<polyline points="{line}" fill="none" stroke="#cf222e" stroke-width="2.2" clip-path="url(#dn{uid})"/></svg>"""


def choose(strategy: str) -> None:
    st.session_state["desk-template"] = strategy


st.session_state.setdefault("desk-template", "Short strangle")
st.session_state.setdefault("desk-view", next(v for v, g in VIEWS.items() if st.session_state["desk-template"] in g))
with st.container(border=True):
    pick = st.columns([3, 1, 1, 1], vertical_alignment="bottom")
    view = pick[0].segmented_control("Your view", list(VIEWS), key="desk-view") or "Rangebound"
    away = pick[1].number_input("Sold strikes from ATM", 0, 40, 4 if name == "NIFTY" else 3, key="desk-away",
                                help="How many strikes from the ATM the out-of-the-money legs are.")
    hedge = pick[2].number_input("Hedge strikes further", 1, 40, 4, key="desk-hedge",
                                 help="How many strikes beyond the sold option the bought (protection) leg is.")
    lots = pick[3].number_input("Lots", 1, 100, 1, key="desk-lots")
    # The cards: each strategy's payoff at expiry from the live prices, at the strikes chosen above.
    cards = st.columns(5)
    for i, (strategy, (_, about)) in enumerate(VIEWS[view].items()):
        drawn, _ = build_legs(template_legs(strategy, atm, away, hedge, 1, strikes), rows, u["lot"], atm_iv)
        on = strategy == st.session_state["desk-template"]
        with cards[i % 5].container(border=True, key=f"desk-card-{'on' if on else 'off'}-{i}"):
            if drawn:
                st.markdown(mini_payoff(drawn, spot, move, f"{view[:3]}{i}"), unsafe_allow_html=True)
            st.button(strategy, key=f"desk-pick-{strategy}", on_click=choose, args=(strategy,), help=about,
                      type="primary" if on else "secondary", width="stretch")
    template = st.session_state["desk-template"]
    st.caption(f"**{template}**: {TEMPLATES[template][1]} Change any leg in the table below.")
    # New legs when the strategy, its strikes or lots, the underlying or the expiry change.
    wanted = (name, expiry, template, away, hedge, lots)
    if "desk-legs" not in st.session_state or st.session_state.get("desk-legs-for") != wanted:
        st.session_state["desk-legs"] = template_legs(template, atm, away, hedge, lots, strikes)
        st.session_state["desk-legs-for"] = wanted
        st.session_state["desk-version"] = st.session_state.get("desk-version", 0) + 1

st.markdown("**Legs** · edit any cell, add a row at the bottom, or select a row and delete it. Price blank = the live "
            "price (bid when selling, ask when buying).")
# The strike list: NEAR strikes either side of the ATM, and the legs' own strikes when further out.
at = strikes.index(atm)
choices = sorted(set(strikes[max(at - NEAR, 0):at + NEAR + 1])
                 | {float(s) for s in st.session_state["desk-legs"]["Strike"].dropna() if float(s) in rows})
edited = st.container(key="editable-desk-legs").data_editor(
    st.session_state["desk-legs"], key=f"desk-editor-{st.session_state['desk-version']}", num_rows="dynamic",
    hide_index=True, width="stretch",
    column_config={"Side": st.column_config.SelectboxColumn(options=["SELL", "BUY"], required=True),
                   "Type": st.column_config.SelectboxColumn(options=["CE", "PE"], required=True),
                   "Strike": st.column_config.SelectboxColumn(options=choices, required=True),
                   "Lots": st.column_config.NumberColumn(min_value=1, step=1, default=1),
                   "Price": st.column_config.NumberColumn("Price (blank = live)", min_value=0.0, format="%.2f")})
legs, problems = build_legs(edited, rows, u["lot"], atm_iv)
for p in problems:
    st.warning(p)
if not legs:
    st.info("Add at least one leg.")
    st.stop()

s = pricing.stats(legs, spot, t, atm_iv)
g = pricing.position_greeks(legs, spot, t)
key = tuple((l["security_id"], l["side"], l["qty"], round(l["price"], 2)) for l in legs)
combo = market.margin_cached(key)
sells = [l for l in legs if l["side"] == "SELL"]
alone = sum((market.margin_cached(((l["security_id"], "SELL", l["qty"], round(l["price"], 2)),)) or {}).get("total", 0)
            for l in sells)

st.markdown("### Result")
m = st.columns(4)
m[0].metric("Premium " + ("received" if s["credit"] >= 0 else "paid"), rs(abs(s["credit"])))
m[1].metric("Max profit", rs(s["max_profit"]))
m[2].metric("Max loss", rs(s["max_loss"]))
m[3].metric("Chance of profit", f"{s['pop']:.0%}", help="At expiry, from the ATM IV (the market's own expectation).")
m = st.columns(4)
if combo and "error" not in combo:
    m[0].metric("Margin needed", rs(combo["total"]), help=f"Dhan's margin for all legs together: SPAN "
                f"₹{combo['span']:,.0f} + exposure ₹{combo['exposure']:,.0f}.")
    if alone and alone > combo["total"]:
        m[1].metric("Margin benefit", rs(alone - combo["total"]), f"{(alone - combo['total']) / alone:.0%} less",
                    help=f"The sold legs each on their own would need ₹{alone:,.0f} in all. Bought hedges, and a "
                         f"call and put sold together, cut it.")
    if s["max_profit"] is not None and combo["total"]:
        m[2].metric("Max return on margin", f"{s['max_profit'] / combo['total']:.1%}")
else:
    m[0].metric("Margin needed", "–", help=(combo or {}).get("error", "Dhan couldn't say."))
be = s["breakevens"]
m[3].metric("Breakeven" + ("s" if len(be) > 1 else ""), " / ".join(f"{b:,.0f}" for b in be) or "–",
            help=" · ".join(f"{b:,.0f} is {b / spot - 1:+.1%} from now" for b in be))

c = st.columns([1, 1, 3])
max_days = max(float(np.floor(days)), 0.5)
days_ahead = c[0].slider("Show the P&L in … days", 0.0, max_days, 0.0, 0.5)
iv_shift = c[1].slider("IV change (points)", -10.0, 10.0, 0.0, 0.5)
st.plotly_chart(chart(legs, spot, t, days_ahead, iv_shift, be), width="stretch")

st.markdown("### Greeks")
gm = st.columns(4)
gm[0].metric("Delta", f"{g['delta']:+,.0f}", help="₹ gained (−: lost) for a ₹1 rise in the price, right now.")
gm[1].metric("Theta", rs(g["theta"], True) + "/day", help="₹ earned (+) or lost each day from time passing alone.")
gm[2].metric("Vega", rs(g["vega"], True), help="₹ made or lost if IV rises 1 point. Sellers lose when IV rises.")
gm[3].metric("Gamma", f"{g['gamma']:+.3f}", help="How fast delta changes as the price moves. Negative for sellers: "
             "moves against you speed up.")
leg_table = pd.DataFrame([{
    "Leg": f"{l['side']} {l['lots']}× {l['strike']:g} {l['kind']}", "Price": l["price"], "Bid": l["bid"],
    "Ask": l["ask"], "IV %": l["iv"], "OI": l["oi"],
    **{k.capitalize(): pricing.sign(l) * l["qty"] * v
       for k, v in pricing.greeks(spot, l["strike"], t, l["iv"], l["kind"]).items()}} for l in legs])
st.dataframe(leg_table, hide_index=True, width="stretch",
             column_config={"Delta": st.column_config.NumberColumn(format="%+.0f"),
                            "Gamma": st.column_config.NumberColumn(format="%+.3f"),
                            "Theta": st.column_config.NumberColumn("Theta ₹/day", format="%+.0f"),
                            "Vega": st.column_config.NumberColumn("Vega ₹", format="%+.0f")})

st.markdown("### Save as a paper position")
with st.form("save"):
    title = st.text_input("Name", f"{name} {template} "
                                  f"{datetime.fromisoformat(expiry):%d%b}".upper())
    note = st.text_input("Why (optional)", "")
    if st.form_submit_button("Save at these prices", type="primary"):
        positions, version = store.load()
        positions.insert(0, {
            "id": f"{int(time.time() * 1000)}", "name": title, "underlying": name, "expiry": expiry,
            "opened": int(time.time() * 1000), "spot": spot, "atm_iv": atm_iv, "note": note, "status": "open",
            "margin": (combo or {}).get("total"), "credit": s["credit"], "max_profit": s["max_profit"],
            "max_loss": s["max_loss"], "breakevens": be, "pop": s["pop"],
            "legs": [{k: l[k] for k in ("side", "kind", "strike", "lots", "qty", "price", "iv", "security_id")}
                     for l in legs]})
        error = store.save(positions, version, f"Paper: open {title}")
        if error:
            st.error(error)
        else:
            st.success(f"Saved to {store.where()}. See it on Positions.")
