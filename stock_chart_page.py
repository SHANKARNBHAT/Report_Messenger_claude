"""
One chart on a page of its own, opened in a new browser tab from a 📈 link: the Pre open page's chart (candles,
SMA 8 / 20 / 50, the volume profile POC / VAH / VAL / High / Low, the CPRs and the open).
  /chart?stock=ABB&tf=2H                an Options stock (the Pre open tables): Dhan candles, 15m to Daily.
  /chart?stock=IRCON&kind=cash          a CASH page stock (Chartink Triggers, Fundamentals): end of day only,
                                        Yahoo's daily candles, no Dhan (pre_open_page.cash_feed).
  /chart?stock=NIFTY&kind=index&tf=15m  NIFTY / BANKNIFTY (Autotrader INDEX\\FUTURES page): Dhan candles, 15m to
                                        Daily (pre_open_page.index_feed).
"""

import streamlit as st

import dhan_data
import pre_open as po
import pre_open_page as pop

kind = st.query_params.get("kind") or "options"
wanted = (st.query_params.get("stock") or "").upper().strip()
if kind == "options" and wanted in dhan_data.INDICES:
    kind = "index"
elif kind == "options" and wanted and wanted not in po.stock_ids():
    kind = "cash"  # not an Options stock: its end-of-day chart
tf = st.query_params.get("tf") if st.query_params.get("tf") in pop.CHART_TFS else None

if kind == "cash":
    stock = st.text_input("Stock (NSE symbol)", wanted, key="chart-page-cash").upper().strip()
    if not stock:
        st.stop()
    st.query_params.update(stock=stock, kind=kind)
    st.title(f"📈 {stock}")
    with st.spinner("Daily candles..."):
        feed = pop.cash_feed(stock)
    pop.show_chart([stock], {}, {}, key=f"cash-{stock}", stock=stock, start_tf="D", feed=feed)
    st.stop()

if kind == "index":
    names = list(dhan_data.INDICES)
    stock = st.segmented_control("Index", names, default=wanted if wanted in names else names[0],
                                 key="chart-page-index") or names[0]
    st.query_params.update(stock=stock, kind=kind, tf=tf or "15m")
    st.title(f"📈 {stock}")
    try:
        feed = pop.index_feed(stock)
    except dhan_data.DhanError as e:
        st.error(str(e))
        st.stop()
    pop.show_chart([stock], {}, {}, key=f"index-{stock}", stock=stock, start_tf=tf or "15m", feed=feed)
    st.stop()

ids = po.stock_ids()
stocks = sorted(ids)
tf = tf or "15m"
if not stocks:
    st.error("Could not read the Options stocks.")
    st.stop()
if wanted and wanted not in ids:
    st.warning(f"{wanted} is not one of the Options stocks (daily ATR above ₹100); pick one below.")

stock = st.selectbox("Stock", stocks, index=stocks.index(wanted) if wanted in ids else 0, key="chart-page-stock")
st.query_params.update(stock=stock, tf=tf)  # the address shows the stock picked, to bookmark or share
st.title(f"📈 {stock}")

try:
    profile = pop.profile_rows()
except (OSError, ValueError, KeyError):
    profile = {}
    st.caption("Could not load the volume profile levels: candles only.")
result = pop.latest() or {}
opens = {r["Stock"]: r["Open"] for r in result.get("rows", [])}
if stock in opens:
    st.caption(f"Open {opens[stock]:.2f} on {result['date']} (the Pre open run).")
pop.show_chart(stocks, profile, opens, key=f"page-{stock}", stock=stock, start_tf=tf)
