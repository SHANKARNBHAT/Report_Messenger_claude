import sys, runpy, json, subprocess; sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import pandas as pd, fill_cost, auto_trader_page as atp
REPO = r"C:\Users\shank\Report_Messenger_claude"
def lt(folder):
    rows = []
    names = subprocess.run(["git", "-C", REPO, "ls-tree", "--name-only", "FETCH_HEAD", folder + "/"], capture_output=True, text=True).stdout.split()
    for n in names:
        rows += json.loads(subprocess.run(["git", "-C", REPO, "show", f"FETCH_HEAD:{n}"], capture_output=True, text=True, encoding="utf-8").stdout)
    if folder == "trades": rows = fill_cost.with_spread(rows)
    return atp.prepare(pd.DataFrame(rows))
atp.load_trades = lt
runpy.run_path(REPO + r"\scorecard_page.py", run_name="__main__")
