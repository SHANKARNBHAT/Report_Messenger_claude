import os
from streamlit.testing.v1 import AppTest
for inject in ("0", "1"):
    os.environ["INJECT"] = inject
    at = AppTest.from_file("C:/Users/shank/Report_Messenger_claude/_test_atr.py", default_timeout=180); at.run()
    print("inject", inject, "exc:", [e.message[:400] for e in at.exception])
    print("  atr metrics:", [(m.label, m.value, m.delta) for m in at.metric if m.label in ("Pairs", "Worst pair", "Avg margin", "Won")])
    print("  captions:", [c.value[:90] for c in at.caption if "ATR" in c.value])
    for df in at.dataframe:
        if "Pair (sold / bought)" in df.value.columns: print(df.value.to_string()[:600])
