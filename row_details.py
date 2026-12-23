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


def _form(row: dict, record: dict) -> None:
    st.markdown(STYLE, unsafe_allow_html=True)
    shown = _fields(row)
    seen = {label for label, _ in shown}
    rest = [(label, text) for label, text in _fields(record) if label not in seen]
    for group, fields in (("", shown), ("More details", rest)):
        if not fields:
            continue
        if group:
            st.markdown(f"**{group}**")
        boxes = "".join(
            f'<div class="rd-box"><div class="rd-label">{html.escape(label)}</div>'
            f'<div class="rd-value">{html.escape(text)}</div></div>' for label, text in fields)
        st.markdown(f'<div class="rd-grid">{boxes}</div>', unsafe_allow_html=True)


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
