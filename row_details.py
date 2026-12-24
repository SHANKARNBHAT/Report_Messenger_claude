"""
Click a row, see it all: a table whose rows open a pop-up (st.dialog) laid out as a read-only form, with the row's
columns first and then every other field of the full record (hedge legs, market context, charges ...).

    row_details.table(frame, key="sell-open", details=positions, title=lambda r: r["symbol"], ...st.dataframe args)

`details`: the full records behind the rows (a list of dicts, same order); without it the row's own columns.
The pop-up opens when a row is ticked or any of its cells clicked; the pick is then cleared.
"""

from __future__ import annotations

import html
import math
from datetime import datetime

import pandas as pd
import streamlit as st

IST_OFFSET = "Asia/Kolkata"
SKIP = {"log", "Chart"}  # fields not worth a form box


MODES = ["single-row", "single-cell"]  # the tick box or a click on any cell picks the row


def _picked(event) -> tuple | None:
    """(row, what was clicked) of the selection, or None: a ticked row or a clicked cell."""
    sel = getattr(event, "selection", None) if event else None
    if not sel:
        return None
    if sel.get("rows"):
        return sel["rows"][0], "row"
    if sel.get("cells"):
        row, col = sel["cells"][0]
        return row, str(col)
    return None


EMPTY = {"selection": {"rows": [], "columns": [], "cells": []}}


def _take(key: str) -> tuple | None:
    """The pick the last click left in the table's state, cleared before the table is drawn again, so the
    highlight goes as the pop-up opens (and the same cell clicked again opens it again)."""
    state = st.session_state.get(key)
    if state is None:
        return None
    try:
        pick = _picked(state if hasattr(state, "selection") else type("S", (), {"selection": state.get("selection")})())
    except Exception:
        return None
    if pick is not None:
        try:
            st.session_state[key] = EMPTY
        except Exception:
            pass
    return pick


def _label(key: str) -> str:
    text = str(key).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, (list, dict, str)) and not value:
        return True
    try:
        return bool(pd.isna(value)) if not isinstance(value, (list, dict)) else False
    except (TypeError, ValueError):
        return False


