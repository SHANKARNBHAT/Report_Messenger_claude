"""
The charts' indicators, in two templates: Price (CPR, SMAs, RSI 14 and its SMA 14) and Volume + Price (the volume
profile levels, anchored VWAPs, the RSI, and the volume-based Triggers arrows and 🔥 delivery, ★ OI spurt, ■ big
delivered, ● bulk / block deal, ⬢ 5% stake and ◆ big volume marks). Each template keeps its own favourites, picked in
the chart's Indicators dropdown: one choice for every chart. A chart opened in a new browser tab is a new visit, so the
choice (and the template last used) is kept in settings/chart-marks.json on the auto-trader-data branch.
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
# The chart's lines and arrows, picked in the same Indicators dropdown and saved with the marks.
LINES = {"cpr": ("CPR", "The central pivot range bands of the periods picked in the CPR box (shown with this on)"),
         "vp": ("Volume profile levels", "The POC / VAH / VAL lines and POC zones of the periods picked in the Levels "
                                         "box (shown with this on)"),
         "triggers": ("Triggers ▲▼", "Where the Technical Triggers RSI strategies (2H, 4H, Daily, Weekly) would have "
                                     "triggered"),
         "sma8": ("SMA 8", "The 8-candle average of the close (amber)"),
         "sma20": ("SMA 20", "The 20-candle average of the close (blue)"),
         "sma50": ("SMA 50", "The 50-candle average of the close (purple)"),
         "sma200": ("SMA 200 (Daily)", "The 200-day average of the close (red), on the Daily chart only"),
         "rsi14": ("RSI 14", "Wilder's 14-candle RSI, in a pane under the candles (40 / 60 dotted)"),
         "rsisma14": ("RSI SMA 14", "The 14-candle average of the RSI 14, in the RSI pane"),
         "avwap200": ("AVWAP 200d", "The volume-weighted average price from the start of the 200th trading day back "
                                    "(cyan, dashed)"),
         "avwap400": ("AVWAP 400d", "The volume-weighted average price from the start of the 400th trading day back "
                                    "(green, dashed)")}
MARKS = LINES | MARKS
OFF = {"spurts"}  # hidden until turned on
# Price: CPR, SMAs, RSI. Volume + Price: the volume profile, AVWAPs, RSI, and the volume-based arrows and marks.
TEMPLATES = {"Price": ("cpr", "sma8", "sma20", "sma50", "sma200", "rsi14", "rsisma14"),
             "Volume + Price": ("vp", "avwap200", "avwap400", "rsi14", "rsisma14", "triggers", "delivery", "spurts",
                                "delivered", "deals", "stakes", "volume")}
STATE = "_chart_marks"  # this visit's choice: {"template": name, "picks": {template: {item: shown}}}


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


def _choice(kept: dict) -> dict:
    """The saved file as {"template", "picks"}, every item of each template filled in (a file from before the
    templates, {mark: shown}, is the Volume + Price picks)."""
    picks = kept.get("picks") if "picks" in kept else {"Volume + Price": kept}
    template = kept.get("template") if kept.get("template") in TEMPLATES else "Volume + Price"
    return {"template": template,
            "picks": {t: {m: bool((picks.get(t) or {}).get(m, m not in OFF)) for m in items}
                      for t, items in TEMPLATES.items()}}


@st.cache_data(ttl=600, show_spinner=False)
def saved() -> dict:
    """The choice as last saved (_choice; the defaults if never saved, or GitHub can't be read)."""
    try:
        kept = _read()[0]
    except (requests.RequestException, ValueError):
        kept = {}
    return _choice(kept)


def save(shown: dict) -> str | None:
    """Keep the choice for later visits; an error message, or None."""
    import dhan_data as dd

    if not dd.secret("GITHUB_TOKEN"):
        return "the GITHUB_TOKEN secret is needed"
    code = None
    for _ in range(2):  # once more if another save got in between
        try:
            _, sha = _read()
            on = [m for m, v in shown["picks"][shown["template"]].items() if v]
            body = {"message": f"Chart indicators: {shown['template']} template, " + (", ".join(on) or "none"),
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


def picker(key: str, without: tuple[str, ...] = (), where=st) -> dict[str, bool]:
    """The chart's Template switch and Indicators dropdown (`key`: the chart's) in `where`: the template's lines,
    arrows and marks the chart can have (not those in `without`); the ones picked are that template's favourites,
    shown on every chart and kept for later visits. {item: shown} of every item (False when not in the template)."""
    if "template" not in st.session_state.get(STATE, {}):  # a new visit, or one from before the templates
        st.session_state[STATE] = saved()
    elif any(set(p) != set(TEMPLATES[t]) for t, p in st.session_state[STATE]["picks"].items()):  # an item added
        st.session_state[STATE] = _choice(st.session_state[STATE])
    state = st.session_state[STATE]
    left, right = where.columns([1.3, 4])
    tkey = f"chart-template-{key}"
    st.session_state[tkey] = state["template"]  # every chart on the same choice
    left.segmented_control("**Template**", list(TEMPLATES), key=tkey, on_change=_template, args=(tkey,),
                           help="Price: CPR, SMAs, RSI. Volume + Price: the volume profile levels, AVWAPs, RSI "
                                "(and the Triggers arrows and delivery / OI / deal / volume marks). Each keeps its "
                                "own picks.")
    template = state["template"]
    options = [m for m in TEMPLATES[template] if m not in without]
    widget = f"chart-indicators-{key}"
    st.session_state[widget] = [m for m in options if state["picks"][template][m]]
    right.multiselect(f"**Indicators ★** ({template})", options, key=widget, format_func=lambda m: MARKS[m][0],
                      placeholder="None shown: pick the ones you want", on_change=_picked,
                      args=(template, options, widget),
                      help="Your favourites for this template: the ones picked show on every chart, on later visits "
                           "too. " + " · ".join(f"{MARKS[m][0]}: {MARKS[m][1]}" for m in options))
    return {m: m in TEMPLATES[template] and state["picks"][template][m] for m in MARKS}


def _keep(state: dict) -> None:
    st.session_state[STATE] = state
    error = save(state)
    if error:
        st.toast(f"Changed for this visit only, it couldn't be saved: {error}")


def _template(widget: str) -> None:
    chosen = st.session_state[widget] or st.session_state[STATE]["template"]  # a second tap keeps it
    _keep({**st.session_state[STATE], "template": chosen})


def _picked(template: str, options: list[str], widget: str) -> None:
    state = st.session_state[STATE]
    chosen = set(st.session_state[widget])
    picks = {**state["picks"], template: {**state["picks"][template], **{m: m in chosen for m in options}}}
    _keep({**state, "picks": picks})
