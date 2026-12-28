"""
"Open charts on" (Chartink, DM Charts, HeatCharting): where the stock links of the tables open, one choice
for every page (session_state "charts", kept across pages by page_settings). Save keeps it for later visits:
it is written to settings/chart-site.json on the auto-trader-data branch, and report_app.py starts each new
visit on it.
"""

from __future__ import annotations

import base64
import json

import requests
import streamlit as st

from page_settings import remember

FILE = "settings/chart-site.json"
DEFAULT = "DM Charts"


def _url() -> str:
    import dhan_data as dd

    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{FILE}"


def _read() -> tuple[dict, str | None]:
    import dhan_data as dd

    reply = requests.get(_url(), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=15)
    if reply.status_code == 404:
        return {}, None
    reply.raise_for_status()
    meta = reply.json()
    return json.loads(base64.b64decode(meta.get("content") or "") or b"{}"), meta.get("sha")


@st.cache_data(ttl=600, show_spinner=False)
def saved() -> str:
    """The chart site last saved (DEFAULT if none, or GitHub can't be read)."""
    from chartink_dashboard import CHART_SITES

    try:
        site = _read()[0].get("site")
    except (requests.RequestException, ValueError):
        return DEFAULT
    return site if site in CHART_SITES else DEFAULT


def save(site: str) -> str | None:
    """Keep `site` for later visits; an error message, or None."""
    import dhan_data as dd

    if not dd.secret("GITHUB_TOKEN"):
        return "The GITHUB_TOKEN secret is needed to save it."
    try:
        _, sha = _read()
        body = {"message": f"Open charts on: {site}", "branch": dd.SHARED_BRANCH,
                "content": base64.b64encode(json.dumps({"site": site}).encode()).decode()}
        if sha:
            body["sha"] = sha
        reply = requests.put(_url(), json=body, headers=dd._github_headers(), timeout=15)
    except (requests.RequestException, ValueError) as e:
        return f"Could not save it: {e}"
    if reply.status_code not in (200, 201):
        return f"Could not save it: HTTP {reply.status_code}"
    saved.clear()
    return None


def picker(key: str) -> None:
    """The three sites side by side and a Save button; `key`: the page's, for the button."""
    from chartink_dashboard import CHART_SITES

    if not st.session_state.get("_chart_site_loaded", False):
        st.session_state["_chart_site_loaded"] = True
        st.session_state["charts"] = saved()
    if st.session_state.get("charts") not in CHART_SITES:
        st.session_state["charts"] = saved()
    sites, button = st.columns([4, 1], vertical_alignment="bottom")
    sites.radio("Open charts on", list(CHART_SITES), key="charts", horizontal=True,
                on_change=remember, args=("charts",))
    current = st.session_state["charts"]
    kept = saved()
    if button.button("💾 Save", key=f"chart-site-save-{key}", width="stretch", disabled=current == kept,
                     help=f"Open charts on {current} on later visits too (saved: {kept})"):
        error = save(current)
        if error:
            st.error(error)
        else:
            st.toast(f"Saved: charts open on {current}")
            st.rerun()
