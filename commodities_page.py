"""
COMMODITIES: links to the international commodity charts on DM Charts (crude oil, natural gas,
gold, silver, copper), each on its own or all on one chart.

DM Charts takes the FXCM CFD symbols for these; only the ones on its home page are used (fxcm:XAUUSD, fxcm:XAGUSD,
fxcm:NGAS, fxcm:COPPER, fxcm:USOIL). Brent and the US dollar index are left out until their symbols are known.
"""

from urllib.parse import quote

import streamlit as st

DM_CHART = "https://dmcharts.com/chart/"
# Name -> (DM Charts symbol, what it is).
COMMODITIES = {
    "WTI": ("fxcm:USOIL", "US (WTI) crude oil, $ a barrel"),
    "NATGAS": ("fxcm:NGAS", "Natural gas (Henry Hub), $ per mmBtu"),
    "GOLD": ("fxcm:XAUUSD", "Gold, $ an ounce"),
    "SILVER": ("fxcm:XAGUSD", "Silver, $ an ounce"),
    "COPPER": ("fxcm:COPPER", "Copper, $ a pound"),
}
TIMEFRAMES = {"15": "15m", "60": "1H", "240": "4H", "D": "Daily"}


def chart_url(symbol: str, tf: str) -> str:
    return f"{DM_CHART}?tf={tf}&symbol={quote(symbol, safe=':')}"


st.title("🌍 Commodities")
st.caption("International commodity prices on DM Charts (opens in a new tab). Traded around the clock on "
           "weekdays, so the charts move outside Indian market hours too.")
tf = st.segmented_control("Timeframe", list(TIMEFRAMES), default="15", format_func=TIMEFRAMES.get,
                          key="commodities-tf") or "15"
cols = st.columns(len(COMMODITIES))
for i, (name, (symbol, what)) in enumerate(COMMODITIES.items()):
    cols[i].link_button(f"📈 {name}", chart_url(symbol, tf), help=f"{what} · {symbol}", width="stretch")
st.link_button("📊 All on one chart", f"{DM_CHART}?spaghetti=" + ",".join(s for s, _ in COMMODITIES.values()),
               help="Every commodity above on one chart, to compare the moves",width="stretch")
st.dataframe([{"Commodity": n, "What": w, "DM Charts symbol": s} for n, (s, w) in COMMODITIES.items()],
             hide_index=True, width="stretch")