def _text(key: str, value) -> str:
    """A value as the form shows it: times in IST, money and prices with commas, lists joined."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        k = str(key).lower()
        if ("time" in k or k in ("first_seen", "since", "sent", "updated")) and value > 1e11:  # ms since 1970
            return datetime.fromtimestamp(value / 1000, pd.Timestamp.now(tz=IST_OFFSET).tz).strftime("%a %d %b %Y %H:%M")
        if k == "id" or k.endswith((" id", "_id")):
            return str(int(value)) if float(value).is_integer() else str(value)
        if float(value).is_integer():
            return f"{int(value):,}"
        return f"{value:,.2f}"
    if isinstance(value, (list, tuple)):
        return ", ".join(_text(key, v) for v in value)
    if isinstance(value, pd.Timestamp):
        return value.strftime("%a %d %b %Y %H:%M")
    return str(value)


def _fields(record: dict, prefix: str = "") -> list[tuple[str, str]]:
    """(label, text) of each non-empty field; a dict field (hedge, context) as its own labelled fields."""
    out = []
    for key, value in record.items():
        if key in SKIP or _empty(value) or (isinstance(value, str) and value.startswith("http")):
            continue  # a chart link column: the record names the symbol anyway
        if isinstance(value, dict):
            out += _fields(value, prefix=f"{prefix}{_label(key)} · ")
        else:
            out.append((f"{prefix}{_label(key)}", _text(key, value)))
    return out


STYLE = """<style>
.rd-grid {display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; margin-bottom: 14px}
.rd-box {border: 1px solid rgba(128,128,128,.35); border-radius: 8px; padding: 6px 12px}
.rd-label {font-size: .78rem; opacity: .75}
.rd-value {font-size: 1.02rem; font-weight: 600; word-break: break-word}
</style>"""


def _num(value):
    try:
        v = float(value)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _rs(value, sign: bool = False) -> str:
    v = _num(value)
    if v is None:
        return "–"
    text = f"₹{abs(v):,.0f}"
    return (("+" if v > 0 else "−" if v < 0 else "") + text) if sign else text


def _when(value) -> str:
    v = _num(value)
    if v is None or v < 1e11:
        return "–" if v is None else str(value)
    return datetime.fromtimestamp(v / 1000, pd.Timestamp.now(tz=IST_OFFSET).tz).strftime("%a %d %b, %I:%M %p")


def _price(value) -> str:
    v = _num(value)
    return "–" if v is None else f"₹{v:,.2f}"


def _first(d: dict, *keys):
    """The first of `keys` with a real number in `d` (a table's empty cells are NaN, not missing)."""
    for k in keys:
        v = _num(d.get(k))
        if v is not None:
            return v
    return None


def _summary(d: dict) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """A trade in a trader's words: (section, [(label, value, tone)]), tone "" / "good" / "bad" / "big"."""
    side, qty = str(d.get("side", "")).upper(), _first(d, "qty", "Qty")
    entry, exit_ = _first(d, "sold_entry", "entry"), _first(d, "sold_exit", "exit")
    open_ = _num(d.get("exit_time")) is None
    ltp = _first(d, "ltp", "LTP")
    sell = side == "SELL"
    hedged_record = str(d.get("id", "")).endswith("-H")
    out = []

    # Profit / loss
    if open_:
        pnl = ((entry - ltp) if sell else (ltp - entry)) * qty if None not in (ltp, entry, qty) else None
        money = [("Profit / loss now (not booked)", _rs(pnl, True), "good" if (pnl or 0) > 0 else "bad" if (pnl or 0) < 0 else "big")]
    else:
        net = _num(d.get("net"))
        money = [("Profit / loss (after all costs)", _rs(net, True), "good" if (net or 0) > 0 else "bad" if (net or 0) < 0 else "big")]
        if _num(d.get("gross")) is not None:
            money.append(("Price move × qty", _rs(d.get("gross"), True), ""))
        costs = (_num(d.get("charges")) or 0) + (_num(d.get("spread_cost")) or 0)
        if costs:
            money.append(("Costs (brokerage, taxes, bid-ask)", _rs(costs), ""))
    out.append(("Profit or loss", money))

    # Entry and exit
    what = "Sold" if sell else "Bought"
    back = "Bought back" if sell else "Sold"
    trade = [("Option / stock", str(d.get("symbol", "–")), ""),
             ("Trade", f"{'SELL (collect premium)' if sell else 'BUY'} · qty {qty:,.0f}" if qty else side, ""),
             (f"{what} at (time)", _when(d.get("entry_time")), ""),
             (f"{what} at (price)", _price(entry), ""),
             (f"{back} at (time)", "Still open" if open_ else _when(d.get("exit_time")), ""),
             (f"{back} at (price)", f"{_price(ltp)} now" if open_ else _price(exit_), "")]
    if not open_ and isinstance(d.get("reason"), str) and d["reason"]:
        trade.append(("Why it closed", str(d["reason"]), ""))
    elif open_ and _first(d, "stop", "sl") is not None:
        trade.append(("Stop loss now", _price(_first(d, "stop", "sl")), ""))
    out.append(("Entry and exit", trade))

    # Money blocked
    if sell:
        hedge = d.get("hedge") if isinstance(d.get("hedge"), dict) else {}
        naked = None if hedged_record else _first(d, "Sell margin ₹", "margin")
        wing_entry = _first({**d, "h": hedge.get("entry")}, "wing_entry", "hedge_entry", "h")
        wing_strike = _first({**d, "h": hedge.get("strike")}, "wing_strike", "hedge_strike", "h")
        hedge_buy = _first(d, "hedge_buy", "Hedge buy ₹")
        if hedge_buy is None and None not in (wing_entry, qty):
            hedge_buy = wing_entry * qty
        hedged = _first(d, "hedged_margin", "Hedged margin ₹")
        if hedged is None and hedged_record:
            hedged = _num(d.get("margin"))
        most = _first(d, "max_loss", "Max loss ₹")  # the most the pair can lose (gap × qty less the credit)
        if most is None and not hedged_record and None not in (wing_strike, wing_entry, entry, qty) and _num(d.get("strike")) is not None:
            most = max(abs(wing_strike - _num(d["strike"])) * qty - (entry - wing_entry) * qty, 0)
        margin = [("Margin to sell alone (naked)", _rs(naked), "big")] if naked is not None else []
        if hedge_buy is not None:
            kind = str(d.get("symbol", "")).split(" / ")[0].split()[-1] if d.get("symbol") else ""
            kind = kind if kind in ("CE", "PE") else ""
            margin.append((f"Hedge bought{f' ({wing_strike:,.2f}'.rstrip('0').rstrip('.') + f' {kind})' if wing_strike else ''}: premium paid, no margin",
                           _rs(hedge_buy), ""))
            wing_exit = _first(d, "wing_exit", "hedge_exit")
            if wing_entry is not None:
                margin.append(("Hedge price: bought / sold", f"{_price(wing_entry)} / {'open' if open_ else _price(wing_exit)}", ""))
        if hedged is not None:
            margin.append(("Margin with the hedge (sell + buy)", _rs(hedged), "big"))
            if naked and naked > hedged:
                margin.append(("Margin saved by hedging", f"{_rs(naked - hedged)} ({100 * (naked - hedged) / naked:.0f}% less)", "good"))
        if most is not None and (hedged is not None or hedge_buy is not None):
            margin.append(("Most the pair can lose (strikes' gap less the credit)", _rs(most), ""))
        hedged_net = _first(d, "hedged_net", "Hedged net ₹")
        if hedged_net is not None and not hedged_record:
            margin.append(("Profit / loss if hedged", _rs(hedged_net, True), "good" if hedged_net > 0 else "bad" if hedged_net < 0 else ""))
        net = _num(d.get("net"))
        base = hedged if hedged_record else naked
        if not open_ and net is not None and base:
            margin.append(("Return on margin", f"{100 * net / base:+.1f}%", ""))
        if margin:
            out.append(("Margin", margin))
    elif None not in (entry, qty) and d.get("style") != "trail":
        out.append(("Money needed", [("Premium paid (buying needs no margin)", _rs(entry * qty), "big")]))
    return out


def _is_trade(d: dict) -> bool:
    return all(k in d for k in ("entry", "qty", "side"))


STYLE += """<style>
.rd-good .rd-value {color: #1a7f37} .rd-bad .rd-value {color: #cf222e}
.rd-big .rd-value, .rd-good .rd-value, .rd-bad .rd-value {font-size: 1.25rem}
</style>"""


def _boxes(fields, tone_of=lambda f: "") -> None:
    boxes = "".join(
        f'<div class="rd-box {"rd-" + f[2] if len(f) > 2 and f[2] else ""}"><div class="rd-label">{html.escape(f[0])}</div>'
        f'<div class="rd-value">{html.escape(f[1])}</div></div>' for f in fields)
    st.markdown(f'<div class="rd-grid">{boxes}</div>', unsafe_allow_html=True)


def _form(row: dict, record: dict) -> None:
    st.markdown(STYLE, unsafe_allow_html=True)
    full = {**row, **record}
    if _is_trade(full):
        for section, fields in _summary(full):
            st.markdown(f"**{section}**")
            _boxes(fields)
        with st.expander("All other details"):
            _all(row, record)
        return
    _all(row, record)


def _all(row: dict, record: dict) -> None:
    shown = _fields(row)
    seen = {label for label, _ in shown}
    rest = [(label, text) for label, text in _fields(record) if label not in seen]
    for group, fields in (("", shown), ("More details", rest)):
        if not fields:
            continue
        if group:
            st.markdown(f"**{group}**")
        _boxes(fields)

def table(frame: pd.DataFrame, key: str, details: list[dict] | None = None, title=None, **kwargs) -> None:
    """st.dataframe whose picked row opens a details pop-up. `title`: text or a function of the record."""
    kwargs.setdefault("hide_index", True)
    pick = _take(key)
    st.dataframe(frame, key=key, on_select="rerun", selection_mode=MODES, **kwargs)
    if pick is None or pick[0] >= len(frame) or _dialog_open():
        return
    i = pick[0]
    row = {k: v for k, v in frame.iloc[i].to_dict().items()}
    record = details[i] if details is not None and i < len(details) else row
    heading = title(record) if callable(title) else (title or "Details")
    st.dialog(str(heading), width="large")(_form)(row, record)


def popup(record: dict, title: str = "Details", row: dict | None = None) -> None:
    """Open the details pop-up for one record now (e.g. from a button)."""
    if _dialog_open():
        return
    st.dialog(str(title), width="large")(_form)(row or {}, record)


def hint() -> None:
    st.caption("Click a row (any cell) for all its details.")


# ---- Every wide table, automatically -------------------------------------------------------------------------
# install() (report_app, before the page runs) wraps st.dataframe: a table with MANY_COLUMNS+ columns or too wide to fit,
# shown without its own on_select, gets single-row selection and the pop-up above. Tables that already use clicks
# (picking a position to exit, row_details.table) are left alone.
WIDE_PX = 1000  # estimated table width above which rows open the pop-up
MANY_COLUMNS = 5  # ... or at least this many columns
_ORIG = "_rd_orig_dataframe"


def _width(frame: pd.DataFrame, hide_index) -> int:
    """A rough on-screen width: ~8 px a character of the header or the longer values, capped per column."""
    sample = frame.head(50)
    px = 0 if hide_index else 60
    for name in frame.columns:
        try:
            lengths = sample[name].astype(str).str.len()
            longest = int(lengths.quantile(0.9)) if len(lengths) else 0
        except Exception:
            longest = 10
        px += min(max(len(str(name)), longest), 30) * 8 + 24
    return px


def _auto_key() -> str:
    """A key stable across reruns: the calling line, numbered when one line draws several tables in a run."""
    import inspect
    from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

    site = "?"
    for info in inspect.stack(context=0)[2:]:
        path = info.filename.replace("\\", "/")
        if "/streamlit/" not in path and not path.endswith("/row_details.py"):
            site = f"{path.rsplit('/', 1)[-1]}:{info.lineno}"
            break
    ctx = get_script_run_ctx()
    counts = {}
    if ctx is not None:
        run, counts = getattr(ctx, "_rd_counts", (None, {}))
        if run is not ctx.cursors:  # a new run (ctx.reset makes a new cursors dict)
            counts = {}
            ctx._rd_counts = (ctx.cursors, counts)
    n = counts.get(site, 0)
    counts[site] = n + 1
    return f"rd-auto-{site}-{n}"


def _dialog_open() -> bool:
    from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

    ctx = get_script_run_ctx()
    return bool(ctx and getattr(ctx, "has_dialog_opened", False))


def install() -> None:
    from pandas.io.formats.style import Styler
    from streamlit.delta_generator import DeltaGenerator

    orig = getattr(DeltaGenerator, _ORIG, None) or DeltaGenerator.dataframe
    setattr(DeltaGenerator, _ORIG, orig)

    def dataframe(self, data=None, *args, **kwargs):
        if args or kwargs.get("on_select", "ignore") != "ignore":
            return orig(self, data, *args, **kwargs)
        frame = data.data if isinstance(data, Styler) else data
        if (not isinstance(frame, pd.DataFrame) or frame.empty
                or (frame.shape[1] < MANY_COLUMNS and _width(frame, kwargs.get("hide_index")) <= WIDE_PX)):
            return orig(self, data, *args, **kwargs)
        key = kwargs.pop("key", None) or _auto_key()
        pick = _take(key)
        try:
            event = orig(self, data, key=key, on_select="rerun", selection_mode=MODES, **kwargs)
        except Exception:  # e.g. inside a form: a plain table
            return orig(self, data, **kwargs)
        if pick is None or pick[0] >= len(frame) or _dialog_open():
            return event
        i = pick[0]
        row = frame.iloc[i].to_dict()
        order = kwargs.get("column_order")
        shown = {k: row[k] for k in order if k in row} if order else row
        heading = next((str(row[c]) for c in ("symbol", "Symbol", "Stock", "stock", "name", "Name") if c in row), "Details")
        st.dialog(heading, width="large")(_form)(shown, row)
        return event

    DeltaGenerator.dataframe = dataframe
    st.dataframe = lambda *a, **k: dataframe(st._main, *a, **k)
