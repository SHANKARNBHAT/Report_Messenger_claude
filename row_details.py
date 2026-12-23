"""
Click a row, see it all: a table whose rows open a pop-up (st.dialog) laid out as a read-only form, with the row's
columns first and then every other field of the full record (hedge legs, market context, charges ...).

    row_details.table(frame, key="sell-open", details=positions, title=lambda r: r["symbol"], ...st.dataframe args)

`details`: the full records behind the rows (a list of dicts, same order); without it the row's own columns.
The pop-up opens when a row is picked (clicking the same row again after closing it: pick another first).
"""

from __future__ import annotations

import math
from datetime import datetime

import pandas as pd
import streamlit as st

IST_OFFSET = "Asia/Kolkata"
SKIP = {"log", "Chart"}  # fields not worth a form box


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


def _form(row: dict, record: dict) -> None:
    shown = _fields(row)
    seen = {label for label, _ in shown}
    rest = [(label, text) for label, text in _fields(record) if label not in seen]
    for group, fields in (("", shown), ("More details", rest)):
        if not fields:
            continue
        if group:
            st.markdown(f"**{group}**")
        cols = st.columns(2)
        for i, (label, text) in enumerate(fields):
            cols[i % 2].text_input(label, text, disabled=True, key=f"rd-{group}-{i}-{label}")


def table(frame: pd.DataFrame, key: str, details: list[dict] | None = None, title=None, **kwargs) -> None:
    """st.dataframe whose picked row opens a details pop-up. `title`: text or a function of the record."""
    kwargs.setdefault("hide_index", True)
    event = st.dataframe(frame, key=key, on_select="rerun", selection_mode="single-row", **kwargs)
    rows = event.selection.rows if event and event.selection else []
    marker = f"rd-shown-{key}"
    if not rows:
        st.session_state.pop(marker, None)
        return
    i = rows[0]
    if st.session_state.get(marker) == i or i >= len(frame):
        return  # already shown for this pick (a rerun from elsewhere shouldn't open it again)
    st.session_state[marker] = i
    row = {k: v for k, v in frame.iloc[i].to_dict().items()}
    record = details[i] if details is not None and i < len(details) else row
    heading = title(record) if callable(title) else (title or "Details")
    st.dialog(str(heading), width="large")(_form)(row, record)


def popup(record: dict, title: str = "Details", row: dict | None = None) -> None:
    """Open the details pop-up for one record now (e.g. from a button)."""
    st.dialog(str(title), width="large")(_form)(row or {}, record)


def hint() -> None:
    st.caption("Click a row for all its details.")
