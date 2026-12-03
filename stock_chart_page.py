"""
One stock's chart on a page of its own (/chart?stock=ABB&tf=2H): the Pre open page's chart (candles, SMA 8 / 20 /
50, the volume profile POC / VAH / VAL / High / Low and the open), opened in a new browser tab from the 📈 link
beside each stock in the Pre open tables. Only the Options stocks (the Option chain's F&O stocks with a daily
ATR above ₹100: pre_open.stock_ids).
"""

import streamlit as st

import pre_open as po
import pre_open_page as pop

ids = po.stock_ids()
stocks = sorted(ids)
wanted = (st.query_params.get("stock") or "").upper()
tf = st.query_params.get("tf") if st.query_params.get("tf") in pop.CHART_TFS else "15m"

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
