"""
Entry point of the dashboard. Three menus at the top, CASH (Chartink Triggers, Fundamentals),
FUTURES (Futures simulator, Auto trader) and OPTIONS (Pre open, Option chain, Autotrader INDEX\\FUTURES,
Alerts log), switch between:
  * Chartink Triggers   chartink_dashboard.py: live results of a Chartink dashboard (opens first)
  * (Market reports      reports_page.py: Futures and Cash reports from the pipeline; off
    the menu for now, see the commented line in `pages`)
  * Fundamentals        fundamentals_page.py: stocks institutions are buying (long term)
  * Futures simulator   futures_simulator.py: paper trading of NSE futures and 2H signals
  * Auto trader         auto_trader_page.py: the account auto_trader.py trades on a schedule
  * (retired) F&O ATR   atr_strikes_page.py: F&O stocks whose ATR is above their strike interval (code kept)
  * Option chain        option_chain_page.py: NIFTY / BANKNIFTY option chain and ATM CE/PE HA from Dhan
"""

import streamlit as st

import app_switch
from page_settings import restore

# Choices made on one page, kept while another page is open (see page_settings.py).
restore(["segment", "refresh", "charts", "snapshot", "atr-min-ratio", "atr-search"])

# A second sideways scrollbar above every table, moving with the table's own at the bottom:
# Streamlit's tables only have the bottom one. Checked every second, as tables come and go.
st.html(
    """
    <script>
    if (!window.topScrollbars) {
      window.topScrollbars = true;
      const attach = (frame) => {
        const scroller = frame.querySelector(".dvn-scroller");
        if (!scroller) return;
        let bar = frame.previousElementSibling;
        if (!bar || !bar.classList.contains("top-scrollbar")) {
          bar = document.createElement("div");
          bar.className = "top-scrollbar";
          bar.style.cssText = "overflow-x: auto; overflow-y: hidden; height: 16px;";
          bar.appendChild(document.createElement("div")).style.height = "1px";
          bar.addEventListener("scroll", () => {
            if (bar.table && bar.table.scrollLeft !== bar.scrollLeft) bar.table.scrollLeft = bar.scrollLeft;
          });
          frame.parentNode.insertBefore(bar, frame);
        }
        if (bar.table !== scroller) {  // a new table, or the same one drawn again
          bar.table = scroller;
          scroller.addEventListener("scroll", () => {
            if (bar.table === scroller && bar.scrollLeft !== scroller.scrollLeft) bar.scrollLeft = scroller.scrollLeft;
          });
        }
        bar.firstChild.style.width = scroller.scrollWidth + "px";
        bar.style.width = scroller.clientWidth + "px";
        bar.style.display = scroller.scrollWidth > scroller.clientWidth + 1 ? "block" : "none";
      };
      setInterval(() => document.querySelectorAll('[data-testid="stDataFrame"]').forEach(attach), 1000);
    }
    </script>
    """,
    unsafe_allow_javascript=True,
)

# Menu at the top (see the end): a row of sections and, under it, the open section's pages as
# tabs of equal width; the open section and page are coloured.
st.html(
    """
    <style>
    .st-key-menu [data-testid="stPageLink"] a {
      justify-content: center; min-height: 2.6rem; border: 1px solid #dce6f3; border-radius: 10px;
    }
    .st-key-menu [data-testid="stPageLink"] a * { font-weight: 600; }
    .st-key-menu [class*="st-key-menu-"][class*="-on-"] [data-testid="stPageLink"] a {
      background: #e6f3f2; border-color: #126e72; color: #126e72;
    }
    /* The sections by name only, without their first page's icon. */
    .st-key-menu [class*="st-key-menu-s-"] [data-testid="stPageLink"] a > :first-child:not(:last-child) { display: none; }
    .st-key-menu [class*="st-key-menu-s-"] [data-testid="stPageLink"] a * { font-size: 1.05rem; letter-spacing: .04em; }

    /* Phones: wrap tabs onto more lines on every page so none hide off the right edge. */
    @media (max-width: 700px) {
      [data-testid="stTabs"] [role="tablist"] { flex-wrap: wrap; gap: .3rem; overflow: visible !important; }
      [data-testid="stTabs"] [data-baseweb="tab-highlight"],
      [data-testid="stTabs"] [data-baseweb="tab-border"] { display: none; }
      [data-testid="stTabs"] [role="tab"] {
        min-height: 2.4rem; padding: 0 .7rem; border: 1px solid #dce6f3; border-radius: 10px;
      }
      [data-testid="stTabs"] [role="tab"][aria-selected="true"] {
        background: #e6f3f2; border-color: #126e72;
      }
    }
    </style>
    """
)

# The pages by section, as the menu shows them.
pages = {
    "CASH": [
        st.Page("chartink_dashboard.py", title="Chartink Triggers", icon="📊", url_path="chartink", default=True),
        # st.Page("reports_page.py", title="Market reports", icon="📰", url_path="reports"),
        st.Page("fundamentals_page.py", title="Fundamentals", icon="🏛️", url_path="fundamentals"),
    ],
    "FUTURES": [
        st.Page("futures_simulator.py", title="Futures simulator", icon="🧪", url_path="simulator"),
        st.Page("auto_trader_page.py", title="Auto trader", icon="🤖", url_path="auto"),
        # st.Page("atr_strikes_page.py", title="F&O ATR", icon="📏", url_path="fno-atr"),  # retired 28 Nov 2026: ATR lags (code kept)
    ],
    "OPTIONS": [
        st.Page("pre_open_page.py", title="Pre open", icon=":material/wb_twilight:", url_path="pre-open"),
        st.Page("option_chain_page.py", title="Option chain", icon="🧮", url_path="option-chain"),
        st.Page("index_trader_page.py", title="Autotrader INDEX\\FUTURES", icon="📈", url_path="auto-index"),
        st.Page("alerts_log_page.py", title="Alerts log", icon="🔔", url_path="alerts-log"),
    ],
}
# Switched off (app_switch.py): only the "App is off" page, unless this browser is unlocked.
app_switch.gate()
# One stock's chart (stock_chart_page.py), opened in a new browser tab from the 📈 links of the Pre open
# tables: not in the menu; the menu shows OPTIONS while it is open.
chart_page = st.Page("stock_chart_page.py", title="Chart", icon="📈", url_path="chart")
page = st.navigation(pages | {"CHART": [chart_page]}, position="hidden")
section = next((name for name, items in pages.items() if any(p.title == page.title for p in items)), "OPTIONS")
with st.container(key="menu"):
    # A section opens on its first page.
    columns = st.columns([3] * len(pages) + [2], vertical_alignment="center")
    for column, (name, items) in zip(columns, pages.items()):
        with column.container(key=f"menu-s-{'on' if name == section else 'off'}-{name.lower()}"):
            st.page_link(items[0], label=name, width="stretch")
    with columns[-1]:
        app_switch.control()  # the app's on / off switch
    for column, item in zip(st.columns(len(pages[section])), pages[section]):
        with column.container(key=f"menu-p-{'on' if item.title == page.title else 'off'}-{item.url_path or 'home'}"):
            st.page_link(item, width="stretch")
page.run()
