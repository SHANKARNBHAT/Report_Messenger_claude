"""
Entry point of the dashboard. Three menus at the top, CASH (Technical Triggers, Fundamentals),
FUTURES (Futures simulator, Auto trader) and OPTIONS (Pre open, Option chain, Auto Options Buying,
Alerts log), switch between:
  * Technical Triggers  chartink_dashboard.py: live results of a Chartink dashboard (opens first)
  * (Market reports      reports_page.py: Futures and Cash reports from the pipeline; off
    the menu for now, see the commented line in `pages`)
  * Fundamentals        fundamentals_page.py: stocks institutions are buying (long term)
  * Futures simulator   futures_simulator.py: paper trading of NSE futures and 2H signals
  * Auto trader         auto_trader_page.py: the account auto_trader.py trades on a schedule
  * (retired) F&O ATR   atr_strikes_page.py: F&O stocks whose ATR is above their strike interval (code kept)
  * Option chain        option_chain_page.py: NIFTY / BANKNIFTY option chain and ATM CE/PE HA from Dhan
"""

import importlib
import os
import sys
import time

import streamlit as st


@st.cache_resource(show_spinner=False)
def _started() -> float:
    """When this server loaded the app's modules (the first run)."""
    return time.time()


def _reload_changed() -> None:
    """Streamlit Cloud pulls new code but keeps the app's modules imported before in memory, so a page could call a
    function its module doesn't have yet (AttributeError). Each of the app's own modules whose file changed since it
    was loaded is loaded again (also desk/, the selling desk's helpers), the ones imported last (the helpers) first."""
    here = os.path.dirname(os.path.abspath(__file__))
    started = _started()
    changed = []
    for name, module in list(sys.modules.items()):
        path = getattr(module, "__file__", None) or ""
        if not path.endswith(".py") or os.path.dirname(os.path.abspath(path)) not in (here, os.path.join(here, "desk")):
            continue
        try:
            if os.path.getmtime(path) > getattr(module, "_loaded_at", started):
                changed.append(module)
        except OSError:
            continue
    for module in reversed(changed):
        try:
            importlib.reload(module)
        except Exception:  # a page imports it again as it can; the app keeps going
            pass
        module._loaded_at = time.time()


_reload_changed()

import app_switch  # noqa: E402
import fire_alerts  # noqa: E402
import lazy_tabs  # noqa: E402
from page_settings import restore  # noqa: E402

# Every keyed widget keeps its value while its tab is closed (pages whose tabs run only when open: lazy_tabs.py).
lazy_tabs.persist_widgets()

# Choices made on one page, kept while another page is open (see page_settings.py).
restore(["segment", "refresh", "charts", "snapshot", "atr-min-ratio", "atr-search"])
if "charts" not in st.session_state:
    # The saved chart site is fetched by chart_choice.picker() when a chart page opens, not on every app startup.
    st.session_state["charts"] = "DM Charts"
    st.session_state["_chart_site_loaded"] = False
