"""
Keep the choices made on one page while another page of the app is open.

Streamlit drops a widget's value as soon as its page is left. Each widget to keep
passes on_change=remember, args=(key,); report_app.py calls restore() every run.
"""

import streamlit as st


def remember(key):
    st.session_state[f"_kept_{key}"] = st.session_state[key]


# Choices that no longer exist, dropped instead of restored (a radio can't show them): the "Open charts on"
# sites before they were renamed (Chartink -> Plain chart) or replaced (TradingView -> DM Charts).
RETIRED = {"charts": {"TradingView"}}
# Choices renamed or merged: the old value kept is restored as the new one ("My indicators" and "Plain chart"
# became the one Chartink choice).
RENAMED = {"charts": {"My indicators": "Chartink", "Plain chart": "Chartink"}}


def restore(keys):
    for key in keys:
        kept = f"_kept_{key}"
        if st.session_state.get(kept) in RENAMED.get(key, {}):
            st.session_state[kept] = RENAMED[key][st.session_state[kept]]
        if st.session_state.get(kept) in RETIRED.get(key, ()):
            del st.session_state[kept]
            st.session_state.pop(key, None)
        if kept in st.session_state:
            # Written back every run, even when unchanged: only a value set this
            # run is sent to the browser, which forgot it when the page was left.
            st.session_state[key] = st.session_state[kept]
