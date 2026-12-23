"""Screener.in stocks, one page (23 Dec 2026; were the OPTIONS and CASH pages screener_options_page.py /
screener_cash_page.py): the F&O stocks and the cash market ones on two tabs, only the open one worked out."""

import lazy_tabs
import screener_stocks

fno_tab, cash_tab = lazy_tabs.tabs(["F&O stocks", "Cash market stocks"], key="screener")
with fno_tab:
    if fno_tab.open:
        screener_stocks.show(fno=True)
with cash_tab:
    if cash_tab.open:
        screener_stocks.show(fno=False)
