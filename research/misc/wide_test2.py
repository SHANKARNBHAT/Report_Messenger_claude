import os, time
os.environ["PAGE"] = "report_app.py"
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(r"C:\Users\shank\Report_Messenger_claude\_test_app.py", default_timeout=600)
for p in ["screener_page.py", "fundamentals_page.py", "commodities_page.py", "sell_candidates_page.py", "pre_open_page.py"]:
    at = AppTest.from_file(r"C:\Users\shank\Report_Messenger_claude\_test_app.py", default_timeout=600)
    at.run(); at.switch_page(p); at.run()
    sel = [d for d in at.dataframe if d.proto.selection_mode]
    print(f"{p}: {len(at.exception)} exceptions, {len(at.dataframe)} tables, {len(sel)} clickable")
    for e in at.exception: print("   ", e.message[:300])
