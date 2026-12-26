from streamlit.testing.v1 import AppTest
at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/report_app.py", default_timeout=180)
at.run(); at.switch_page("desk_watchlist_page.py"); at.run()
def show(tag):
    print(tag, "exc:", [e.message[:400] for e in at.exception], "err:", [e.value[:200] for e in at.error])
    for df in at.dataframe: print(df.value.to_string())
    print("metrics:", [(m.label, m.value) for m in at.metric], "charts:", len(at.get("plotly_chart")))
    print("head:", [m.value[:160] for m in at.markdown if "1 month" in m.value])
show("default")
at.multiselect(key="desk-watch-edit").set_value(["NIFTY", "BANKNIFTY", "RELIANCE", "HDFCBANK"])
[b for b in at.button if b.label == "Save the list"][0].click().run(); show("added")
at2 = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/desk_watchlist_page.py", default_timeout=180)
at2.session_state["desk-watch-on"] = "RELIANCE"; at2.run()
print("reliance:", [m.value[:160] for m in at2.markdown if "1 month" in m.value], [e.message[:300] for e in at2.exception])
