"""
The charts' 🔥 delivery, ★ OI spurt, ■ big delivered, ● bulk / block deal, ⬢ 5% stake and ◆ big volume marks, shown or hidden: one choice for every chart. A chart opened in a new
browser tab is a new visit, so the choice is kept in settings/chart-marks.json on the auto-trader-data branch as
soon as a switch is flipped (until then all but the OI spurts are shown).
"""

from __future__ import annotations

import base64
import json

import requests
import streamlit as st

FILE = "settings/chart-marks.json"
MARKS = {"delivery": ("🔥 Delivery", "🔥 over the days (Weekly: weeks) of high delivery. Off hides them on every chart, "
                                     "on later visits too"),
         "spurts": ("★ OI spurts", "The stars under the days the futures OI moved 5%+. Off unless you turn them on, "
                                   "which shows them on every chart, on later visits too"),
         "delivered": ("■ Delivered 2×", "The purple squares under the days a stock's delivered value (shares delivered × "
                                         "price) was more than twice its usual day's (the 5 days before). Not a "
                                         "direction. Off hides them on every chart, on later visits too"),
         "deals": ("● Deals", "The dots over the days a named client bought or sold the stock in NSE's bulk / block "
                              "deals (trading desks left out): green net bought, red net sold, who on hover. Not a "
                              "direction call. Off hides them on every chart, on later visits too"),
         "stakes": ("⬢ 5% stakes", "The hexagons over the days someone traded in a 5% stake filing (SEBI's takeover "
                                   "rules; promoters too, 👤 on hover): green net bought, red net sold, grey neither. "
                                   "Not a direction call. Off hides them on every chart, on later visits too"),
         "volume": ("◆ Volume 2×", "The diamonds under the days of more than twice the volume of the 5 days before. Off "
                                   "hides them on every chart, on later visits too")}
OFF = {"spurts"}  # hidden until turned on
STATE = "_chart_marks"  # this visit's choice: {mark: shown}


def _url() -> str:
    import dhan_data as dd

    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{FILE}"


def _read() -> tuple[dict, str | None]:
    import dhan_data as dd

    reply = requests.get(_url(), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=10)
    if reply.status_code == 404:
        return {}, None
    reply.raise_for_status()
    meta = reply.json()
    return json.loads(base64.b64decode(meta.get("content") or "") or b"{}"), meta.get("sha")


@st.cache_data(ttl=600, show_spinner=False)
def saved() -> dict[str, bool]:
    """{mark: shown} as last saved (all but OFF shown if never saved, or GitHub can't be read)."""
    try:
        kept = _read()[0]
    except (requests.RequestException, ValueError):
        kept = {}
    return {m: bool(kept.get(m, m not in OFF)) for m in MARKS}


def save(shown: dict[str, bool]) -> str | None:
    """Keep the choice for later visits; an error message, or None."""
    import dhan_data as dd

    if not dd.secret("GITHUB_TOKEN"):
        return "the GITHUB_TOKEN secret is needed"
    code = None
    for _ in range(2):  # once more if another save got in between
        try:
            _, sha = _read()
            body = {"message": "Chart marks: " + ", ".join(f"{m} {'on' if v else 'off'}" for m, v in shown.items()),
                    "branch": dd.SHARED_BRANCH, "content": base64.b64encode(json.dumps(shown).encode()).decode()}
            if sha:
                body["sha"] = sha
            code = requests.put(_url(), json=body, headers=dd._github_headers(), timeout=10).status_code
        except (requests.RequestException, ValueError) as e:
            return str(e)
        if code in (200, 201):
            saved.clear()
            return None
        if code not in (409, 422):
            break
    return f"HTTP {code}"


def _flipped(mark: str, widget: str) -> None:
    shown = {**st.session_state[STATE], mark: st.session_state[widget]}
    st.session_state[STATE] = shown
    error = save(shown)
    if error:
        st.toast(f"Changed for this visit only, it couldn't be saved: {error}")


def switches(key: str, without: tuple[str, ...] = ()) -> dict[str, bool]:
    """The switches of a chart (`key`: the chart's), but those of the marks it can't have (`without`);
    {mark: shown}."""
    if STATE not in st.session_state:
        st.session_state[STATE] = saved()
    elif set(st.session_state[STATE]) != set(MARKS):  # a visit from before a mark was added
        st.session_state[STATE] = {m: st.session_state[STATE].get(m, m not in OFF) for m in MARKS}
    for mark, (label, tip) in MARKS.items():
        if mark in without:
            continue
        widget = f"chart-marks-{mark}-{key}"
        st.session_state[widget] = st.session_state[STATE][mark]  # every chart of the page on the same choice
        st.toggle(label, key=widget, help=tip, on_change=_flipped, args=(mark, widget))
    return st.session_state[STATE]
