import os, sys, time
os.environ["PAGE"] = "report_app.py"
from streamlit.testing.v1 import AppTest
REPO = r"C:\Users\shank\Report_Messenger_claude"
at = AppTest.from_file(REPO + r"\_test_app.py", default_timeout=600)
at.run()
pages = ["today_page.py", "pre_open_page.py", "option_chain_page.py", "sell_candidates_page.py", "futures_simulator.py",
         "scorecard_page.py", "index_trader_page.py", "index_selling_page.py", "auto_trader_page.py",
         "chartink_dashboard.py", "screener_page.py", "fundamentals_page.py", "commodities_page.py"]
for p in pages:
    t = time.time()
    try:
        at.switch_page(p); at.run()
    except Exception as e:
        print(p, "RUN ERROR", e); continue
    sel = [d for d in at.dataframe if d.proto.selection_mode]
    auto = [d for d in at.dataframe if (d.proto.id or "").find("rd-auto") >= 0 or "rd-auto" in str(d.proto.form_id)]
    print(f"{p}: {len(at.exception)} exceptions, {len(at.dataframe)} tables, {len(sel)} clickable ({time.time()-t:.0f}s)")
    for e in at.exception: print("   ", e.message[:300])
