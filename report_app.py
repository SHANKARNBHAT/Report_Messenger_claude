"""
Entry point of the dashboard. Three menus at the top, CASH (Chartink dashboard, Fundamentals),
FUTURES (Futures simulator, Auto trader) and OPTIONS (Pre open, Option chain, Autotrader INDEX\\FUTURES,
Alerts log), switch between:
  * Chartink dashboard  chartink_dashboard.py: live results of a Chartink dashboard (opens first)
  * (Market reports      reports_page.py: Futures and Cash reports from the pipeline; off
    the menu for now, see the commented line in `pages`)
  * Fundamentals        fundamentals_page.py: stocks institutions are buying (long term)
  * Futures simulator   futures_simulator.py: paper trading of NSE futures and 2H signals
  * Auto trader         auto_trader_page.py: the account auto_trader.py trades on a schedule
  * (retired) F&O ATR   atr_strikes_page.py: F&O stocks whose ATR is above their strike interval (code kept)
  * Option chain        option_chain_page.py: NIFTY / BANKNIFTY option chain and ATM CE/PE HA from Dhan
"""

import streamlit as st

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

# Menu at the top: the page links share the width equally and are larger.
st.html(
    """
    <style>
    [data-testid="stToolbar"] .rc-overflow { flex: 1 1 auto; }
    /* Equal widths whatever the label: a tab may be narrower than its text (min-width: 0),
       which then wraps onto a second line rather than widening it. */
    [data-testid="stToolbar"] .rc-overflow-item:has([data-testid="stTopNavLink"]) { flex: 1 1 0; min-width: 0; }
    [data-testid="stToolbar"] .rc-overflow-item:has([data-testid="stTopNavLink"]) > div,
    [data-testid="stTopNavLinkContainer"] { width: 100%; min-width: 0; }
    /* All the tabs fit on one row: the text scales with the window (about 1rem on a wide
       screen, smaller on a laptop) and wraps only between words, never inside one. */
    [data-testid="stTopNavLink"] {
      width: calc(100% - .3rem); min-width: 0; margin: 0 .15rem; min-height: 2.6rem; justify-content: center;
      gap: .3rem; padding: .2rem .35rem; border: 1px solid #dce6f3; border-radius: 10px; overflow: hidden;
    }
    [data-testid="stTopNavLink"] * { font-size: clamp(.72rem, .78vw, 1rem) !important; font-weight: 600; }
    [data-testid="stTopNavLink"] > :last-child,
    [data-testid="stTopNavLink"] > :last-child * {
      min-width: 0; white-space: normal !important; text-align: center; line-height: 1.15;
      overflow-wrap: normal; word-break: normal; hyphens: none;
    }
    /* Narrower windows: drop the icons to leave the room to the names. */
    @media (max-width: 1250px) {
      [data-testid="stTopNavLink"] > :first-child:not(:last-child) { display: none; }
    }

    /* Phones: the page menu moves into the sidebar, so make its button easy to see, and
       wrap tabs onto more lines on every page so none hide off the right edge. */
    @media (max-width: 700px) {
      [data-testid="stExpandSidebarButton"] {
        width: auto !important; height: auto !important; padding: .35rem .8rem;
        border: 1px solid #126e72; border-radius: 10px; background: #e6f3f2; color: #126e72;
      }
      [data-testid="stExpandSidebarButton"] > * { display: none; }
      [data-testid="stExpandSidebarButton"]::after { content: "☰ Menu"; font-weight: 600; }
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

# Three menus at the top, each opening a list of its pages.
pages = {
    "CASH": [
        st.Page("chartink_dashboard.py", title="Chartink dashboard", icon="📊", url_path="chartink", default=True),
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
st.navigation(pages, position="top").run()
