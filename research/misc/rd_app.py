import sys, json; sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import pandas as pd, row_details, streamlit as st
a = json.load(open(r"C:\Users\shank\AppData\Local\Temp\claude\s\253871168277\scratchpad\acct.json", encoding="utf-8"))
p = [x for x in a["positions"] if x.get("hedge")][0]
frame = pd.DataFrame([{"Option": p["symbol"], "Qty": p["qty"], "Sold at": p["entry"]}])
row_details.popup(p, p["symbol"], frame.iloc[0].to_dict())
