from streamlit.testing.v1 import AppTest
at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/report_app.py", default_timeout=180)
at.session_state["desk-watch"] = ["NIFTY", "BANKNIFTY"]; at.session_state["desk-watch-on"] = "BANKNIFTY"
at.run(); at.switch_page("desk_watchlist_page.py"); at.run()
[b for b in at.button if b.label == "Build a strategy"][0].click().run()
print("exc:", [e.message[:300] for e in at.exception], "name:", at.session_state["desk-name"] if "desk-name" in at.session_state else None,
      "title:", [t.value for t in at.title], "head:", [m.value[:50] for m in at.markdown if m.value.startswith("**BANK")])
