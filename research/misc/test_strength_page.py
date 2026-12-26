import sys, json
sys.path.insert(0, r"C:/Users/shank/Report_Messenger_claude")
from streamlit.testing.v1 import AppTest
import futures_simulator as fs
BASE = r"C:/Users/shank/AppData/Local/Temp/claude/s/253871168277/scratchpad/scan/"
class R:
    def __init__(s, p): s.p = p
    def raise_for_status(s): pass
    def json(s): return json.load(open(BASE + s.p, encoding="utf-8"))
fs.data_file = lambda name: R(name)
at = AppTest.from_file(r"C:/Users/shank/Report_Messenger_claude/strength_page.py", default_timeout=60).run()
print("exceptions:", [e.value for e in at.exception])
print("caption:", at.caption[0].value)
print("metrics:", [(m.label, m.value) for m in at.metric])
print("dataframes:", [len(d.value) for d in at.dataframe])
print("markdown:", [m.value[:80] for m in at.markdown][:8])
