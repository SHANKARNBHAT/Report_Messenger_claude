import sys, json, runpy; sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import futures_simulator as fs
class R:
    def raise_for_status(self): pass
    def json(self): return json.load(open(r"C:/Users/shank/AppData/Local/Temp/claude/s/253871168277/scratchpad/sc/sell-candidates/latest.json", encoding="utf-8"))
fs.data_file = lambda path: R()
runpy.run_path(r"C:\Users\shank\Report_Messenger_claude\sell_candidates_page.py", run_name="__main__")