elif "_chart_site_loaded" not in st.session_state:
    # A choice restored by page_settings.py is already this visit's value; don't replace it with GitHub.
    st.session_state["_chart_site_loaded"] = True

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

    // Candle charts: the price axis fits and centres the candles in view when the chart opens, when its
    // timeframe buttons switch, and after every pan or mouse-wheel zoom of the dates (as TradingView does).
    // Streamlit's Plotly isn't reachable from here, so the same version is loaded once for its relayout.
    if (!window.chartAutoscale) {
      window.chartAutoscale = true;
      const loadPlotly = () => window.plotlyLoading || (window.plotlyLoading = new Promise((ok, fail) => {
        if (window.Plotly) return ok(window.Plotly);
        const s = document.createElement("script");
        s.src = "https://cdn.plot.ly/plotly-4.1.1.min.js";
        s.onload = () => ok(window.Plotly);
        s.onerror = fail;
        document.head.appendChild(s);
      }));
      const fit = (gd, names) => {
        const full = gd._fullLayout, changes = {};
        if (!full) return;
        for (const name of names) {
          const xa = full[name];
          if (!xa || !xa.range) continue;
          let a = xa.r2l(xa.range[0]), b = xa.r2l(xa.range[1]);
          const traces = (gd._fullData || []).filter(
            (t) => t.visible === true && t.type === "candlestick" && (t.xaxis || "x") === xa._id);
          if (!traces.length) continue;
          // Kept within the candles: a pan or zoom past the first or last candle is moved back.
          let first = Infinity, last = -Infinity;
          for (const t of traces) {
            for (let i = 0; i < t.x.length; i++) {
              const p = xa.d2l(t.x[i]);
              first = Math.min(first, p);
              last = Math.max(last, p);
            }
          }
          const edge = xa.type === "category" ? 2 : (last - first) * 0.01, width = b - a;
          const [left, right] = [first - edge, last + edge];
          const [na, nb] = width >= right - left ? [left, right]
            : a < left ? [left, left + width] : b > right ? [right - width, right] : [a, b];
          if (na !== a || nb !== b) {
            changes[name + ".range"] = [xa.l2r(na), xa.l2r(nb)];
            [a, b] = [na, nb];
          }
          let lo = Infinity, hi = -Infinity, y = null;
          for (const t of traces) {
            y = t.yaxis || "y";
            for (let i = 0; i < t.x.length; i++) {
              const p = xa.d2l(t.x[i]);
              if (p >= a - 0.5 && p <= b + 0.5 && t.low[i] != null) {
                lo = Math.min(lo, t.low[i]);
                hi = Math.max(hi, t.high[i]);
              }
            }
          }
          if (y && hi > lo) {
            const pad = (hi - lo) * 0.06;
            let [bottom, top] = [lo - pad, hi + pad];
            // Room for the marks in view over and under the candles (delivery, volume, OI spurts, triggers).
            for (const t of gd._fullData) {
              if (t.visible !== true || t.type !== "scatter" || (t.xaxis || "x") !== xa._id
                  || !/^(markers|text)$/.test(t.mode)) continue;
              for (let i = 0; i < t.x.length; i++) {
                const p = xa.d2l(t.x[i]);
                if (p < a - 0.5 || p > b + 0.5 || t.y[i] == null) continue;
                bottom = Math.min(bottom, t.y[i] - pad / 2);
                top = Math.max(top, t.y[i] + pad / 2);
              }
            }
            changes[(y === "y" ? "yaxis" : "yaxis" + y.slice(1)) + ".range"] = [bottom, top];
          }
        }
        if (Object.keys(changes).length) loadPlotly().then((P) => P.relayout(gd, changes)).catch(() => {});
      };
      const shown = (gd) => Object.keys(gd._fullLayout || {}).filter(
        (k) => /^xaxis\d*$/.test(k) && gd._fullLayout[k].visible !== false);
      setInterval(() => document.querySelectorAll(".js-plotly-plot").forEach((gd) => {
        if (gd.autoscaleOn || !gd.on || !(gd._fullData || []).some((t) => t.type === "candlestick")) return;
        gd.autoscaleOn = true;
        gd.on("plotly_relayout", (ev) => {
          const names = [...new Set(Object.keys(ev).filter((k) => /^xaxis\d*\.(range|autorange)/.test(k))
                                                   .map((k) => k.split(".")[0]))];
          if (names.length) fit(gd, names);
        });
        gd.on("plotly_update", () => fit(gd, shown(gd)));  // a timeframe button
        fit(gd, shown(gd));  // as it opens
      }), 700);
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
    /* Tables: no floating "full cell text" box on double-click (it stays put on scroll); a click opens the
       details pop-up instead (row_details). Not on a page with an editable table, which needs that box to edit
       a cell (the selling desk's legs, inside a container keyed "editable"). */
    body:not(:has([class*="st-key-editable"])) :is(.gdg-clip-region, .gdg-style, .gdg-unstyle, .gdg-d19meir1,
      div:has(> .gdg-clip-region)) { display: none !important; }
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

    /* Figures (st.metric) on every page: bold names, the figure only 2 points bigger than its name (0.875rem). */
    [data-testid="stMetricLabel"], [data-testid="stMetricLabel"] p { font-weight: 700; }
    [data-testid="stMetricValue"] { font-size: calc(0.875rem + 2pt); line-height: 1.5; }

    /* Tabs that don't fit go onto a second line, on every page, so none hide off the right edge. */
    [data-testid="stTabs"] [role="tablist"] { flex-wrap: wrap; row-gap: .3rem; height: auto; overflow: visible !important; }
    /* Phones: the tabs as small boxes. */
    @media (max-width: 700px) {
      [data-testid="stTabs"] [role="tablist"] { gap: .3rem; }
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

# The pages by section, as the menu shows them: by what you're doing (23 Dec 2026), no longer by market.
# MORNING: the first look of the day; TRADE: the tools to act; TESTING: how the paper strategies are doing;
# RESEARCH: scans and lists to dig in. A section opens on its first page.
pages = {
    "MORNING": [
        # The home page (23 Dec 2026): small files only, then the other pages' data warmed in the background (warmup.py).
        st.Page("today_page.py", title="Today", icon="☀️", url_path="today", default=True),
        st.Page("pre_open_page.py", title="Pre open", icon=":material/wb_twilight:", url_path="pre-open"),
    ],
    "TRADE": [
        st.Page("option_chain_page.py", title="Option chain", icon="🧮", url_path="option-chain"),
        st.Page("quick_trade_page.py", title="Quick trade", icon="⚡", url_path="quick-trade"),
        st.Page("sell_candidates_page.py", title="Option sellers' list", icon="🛡️", url_path="sellers-list"),
        st.Page("futures_simulator.py", title="Futures simulator", icon="🧪", url_path="simulator"),
    ],
    # Options selling desk (24 Dec 2026, from the separate Options_Seller app): a strategy builder with Dhan's real
    # margin for the whole combo, payoff and Greeks, and paper positions (desk/). Analysis and paper only, no orders.
    "STRATEGY BUILDER": [
        st.Page("desk_builder_page.py", title="Strategy builder", icon="📐", url_path="desk-builder"),
        st.Page("futures_builder_page.py", title="Futures strategy builder", icon="📊",
                url_path="futures-builder"),
        st.Page("desk_watchlist_page.py", title="Watchlist", icon="👀", url_path="desk-watchlist"),
        st.Page("desk_positions_page.py", title="Desk paper positions", icon="💼", url_path="desk-positions"),
        st.Page("desk_guide_page.py", title="How to read it", icon="📖", url_path="desk-guide"),
    ],
    "TESTING": [
        st.Page("scorecard_page.py", title="Strategy scorecard", icon="📒", url_path="scorecard"),
        st.Page("index_trader_page.py", title="Auto Options Buying", icon="📈", url_path="auto-index"),
        st.Page("index_selling_page.py", title="Auto Options selling", icon="📉", url_path="auto-index-selling"),
        st.Page("auto_trader_page.py", title="Auto trader (futures)", icon="🤖", url_path="auto"),
        # st.Page("alerts_log_page.py", title="Alerts log", icon="🔔", url_path="alerts-log"),  # off the menu 15 Dec 2026 (code kept)
    ],
    "RESEARCH": [
        st.Page("chartink_dashboard.py", title="Technical Triggers", icon="📊", url_path="triggers"),
        # One Screener.in page with F&O / cash tabs from 23 Dec 2026 (screener_page.py); the two old pages' code kept.
        st.Page("screener_page.py", title="Screener.in stocks", icon="🧾", url_path="screener-fno"),
        # The F&O stocks with something going for them (25 Dec 2026, strength_scan.py each evening), with why.
        st.Page("strength_page.py", title="What's going for it", icon="🌱", url_path="going-for-it"),
        st.Page("fundamentals_page.py", title="Fundamentals", icon="🏛️", url_path="fundamentals"),
        st.Page("commodities_page.py", title="Commodities", icon="🌍", url_path="commodities"),
        # st.Page("reports_page.py", title="Market reports", icon="📰", url_path="reports"),
        # st.Page("atr_strikes_page.py", title="F&O ATR", icon="📏", url_path="fno-atr"),  # retired 28 Nov 2026: ATR lags (code kept)
    ],
}
# The 🔥 delivery pop-ups (fire_alerts.py) by section: F&O stocks (its OPTIONS) or all tradeable ones (its CASH).
FIRE_SECTIONS = {"MORNING": "OPTIONS", "TRADE": "OPTIONS", "RESEARCH": "CASH"}
# Switched off (app_switch.py): only the "App is off" page, unless this browser is unlocked.
app_switch.gate()
# One stock's chart (stock_chart_page.py), opened in a new browser tab from the 📈 links of the Pre open
# tables: not in the menu; the menu shows MORNING while it is open.
chart_page = st.Page("stock_chart_page.py", title="Chart", icon="📈", url_path="chart")
page = st.navigation(pages | {"CHART": [chart_page]}, position="hidden")
section = next((name for name, items in pages.items() if any(p.url_path == page.url_path for p in items)), "MORNING")
with st.container(key="menu"):
    # A section opens on its first page.
    columns = st.columns([3] * len(pages) + [2], vertical_alignment="center")
    for column, (name, items) in zip(columns, pages.items()):
        with column.container(key=f"menu-s-{'on' if name == section else 'off'}-{name.lower()}"):
            st.page_link(items[0], label=name, width="stretch")
    with columns[-1]:
        app_switch.control()  # the app's on / off switch
    for column, item in zip(st.columns(len(pages[section])), pages[section]):
        with column.container(key=f"menu-p-{'on' if item.url_path == page.url_path else 'off'}-{item.url_path or 'home'}"):
            st.page_link(item, width="stretch")
fire_alerts.show(FIRE_SECTIONS.get(section, ""))  # the latest day's and week's 🔥 delivery stocks, a pop-up bottom right (OPTIONS, CASH)
# The browser tab's title: the page's own name (a page without st.set_page_config, like Pre open, otherwise keeps
# the title of the last page that set one, e.g. "Futures Simulator").
st.set_page_config(page_title=page.title, page_icon=page.icon or None, layout="wide")
import row_details  # noqa: E402
row_details.install()  # wide tables: click a row for its details pop-up
page.run()
