"""
Tabs whose contents run only while they are open (Streamlit's tab.open), so a page with many tabs does the work of
the one shown; and the choices made in a tab kept while another tab is open.

    tabs = lazy_tabs.tabs(["A", "B"], key="page-tabs")
    with tabs[0]:
        if tabs[0].open:
            ...

Streamlit forgets a widget's value when it isn't drawn (its tab closed). persist_widgets() (report_app.py, once)
makes every keyed widget keep it while the user stays on the page (Streamlit's persist_state="page"), unless the
call says otherwise.
"""

from __future__ import annotations

import functools
import inspect

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

# The widgets that take persist_state (Streamlit 1.65).
PERSISTED = ["selectbox", "multiselect", "radio", "toggle", "checkbox", "segmented_control", "pills", "number_input",
             "text_input", "text_area", "slider", "select_slider", "date_input", "time_input", "color_picker"]


def tabs(labels: list[str], key: str):
    """st.tabs that rerun the page when another tab is picked; each tab's .open says whether it is the one shown.
    The open tab is in the address bar (?key=label), so a browser refresh comes back to it; without it (the app's
    plain address) the first tab opens."""
    return st.tabs(labels, key=key, on_change="rerun", bind="query-params")


def _persisting(method):
    if getattr(method, "_persisting", False) or "persist_state" not in inspect.signature(method).parameters:
        return method

    @functools.wraps(method)
    def call(*args, **kwargs):
        if kwargs.get("key") is not None:
            kwargs.setdefault("persist_state", "page")
        return method(*args, **kwargs)

    call._persisting = True
    return call


def persist_widgets() -> None:
    """Every keyed widget keeps its value while not drawn (on this page), for st.x and column.x alike."""
    for name in PERSISTED:
        method = getattr(DeltaGenerator, name, None)
        if method is None:
            continue
        wrapped = _persisting(method)
        setattr(DeltaGenerator, name, wrapped)
        bound = getattr(st, name, None)
        if bound is not None and not getattr(bound, "_persisting", False):
            setattr(st, name, getattr(st._main, name))  # st.selectbox: the main area's, now wrapped
