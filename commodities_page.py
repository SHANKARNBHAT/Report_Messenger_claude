"""
COMMODITIES: links to the international commodity charts (Brent and WTI crude oil, natural gas, gold, silver,
copper), each on its own or all on one chart.

DM Charts symbols: the FXCM ones on its home page (fxcm:XAUUSD, fxcm:XAGUSD, fxcm:COPPER, fxcm:USOIL); Brent is
UKOIL from its MT5 feed and natural gas NatGas from Pepperstone (as the user found them). The US dollar index is
left out until its symbol is known. TradingView stays as a second site for symbols DM Charts doesn't have.
"""

from urllib.parse import quote

import streamlit as st

DM_CHART = "https://dmcharts.com/chart/"
TRADINGVIEW = "https://www.tradingview.com/chart/"
SITES = {"DM Charts": lambda symbol, tf: f"{DM_CHART}?tf={tf}&symbol={quote(symbol, safe=':')}",
         "TradingView": lambda symbol, tf: f"{TRADINGVIEW}?interval={tf}&symbol={quote(symbol, safe=':')}"}
# Name -> (site, symbol, what it is).
COMMODITIES = {
    "BRENT": ("DM Charts", "mt5:UKOIL", "Brent crude oil, $ a barrel"),
    "WTI": ("DM Charts", "fxcm:USOIL", "US (WTI) crude oil, $ a barrel"),
    "NATGAS": ("DM Charts", "pepperstone:NatGas", "Natural gas (spot), $ per mmBtu"),
    "GOLD": ("DM Charts", "fxcm:XAUUSD", "Gold, $ an ounce"),
    "SILVER": ("DM Charts", "fxcm:XAGUSD", "Silver, $ an ounce"),
    "COPPER": ("DM Charts", "fxcm:COPPER", "Copper, $ a pound"),
}
TIMEFRAMES = {"15": "15m", "120": "2H", "240": "4H", "D": "Daily"}  # minutes or D, the same on both sites

st.title("🌍 Commodities")
st.caption("International commodity prices on DM Charts (open in a new tab). Traded around the clock on weekdays, "
           "so the charts move outside Indian market hours too.")
# A timeframe no longer offered (1H), kept from before, would be an error: back to the default.
if st.session_state.get("commodities-tf") not in (None, *TIMEFRAMES):
    del st.session_state["commodities-tf"]
tf = st.segmented_control("Timeframe", list(TIMEFRAMES), default="15", format_func=TIMEFRAMES.get,
                          key="commodities-tf") or "15"
cols = st.columns(len(COMMODITIES))
for col, (name, (site, symbol, what)) in zip(cols, COMMODITIES.items()):
    col.link_button(f"📈 {name}", SITES[site](symbol, tf), help=f"{what} · {symbol} on {site}", width="stretch")
dm = [s for site, s, _ in COMMODITIES.values() if site == "DM Charts"]
st.link_button("📊 All on one chart", f"{DM_CHART}?spaghetti=" + ",".join(dm),
               help="Every commodity above on one chart, to compare the moves", width="stretch")
st.dataframe([{"Commodity": n, "What": w, "Chart": site, "Symbol": s} for n, (site, s, w) in COMMODITIES.items()],
             hide_index=True, width="stretch")
