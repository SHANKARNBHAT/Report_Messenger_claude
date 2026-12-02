"""
AI Market Brief for the Streamlit reports app.

Drop this file next to your main app file, then in any tab:

    from ai_brief import render_ai_brief
    render_ai_brief(df, report_name="Chartink scan")

Setup (one time):
  1. pip install anthropic          (and add `anthropic` to requirements.txt)
  2. Get an API key from https://console.anthropic.com
  3. Streamlit Cloud -> your app -> Settings -> Secrets, add:
         ANTHROPIC_API_KEY = "sk-ant-..."
     Locally, put the same line in .streamlit/secrets.toml
     (and make sure .streamlit/secrets.toml is in .gitignore).
"""

import hashlib

import pandas as pd
import streamlit as st

MODEL = "claude-haiku-5-5"   # fast and cheap; switch to "claude-sonnet-5-5" for deeper analysis
MAX_ROWS = 40                # keep the prompt small (cost + speed)

SYSTEM_PROMPT = """You are a concise market analyst for an Indian stock/F&O trader (NSE).
You get one report table from the trader's own screener app.
Write a short brief that reads well on a phone:

1. **Top setups** - the 3-5 strongest names from the table and why (cite the actual column values).
2. **Common theme** - sector, direction, or pattern shared by many rows, if any.
3. **Watch out** - weak signals, conflicting data, or anything that looks off.

Rules:
- Use only the data in the table. Do not invent prices, news or fundamentals.
- If a column's meaning is unclear, say so instead of guessing.
- Bullet points, under 200 words total. No disclaimers beyond one short line at the end.
"""


def _get_client():
    try:
        import anthropic
    except ImportError:
        st.error("The `anthropic` package is not installed. Add it to requirements.txt.")
        return None
    key = st.secrets.get("ANTHROPIC_API_KEY") if hasattr(st, "secrets") else None
    if not key:
        st.warning("Add ANTHROPIC_API_KEY to your Streamlit secrets to use the AI brief.")
        return None
    return anthropic.Anthropic(api_key=key)


@st.cache_data(ttl=900, show_spinner=False)  # same table within 15 min -> no new API call
def _generate_brief(table_csv: str, report_name: str, extra_note: str, _cache_key: str) -> str:
    client = _get_client()
    if client is None:
        return ""
    user_msg = f"Report: {report_name}\n"
    if extra_note:
        user_msg += f"Context from the trader: {extra_note}\n"
    user_msg += f"\nTable (CSV):\n{table_csv}"

    resp = client.messages.create(
        model=MODEL,
        max_tokens=600,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )
    return "".join(block.text for block in resp.content if block.type == "text")


def render_ai_brief(df: pd.DataFrame, report_name: str = "Report", extra_note: str = "") -> None:
    """Show a 'Generate AI brief' button and the resulting summary under a table."""
    if df is None or df.empty:
        return

    with st.expander("🤖 AI brief", expanded=False):
        note = st.text_input(
            "Anything to focus on? (optional)",
            value=extra_note,
            key=f"ai_note_{report_name}",
            placeholder="e.g. only bullish setups near POC",
        )
        if st.button("Generate brief", key=f"ai_btn_{report_name}", use_container_width=True):
            table = df.head(MAX_ROWS)
            table_csv = table.to_csv(index=False, float_format="%.2f")
            cache_key = hashlib.md5((table_csv + note).encode()).hexdigest()
            with st.spinner("Reading the table..."):
                try:
                    brief = _generate_brief(table_csv, report_name, note, cache_key)
                except Exception as e:  # network / API errors shouldn't break the app
                    st.error(f"AI brief failed: {e}")
                    return
            if brief:
                st.markdown(brief)
                if len(df) > MAX_ROWS:
                    st.caption(f"Based on the first {MAX_ROWS} of {len(df)} rows.")
