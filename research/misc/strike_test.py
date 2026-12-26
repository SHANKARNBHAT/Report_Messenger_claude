from streamlit.testing.v1 import AppTest
at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/desk_builder_page.py", default_timeout=180)
at.run()
def show(tag):
    legs = at.session_state["desk-legs"]
    print(tag, "| exc:", [e.message[:200] for e in at.exception], "| warn:", [w.value for w in at.warning],
          "| legs:", list(zip(legs["Side"], legs["Type"], legs["Strike"])), "|", at.markdown[1].value[:60] if len(at.markdown) > 1 else "")
show("NIFTY")
at.selectbox(key="desk-name").select("BANKNIFTY").run(); show("BANKNIFTY")
exp = at.selectbox(key="desk-expiry"); print("expiries", exp.options)
exp.select_index(len(exp.options) - 1).run(); show("BANKNIFTY far")
at.selectbox(key="desk-template").select("Iron condor").run(); at.button[1].click().run(); show("condor")
