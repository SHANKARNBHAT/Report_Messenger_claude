import time
from streamlit.testing.v1 import AppTest
for page in ["index_selling_page.py", "desk_builder_page.py"]:
    at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/report_app.py", default_timeout=180)
    at.run(); at.switch_page(page); at.run()
    print(page, "exceptions:", [e.message[:400] for e in at.exception])
    print("  metrics:", [(m.label, m.value, m.delta) for m in at.metric][:8])
    for df in at.dataframe:
        cols = list(df.value.columns)
        if any("margin" in c.lower() or "loss" in c.lower() for c in cols):
            print("  table:", cols[:14]); print(df.value.head(3).to_string()[:900])
