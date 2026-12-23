"""
Strategy glossary: each paper strategy's plain name (Where · Buy / Sell / Hedged · Rule) and its rule in one line,
for the scorecard, the Today page and the options pages. The codes (OPT ATM HA ...) stay as they are in the data.
"""

from __future__ import annotations

GLOSSARY: dict[str, tuple[str, str]] = {
    "OPT ATM HA": ("Index · Buy · HA turn",
                   "NIFTY ATM CE / PE bought when its 15m Heikin Ashi candle turns solid green after a red one; SL the "
                   "previous HA low, trailed; out by 3:15 PM."),
    "OPT OTM HA live": ("BANKNIFTY · Buy · HA break live",
                        "BANKNIFTY OTM CE / PE bought the minute it trades above the previous 15m HA high; out the "
                        "minute it trades below the previous HA low, else 3:15 PM."),
    "OPT STK HA": ("Stock · Buy · HA turn",
                   "The Index HA-turn rule on picked stocks' ATM CE / PE (15m HA solid green after red), out by 3:15 PM."),
    "OPT RSI": ("Stock · Buy · RSI scan + option HA",
                "A stock on the RSI 2H / 4H / Daily scans → its ATM CE / PE once the option's 15m / 30m HA candle is "
                "strong or makes a higher high; same day."),
    "OPT RSI X": ("Stock · Buy · RSI 60/40 or SMA 14 cross",
                  "A stock's RSI crossing 60 / 40 (or its SMA 14) → its ATM CE / PE at once; gap filter; 2H out at "
                  "the close, 4H / Daily trailed on the option's HA."),
    "RSI Daily": ("Futures · Buy/Sell · Daily RSI", "Stock futures on the Daily RSI scan signals."),
    "RSI": ("Futures · RSI 2H (retired)", "Stock futures on the 2H RSI scan; retired 27 Nov 2026."),
    "RSI 4H": ("Futures · RSI 4H (retired)", "Stock futures on the 4H RSI scan; retired 27 Nov 2026."),
    "RSI Weekly": ("Futures · RSI Weekly (hidden)", "Stock futures on the weekly RSI scan."),
}
_SELL = "Sells the option its buy strategy buys, at the same moment, and buys it back at that strategy's exit."
_HEDGE = ("The sell plus a wing bought 5 strikes further out of the money: a credit spread, so the loss is capped "
          "at the strikes' gap less the premium taken in.")
for _buy, (_plain, _) in list(GLOSSARY.items()):
    if _buy in ("OPT ATM HA", "OPT OTM HA live", "OPT RSI", "OPT RSI X"):  # the buys with sell mirrors (opt_sell)
        _rest = _buy[4:]
        _where, _, _rule = _plain.split(" · ", 2)
        GLOSSARY[f"SELL {_rest}"] = (f"{_where} · Sell · {_rule}", f"Mirror of {_buy}. {_SELL}")
        GLOSSARY[f"HEDGED {_rest}"] = (f"{_where} · Hedged sell · {_rule}", f"Mirror of {_buy}, hedged. {_HEDGE}")


def plain(code: str) -> str:
    """The plain name of a strategy code ('' if unknown)."""
    return GLOSSARY.get(code, ("", ""))[0]


def rule(code: str) -> str:
    return GLOSSARY.get(code, ("", ""))[1]


def show_glossary(codes: list[str] | None = None) -> None:
    """An expander with each strategy's code, plain name and rule (Streamlit)."""
    import streamlit as st

    with st.expander("📖 What the strategy names mean"):
        rows = [f"- **{c}** — {GLOSSARY[c][0]}: {GLOSSARY[c][1]}" for c in (codes or GLOSSARY) if c in GLOSSARY]
        st.markdown("\n".join(rows))
