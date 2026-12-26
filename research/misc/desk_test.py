import sys, time
from streamlit.testing.v1 import AppTest
for page in ["desk_builder_page.py", "desk_positions_page.py", "desk_guide_page.py", "today_page.py"]:
    at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/report_app.py", default_timeout=120)
    at.run()
    at.switch_page(page); t = time.time(); at.run()
    print(page, round(time.time()-t,1), "s | exceptions:", [e.message[:300] for e in at.exception])
    print("  metrics:", [(m.label, m.value) for m in at.metric][:10])
    print("  errors:", [e.value[:200] for e in at.error], "warnings:", [w.value[:150] for w in at.warning][:3])
