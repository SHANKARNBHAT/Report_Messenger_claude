from streamlit.testing.v1 import AppTest
at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/desk_builder_page.py", default_timeout=180)
at.run()
def show(tag):
    legs = at.session_state["desk-legs"]
    m = {x.label: x.value for x in at.metric}
    print(f"{tag:<28}", "exc:", [e.message[:300] for e in at.exception], "warn:", [w.value for w in at.warning],
          "| legs:", [f"{s[0]} {int(l)}x{k:g}{ty}" for s, ty, k, l in zip(legs["Side"], legs["Type"], legs["Strike"], legs["Lots"])],
          "| max loss", m.get("Max loss"), "margin", m.get("Margin needed"))
show("start")
svgs = [md.value for md in at.markdown if md.value.startswith("<svg")]
print("cards drawn:", len(svgs), "buttons:", [b.label for b in at.button if b.key and b.key.startswith("desk-pick")])
for view, pick in [("Bullish", "Bull call spread"), ("Bullish", "Call ratio back spread"), ("Bearish", "Bear put spread"),
                   ("Rangebound", "Long call butterfly"), ("Big move", "Reverse iron condor")]:
    at.button_group(key="desk-view").set_value(view).run() if hasattr(at, "button_group") else None
    btn = [b for b in at.button if b.key == f"desk-pick-{pick}"]
    if not btn:
        print("no button for", pick, [b.key for b in at.button][:30]); continue
    btn[0].click().run(); show(pick)
